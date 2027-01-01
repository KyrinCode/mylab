package node

import (
	"context"
	"fmt"
	"log/slog"
	"os"
	"sync"
	"time"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/discovery"
	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/gossip"
	hostutil "github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/host"
	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/metrics"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/network"
	"github.com/libp2p/go-libp2p/core/peer"
	ma "github.com/multiformats/go-multiaddr"
)

// Run starts a validated node and blocks until ctx is cancelled or Duration elapses.
func Run(ctx context.Context, cfg Config, log *slog.Logger) error {
	if err := Validate(cfg); err != nil {
		return err
	}
	if log == nil {
		log = slog.Default()
	}

	h, err := hostutil.New(hostutil.Options{Listen: cfg.Listen})
	if err != nil {
		return err
	}
	defer h.Close()

	writer, err := metrics.NewWriter(cfg.EventsPath, cfg.Name, h.ID().String())
	if err != nil {
		return err
	}
	defer writer.Close()

	bootInfos, err := hostutil.ParseBootstrap(cfg.Bootstrap)
	if err != nil {
		return err
	}
	bootIDs := make([]peer.ID, 0, len(bootInfos))
	for _, info := range bootInfos {
		bootIDs = append(bootIDs, info.ID)
	}
	prov := discovery.NewProvenance(bootIDs)

	listenAddrs := hostutil.ListenMultiaddrs(h)
	addrStrings := make([]string, 0, len(listenAddrs))
	for _, a := range listenAddrs {
		addrStrings = append(addrStrings, a.String())
	}
	writer.Emit(metrics.EventStart, map[string]any{
		"discovery":  cfg.Discovery,
		"dht_mode":   cfg.DHTMode,
		"rendezvous": cfg.Rendezvous,
		"mdns_tag":   cfg.MDNSTag,
		"topic":      cfg.Topic,
		"listen":     addrStrings,
	})

	dialable := hostutil.DialableAddrs(listenAddrs)
	if preferred := hostutil.PreferDialable(listenAddrs); preferred != nil {
		fmt.Println(preferred.String())
		if cfg.AddrFile != "" {
			if err := os.WriteFile(cfg.AddrFile, []byte(hostutil.JoinMultiaddrs(dialable)+"\n"), 0o644); err != nil {
				return err
			}
		}
	}

	h.Network().Notify(&connectNotifee{writer: writer, prov: prov})

	if cfg.Duration > 0 {
		var cancel context.CancelFunc
		ctx, cancel = context.WithTimeout(ctx, cfg.Duration)
		defer cancel()
	}

	gs, err := gossip.New(ctx, h, cfg.Topic, log, gossip.Callbacks{
		OnMeshPeer: func(peerID string) {
			writer.Emit(metrics.EventMeshPeer, map[string]any{"remote_peer": peerID})
		},
		OnPublish: func(msg gossip.Message) {
			writer.Emit(metrics.EventMessagePublish, map[string]any{
				"sender_id":      msg.SenderID,
				"seq":            msg.Seq,
				"sent_unix_nano": msg.SentUnixNs,
			})
		},
		OnReceive: func(msg gossip.Message, from string, latency time.Duration) {
			writer.Emit(metrics.EventMessageReceived, map[string]any{
				"sender_id":      msg.SenderID,
				"seq":            msg.Seq,
				"sent_unix_nano": msg.SentUnixNs,
				"from":           from,
				"latency_ms":     float64(latency.Microseconds()) / 1000.0,
			})
		},
	})
	if err != nil {
		return err
	}
	defer gs.Close()

	connect := connector{h: h, log: log}
	handler := func(info peer.AddrInfo, source string) {
		prov.NoteDiscovery(info.ID, source)
		writer.Emit(metrics.EventPeerDiscovered, map[string]any{
			"remote_peer": info.ID.String(),
			"source":      source,
			"addrs":       multiaddrs(info.Addrs),
		})
		connect.Connect(ctx, info)
	}

	closers, err := startDiscovery(ctx, cfg, h, bootInfos, handler, writer, log)
	if err != nil {
		return err
	}
	defer func() {
		for _, c := range closers {
			_ = c.Close()
		}
	}()

	if err := publishLoop(ctx, gs, cfg, log); err != nil {
		return err
	}
	<-ctx.Done()

	writer.Emit(metrics.EventStop, map[string]any{
		"connected": len(h.Network().Peers()),
	})
	return nil
}

func startDiscovery(ctx context.Context, cfg Config, h host.Host, bootInfos []peer.AddrInfo, handler discovery.Handler, writer *metrics.Writer, log *slog.Logger) ([]discovery.Discoverer, error) {
	var closers []discovery.Discoverer
	if cfg.Discovery == "mdns" || cfg.Discovery == "both" {
		mdns := discovery.NewMDNS(h, cfg.MDNSTag, handler)
		if err := mdns.Start(ctx); err != nil {
			return nil, err
		}
		closers = append(closers, mdns)
	}
	if cfg.Discovery == "dht" || cfg.Discovery == "both" {
		mode, err := discovery.ParseMode(cfg.DHTMode)
		if err != nil {
			return closers, err
		}
		dhtDisc, err := discovery.NewDHT(discovery.DHTConfig{
			Host:       h,
			Mode:       mode,
			Bootstrap:  bootInfos,
			Rendezvous: cfg.Rendezvous,
			Handler:    handler,
			Logger:     log,
			OnStatus: func(st discovery.Status) {
				writer.Emit(metrics.EventDHTStatus, map[string]any{
					"configured_mode": st.ConfiguredMode,
					"server_mode":     st.ServerMode,
					"routing_table":   st.RoutingTable,
					"routing_peers":   st.RoutingPeers,
				})
			},
			OnAdvertise: func(ok bool, err error) {
				fields := map[string]any{"ok": ok, "rendezvous": cfg.Rendezvous}
				if err != nil {
					fields["error"] = err.Error()
				}
				writer.Emit(metrics.EventAdvertise, fields)
			},
		})
		if err != nil {
			return closers, err
		}
		if err := dhtDisc.Start(ctx); err != nil {
			_ = dhtDisc.Close()
			return closers, err
		}
		closers = append(closers, dhtDisc)
	}
	return closers, nil
}

func publishLoop(ctx context.Context, gs *gossip.Service, cfg Config, log *slog.Logger) error {
	if cfg.PublishDelay > 0 {
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(cfg.PublishDelay):
		}
	}
	if cfg.PublishInterval <= 0 {
		return nil
	}

	seq := uint64(0)
	ticker := time.NewTicker(cfg.PublishInterval)
	defer ticker.Stop()
	for {
		if cfg.PublishCount > 0 && int(seq) >= cfg.PublishCount {
			return nil
		}
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			seq++
			if err := gs.Publish(ctx, seq, fmt.Sprintf("%s-%d", cfg.Name, seq)); err != nil {
				log.Warn("publish", "err", err)
			}
		}
	}
}

type connectNotifee struct {
	writer *metrics.Writer
	prov   *discovery.Provenance
}

func (n *connectNotifee) Listen(network.Network, ma.Multiaddr)      {}
func (n *connectNotifee) ListenClose(network.Network, ma.Multiaddr) {}
func (n *connectNotifee) Connected(_ network.Network, c network.Conn) {
	remote := c.RemotePeer()
	inbound := c.Stat().Direction == network.DirInbound
	source, direction := n.prov.Attribute(remote, inbound)
	n.writer.Emit(metrics.EventPeerConnected, map[string]any{
		"remote_peer": remote.String(),
		"source":      source,
		"direction":   direction,
		"inbound":     inbound,
		"bootstrap":   source == discovery.SourceBootstrap,
		"addr":        c.RemoteMultiaddr().String(),
	})
}
func (n *connectNotifee) Disconnected(network.Network, network.Conn) {}

type connector struct {
	h   host.Host
	log *slog.Logger
	mu  sync.Mutex
	inf map[peer.ID]struct{}
}

func (c *connector) Connect(ctx context.Context, info peer.AddrInfo) {
	if info.ID == c.h.ID() {
		return
	}
	if c.h.Network().Connectedness(info.ID) == network.Connected {
		return
	}
	c.mu.Lock()
	if c.inf == nil {
		c.inf = make(map[peer.ID]struct{})
	}
	if _, busy := c.inf[info.ID]; busy {
		c.mu.Unlock()
		return
	}
	c.inf[info.ID] = struct{}{}
	c.mu.Unlock()

	go func() {
		defer func() {
			c.mu.Lock()
			delete(c.inf, info.ID)
			c.mu.Unlock()
		}()
		dialCtx, cancel := context.WithTimeout(ctx, 8*time.Second)
		defer cancel()
		if err := c.h.Connect(dialCtx, info); err != nil {
			c.log.Warn("connect discovered peer", "peer", info.ID.String(), "err", err)
		}
	}()
}

func multiaddrs(addrs []ma.Multiaddr) []string {
	out := make([]string, 0, len(addrs))
	for _, a := range addrs {
		out = append(out, a.String())
	}
	return out
}
