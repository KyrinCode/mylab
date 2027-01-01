package runtime

import (
	"context"
	"fmt"
	"log/slog"
	"sync"
	"time"

	dht "github.com/libp2p/go-libp2p-kad-dht"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
	"github.com/libp2p/go-libp2p/p2p/discovery/mdns"
	drouting "github.com/libp2p/go-libp2p/p2p/discovery/routing"
)

type peerHandler func(peer.AddrInfo, string)

type mdnsService struct {
	host    host.Host
	handler peerHandler
	svc     mdns.Service
}

func (m *mdnsService) HandlePeerFound(info peer.AddrInfo) {
	if info.ID != m.host.ID() && m.handler != nil {
		m.handler(info, SourceMDNS)
	}
}

func startMDNS(h host.Host, handler peerHandler) (*mdnsService, error) {
	m := &mdnsService{host: h, handler: handler}
	m.svc = mdns.NewMdnsService(h, DefaultMDNSTag, m)
	if err := m.svc.Start(); err != nil {
		return nil, fmt.Errorf("start mdns: %w", err)
	}
	return m, nil
}

func (m *mdnsService) Close() error {
	if m == nil || m.svc == nil {
		return nil
	}
	return m.svc.Close()
}

func parseMode(name string) (dht.ModeOpt, error) {
	switch name {
	case "server", "":
		return dht.ModeServer, nil
	case "auto":
		return dht.ModeAuto, nil
	default:
		return 0, fmt.Errorf("unknown dht mode %q", name)
	}
}

func newKademlia(h host.Host, mode dht.ModeOpt, bootstrap []peer.AddrInfo) (*dht.IpfsDHT, error) {
	opts := []dht.Option{dht.Mode(mode), dht.ProtocolPrefix(ProtocolPrefix)}
	if len(bootstrap) > 0 {
		opts = append(opts, dht.BootstrapPeers(bootstrap...))
	}
	return dht.New(h, opts...)
}

func StartBootnode(ctx context.Context, h host.Host) (*dht.IpfsDHT, error) {
	kdht, err := newKademlia(h, dht.ModeServer, nil)
	if err != nil {
		return nil, err
	}
	if err := kdht.Bootstrap(ctx); err != nil {
		_ = kdht.Close()
		return nil, err
	}
	return kdht, nil
}

type dhtDiscovery struct {
	host       host.Host
	kdht       *dht.IpfsDHT
	routing    *drouting.RoutingDiscovery
	rendezvous string
	bootstrap  []peer.AddrInfo
	handler    peerHandler
	log        *slog.Logger
	cancel     context.CancelFunc
	wg         sync.WaitGroup
}

func startDHT(ctx context.Context, h host.Host, mode dht.ModeOpt, bootstrap []peer.AddrInfo, rendezvous string, handler peerHandler, log *slog.Logger) (*dhtDiscovery, error) {
	kdht, err := newKademlia(h, mode, bootstrap)
	if err != nil {
		return nil, err
	}
	if err := kdht.Bootstrap(ctx); err != nil {
		_ = kdht.Close()
		return nil, err
	}
	runCtx, cancel := context.WithCancel(ctx)
	d := &dhtDiscovery{
		host: h, kdht: kdht, routing: drouting.NewRoutingDiscovery(kdht),
		rendezvous: rendezvous, bootstrap: bootstrap, handler: handler, log: log, cancel: cancel,
	}
	d.wg.Add(1)
	go func() {
		defer d.wg.Done()
		d.run(runCtx)
	}()
	return d, nil
}

func (d *dhtDiscovery) run(ctx context.Context) {
	d.connectBootstrap(ctx)
	if len(d.bootstrap) == 0 {
		d.log.Info("dht discovery idle: no bootstrap peers")
		return
	}
	if err := d.waitReady(ctx); err != nil {
		d.log.Warn("dht routing table not ready", "err", err)
	} else if err := d.advertise(ctx); err != nil {
		d.log.Warn("dht advertise failed", "err", err)
	}
	d.loopFind(ctx)
}

func (d *dhtDiscovery) connectBootstrap(ctx context.Context) {
	var wg sync.WaitGroup
	for _, info := range d.bootstrap {
		info := info
		wg.Add(1)
		go func() {
			defer wg.Done()
			dialCtx, cancel := context.WithTimeout(ctx, 8*time.Second)
			defer cancel()
			if err := d.host.Connect(dialCtx, info); err != nil {
				d.log.Warn("connect bootstrap", "peer", info.ID.String(), "err", err)
				return
			}
			d.log.Info("connected bootstrap", "peer", info.ID.String())
		}()
	}
	wg.Wait()
}

func (d *dhtDiscovery) waitReady(ctx context.Context) error {
	deadline := time.Now().Add(20 * time.Second)
	for d.kdht.RoutingTable().Size() == 0 {
		if time.Now().After(deadline) {
			return fmt.Errorf("routing table stayed empty")
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(50 * time.Millisecond):
		}
	}
	refreshCtx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	select {
	case err := <-d.kdht.RefreshRoutingTable():
		return err
	case <-refreshCtx.Done():
		return refreshCtx.Err()
	}
}

func (d *dhtDiscovery) advertise(ctx context.Context) error {
	advCtx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	_, err := d.routing.Advertise(advCtx, d.rendezvous)
	return err
}

func (d *dhtDiscovery) loopFind(ctx context.Context) {
	delay := 300 * time.Millisecond
	seen := map[peer.ID]struct{}{}
	timer := time.NewTimer(0)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-timer.C:
			if d.findOnce(ctx, seen) {
				delay = 300 * time.Millisecond
			} else if delay < 4*time.Second {
				delay = time.Duration(float64(delay) * 1.6)
				if delay > 4*time.Second {
					delay = 4 * time.Second
				}
			}
			timer.Reset(delay)
		}
	}
}

func (d *dhtDiscovery) findOnce(ctx context.Context, seen map[peer.ID]struct{}) bool {
	findCtx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	ch, err := d.routing.FindPeers(findCtx, d.rendezvous)
	if err != nil {
		d.log.Warn("dht FindPeers", "err", err)
		return false
	}
	foundNew := false
	for info := range ch {
		if info.ID == "" || info.ID == d.host.ID() {
			continue
		}
		if _, ok := seen[info.ID]; ok {
			continue
		}
		seen[info.ID] = struct{}{}
		foundNew = true
		if d.handler != nil {
			d.handler(info, SourceRendezvous)
		}
	}
	return foundNew
}

func (d *dhtDiscovery) Close() error {
	if d.cancel != nil {
		d.cancel()
	}
	d.wg.Wait()
	if d.kdht != nil {
		return d.kdht.Close()
	}
	return nil
}
