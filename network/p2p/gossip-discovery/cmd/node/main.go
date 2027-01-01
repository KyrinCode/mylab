package main

import (
	"context"
	"flag"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"sync"
	"syscall"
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

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "node: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	var (
		discoveryMode   = flag.String("discovery", "mdns", "discovery mechanism: mdns, dht, or both")
		dhtMode         = flag.String("dht-mode", "server", "DHT mode: client, server, or auto")
		bootstrap       = flag.String("bootstrap", "", "comma-separated bootstrap multiaddrs")
		rendezvous      = flag.String("rendezvous", discovery.DefaultRendezvous, "DHT rendezvous namespace")
		mdnsTag         = flag.String("mdns-tag", discovery.DefaultMDNSTag, "mDNS service tag")
		topic           = flag.String("topic", gossip.DefaultTopic, "GossipSub topic")
		publishInterval = flag.Duration("publish-interval", 500*time.Millisecond, "interval between published messages")
		publishCount    = flag.Int("count", 0, "number of messages to publish; 0 means until exit")
		publishDelay    = flag.Duration("publish-delay", 0, "wait before the first publish")
		eventsPath      = flag.String("events", "", "JSONL event file")
		listen          = flag.String("listen", hostutil.DefaultListen, "listen multiaddr")
		duration        = flag.Duration("duration", 0, "run duration; 0 means until signal")
		name            = flag.String("name", "node", "node name recorded in events")
		addrFile        = flag.String("addr-file", "", "write the preferred listen multiaddr to this file")
	)
	flag.Parse()

	log := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo}))

	h, err := hostutil.New(hostutil.Options{Listen: *listen})
	if err != nil {
		return err
	}
	defer h.Close()

	writer, err := metrics.NewWriter(*eventsPath, *name, h.ID().String())
	if err != nil {
		return err
	}
	defer writer.Close()

	bootInfos, err := hostutil.ParseBootstrap(*bootstrap)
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
		"discovery":  *discoveryMode,
		"dht_mode":   *dhtMode,
		"rendezvous": *rendezvous,
		"mdns_tag":   *mdnsTag,
		"topic":      *topic,
		"listen":     addrStrings,
	})

	if preferred := hostutil.PreferDialable(listenAddrs); preferred != nil {
		fmt.Println(preferred.String())
		if *addrFile != "" {
			if err := os.WriteFile(*addrFile, []byte(preferred.String()+"\n"), 0o644); err != nil {
				return err
			}
		}
	}

	h.Network().Notify(&connectNotifee{writer: writer, prov: prov})

	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if *duration > 0 {
		var timeoutCancel context.CancelFunc
		ctx, timeoutCancel = context.WithTimeout(ctx, *duration)
		defer timeoutCancel()
	}

	gs, err := gossip.New(ctx, h, *topic, log, gossip.Callbacks{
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

	connect := connector{h: h, log: log, prov: prov}
	handler := func(info peer.AddrInfo, source string) {
		prov.NoteDiscovery(info.ID, source)
		writer.Emit(metrics.EventPeerDiscovered, map[string]any{
			"remote_peer": info.ID.String(),
			"source":      source,
			"addrs":       multiaddrs(info.Addrs),
		})
		connect.Connect(ctx, info)
	}

	var closers []discovery.Discoverer
	switch *discoveryMode {
	case "mdns", "both":
		mdns := discovery.NewMDNS(h, *mdnsTag, handler)
		if err := mdns.Start(ctx); err != nil {
			return err
		}
		closers = append(closers, mdns)
	}
	switch *discoveryMode {
	case "dht", "both":
		mode, err := discovery.ParseMode(*dhtMode)
		if err != nil {
			return err
		}
		dhtDisc, err := discovery.NewDHT(discovery.DHTConfig{
			Host:       h,
			Mode:       mode,
			Bootstrap:  bootInfos,
			Rendezvous: *rendezvous,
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
				fields := map[string]any{"ok": ok, "rendezvous": *rendezvous}
				if err != nil {
					fields["error"] = err.Error()
				}
				writer.Emit(metrics.EventAdvertise, fields)
			},
		})
		if err != nil {
			return err
		}
		if err := dhtDisc.Start(ctx); err != nil {
			return err
		}
		closers = append(closers, dhtDisc)
	case "mdns":
		// already started
	default:
		return fmt.Errorf("unknown discovery %q", *discoveryMode)
	}
	defer func() {
		for _, c := range closers {
			_ = c.Close()
		}
	}()

	if *publishDelay > 0 {
		select {
		case <-ctx.Done():
		case <-time.After(*publishDelay):
		}
	}

	seq := uint64(0)
	ticker := time.NewTicker(*publishInterval)
	defer ticker.Stop()
	if *publishInterval <= 0 {
		ticker.Stop()
	}

publishLoop:
	for {
		if *publishCount > 0 && int(seq) >= *publishCount {
			break
		}
		if *publishInterval <= 0 && *publishCount == 0 {
			break
		}
		select {
		case <-ctx.Done():
			break publishLoop
		case <-ticker.C:
			seq++
			if err := gs.Publish(ctx, seq, fmt.Sprintf("%s-%d", *name, seq)); err != nil {
				log.Warn("publish", "err", err)
			}
		}
	}

	if *duration > 0 || *publishCount > 0 {
		<-ctx.Done()
	} else {
		<-ctx.Done()
	}

	writer.Emit(metrics.EventStop, map[string]any{
		"connected": len(h.Network().Peers()),
	})
	return nil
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
	h    host.Host
	log  *slog.Logger
	prov *discovery.Provenance
	mu   sync.Mutex
	inf  map[peer.ID]struct{}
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
