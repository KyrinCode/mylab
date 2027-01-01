package runtime

import (
	"context"
	"fmt"
	"log/slog"
	"os"
	"sync"
	"time"

	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/network"
	"github.com/libp2p/go-libp2p/core/peer"
	ma "github.com/multiformats/go-multiaddr"
)

type Config struct {
	Discovery       string
	DHTMode         string
	Bootstrap       string
	Rendezvous      string
	PublishInterval time.Duration
	PublishCount    int
	PublishDelay    time.Duration
	EventsPath      string
	Duration        time.Duration
	Name            string
	AddrFile        string
}

func DefaultConfig() Config {
	return Config{
		Discovery: "mdns", DHTMode: "server", Rendezvous: DefaultRendezvous,
		PublishInterval: 500 * time.Millisecond, Name: "node",
	}
}

func Validate(cfg Config) error {
	switch cfg.Discovery {
	case "mdns", "dht", "both":
	default:
		return fmt.Errorf("unknown discovery %q", cfg.Discovery)
	}
	if _, err := parseMode(cfg.DHTMode); err != nil {
		return err
	}
	if _, err := ParseBootstrap(cfg.Bootstrap); err != nil {
		return err
	}
	if cfg.PublishCount < 0 || cfg.PublishInterval < 0 || cfg.PublishDelay < 0 || cfg.Duration < 0 {
		return fmt.Errorf("count, publish-interval, publish-delay, and duration must be >= 0")
	}
	if cfg.Name == "" {
		return fmt.Errorf("name is required")
	}
	if cfg.Discovery != "mdns" && cfg.Rendezvous == "" {
		return fmt.Errorf("rendezvous is required")
	}
	return nil
}

func Run(ctx context.Context, cfg Config, log *slog.Logger) error {
	if err := Validate(cfg); err != nil {
		return err
	}
	if log == nil {
		log = slog.Default()
	}
	h, err := newHost(DefaultListen, nil)
	if err != nil {
		return err
	}
	defer h.Close()

	writer, err := NewWriter(cfg.EventsPath, cfg.Name, h.ID().String())
	if err != nil {
		return err
	}
	defer writer.Close()

	boots, err := ParseBootstrap(cfg.Bootstrap)
	if err != nil {
		return err
	}
	ids := make([]peer.ID, 0, len(boots))
	for _, info := range boots {
		ids = append(ids, info.ID)
	}
	useDHT := cfg.Discovery == "dht" || cfg.Discovery == "both"
	prov := NewProvenance(ids, useDHT)

	addrs := listenAddrs(h)
	writer.Emit(EventStart, map[string]any{"discovery": cfg.Discovery, "dht_mode": cfg.DHTMode, "listen": addrStrings(addrs)})
	if preferred := firstDialable(addrs); preferred != nil {
		fmt.Println(preferred.String())
		if cfg.AddrFile != "" {
			if err := os.WriteFile(cfg.AddrFile, []byte(joinAddrs(dialableAddrs(addrs))+"\n"), 0o644); err != nil {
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

	gs, err := startGossip(ctx, h, log, writer)
	if err != nil {
		return err
	}
	defer gs.Close()
	meshSize := 0
	meshDone := make(chan struct{})
	go func() {
		ticker := time.NewTicker(200 * time.Millisecond)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				close(meshDone)
				return
			case <-ticker.C:
				if n := gs.meshSize(); n > meshSize {
					meshSize = n
				}
			}
		}
	}()

	seen := map[string]struct{}{}
	var seenMu sync.Mutex
	connect := connector{h: h, log: log}
	handler := func(info peer.AddrInfo, source string) {
		prov.NoteDiscovery(info.ID, source)
		key := info.ID.String() + "/" + source
		seenMu.Lock()
		_, dup := seen[key]
		if !dup {
			seen[key] = struct{}{}
		}
		seenMu.Unlock()
		if !dup {
			writer.Emit(EventPeerDiscovered, map[string]any{"remote_peer": info.ID.String(), "source": source})
		}
		connect.Connect(ctx, info)
	}

	var mdns *mdnsService
	var kdht *dhtDiscovery
	if cfg.Discovery == "mdns" || cfg.Discovery == "both" {
		mdns, err = startMDNS(h, handler)
		if err != nil {
			return err
		}
		defer mdns.Close()
	}
	if useDHT {
		mode, err := parseMode(cfg.DHTMode)
		if err != nil {
			return err
		}
		kdht, err = startDHT(ctx, h, mode, boots, cfg.Rendezvous, handler, log)
		if err != nil {
			return err
		}
		defer kdht.Close()
	}

	if err := publishLoop(ctx, gs, cfg, log); err != nil {
		return err
	}
	<-ctx.Done()
	<-meshDone
	if n := gs.meshSize(); n > meshSize {
		meshSize = n
	}
	writer.Emit(EventStop, map[string]any{"connected": len(h.Network().Peers()), "mesh_size": meshSize})
	return nil
}

func publishLoop(ctx context.Context, gs *gossipService, cfg Config, log *slog.Logger) error {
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
	writer *Writer
	prov   *Provenance
}

func (n *connectNotifee) Listen(network.Network, ma.Multiaddr)       {}
func (n *connectNotifee) ListenClose(network.Network, ma.Multiaddr)  {}
func (n *connectNotifee) Disconnected(network.Network, network.Conn) {}
func (n *connectNotifee) Connected(_ network.Network, c network.Conn) {
	inbound := c.Stat().Direction == network.DirInbound
	source, direction := n.prov.Attribute(c.RemotePeer(), inbound)
	n.writer.Emit(EventPeerConnected, map[string]any{
		"remote_peer": c.RemotePeer().String(),
		"source":      source,
		"direction":   direction,
		"bootstrap":   source == SourceBootstrap,
		"addr":        c.RemoteMultiaddr().String(),
	})
}

type connector struct {
	h   host.Host
	log *slog.Logger
	mu  sync.Mutex
	inf map[peer.ID]struct{}
}

func (c *connector) Connect(ctx context.Context, info peer.AddrInfo) {
	if info.ID == c.h.ID() || c.h.Network().Connectedness(info.ID) == network.Connected {
		return
	}
	c.mu.Lock()
	if c.inf == nil {
		c.inf = map[peer.ID]struct{}{}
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

func addrStrings(addrs []ma.Multiaddr) []string {
	out := make([]string, 0, len(addrs))
	for _, a := range addrs {
		out = append(out, a.String())
	}
	return out
}

func firstDialable(addrs []ma.Multiaddr) ma.Multiaddr {
	dialable := dialableAddrs(addrs)
	if len(dialable) == 0 {
		return nil
	}
	return dialable[0]
}
