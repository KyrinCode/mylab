package discovery

import (
	"context"
	"fmt"
	"log/slog"
	"strings"
	"sync"
	"time"

	dht "github.com/libp2p/go-libp2p-kad-dht"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
	"github.com/libp2p/go-libp2p/core/protocol"
	drouting "github.com/libp2p/go-libp2p/p2p/discovery/routing"
	ma "github.com/multiformats/go-multiaddr"
)

const (
	// ProtocolPrefix isolates this experiment from the public Amino DHT.
	ProtocolPrefix = "/mylab"

	readyTimeout   = 20 * time.Second
	refreshTimeout = 15 * time.Second
	findTimeout    = 8 * time.Second
)

// Status is a snapshot of local DHT state.
type Status struct {
	ConfiguredMode string   `json:"configured_mode"`
	ServerMode     bool     `json:"server_mode"`
	RoutingTable   int      `json:"routing_table"`
	RoutingPeers   []string `json:"routing_peers"`
}

// DHT discovers peers through a Kademlia rendezvous namespace.
type DHT struct {
	host        host.Host
	kdht        *dht.IpfsDHT
	routing     *drouting.RoutingDiscovery
	rendezvous  string
	bootstrap   []peer.AddrInfo
	handler     Handler
	log         *slog.Logger
	onStatus    func(Status)
	onAdvertise func(ok bool, err error)

	cancel context.CancelFunc
	wg     sync.WaitGroup
}

// DHTConfig configures Kademlia discovery.
type DHTConfig struct {
	Host        host.Host
	Mode        dht.ModeOpt
	Bootstrap   []peer.AddrInfo
	Rendezvous  string
	Handler     Handler
	Logger      *slog.Logger
	OnStatus    func(Status)
	OnAdvertise func(ok bool, err error)
}

func ParseMode(name string) (dht.ModeOpt, error) {
	switch strings.ToLower(strings.TrimSpace(name)) {
	case "client":
		return dht.ModeClient, nil
	case "server", "":
		return dht.ModeServer, nil
	case "auto":
		return dht.ModeAuto, nil
	default:
		return 0, fmt.Errorf("unknown dht mode %q", name)
	}
}

func ModeName(mode dht.ModeOpt) string {
	switch mode {
	case dht.ModeClient:
		return "client"
	case dht.ModeServer:
		return "server"
	case dht.ModeAuto:
		return "auto"
	case dht.ModeAutoServer:
		return "autoserver"
	default:
		return fmt.Sprintf("mode-%d", mode)
	}
}

// NewDHT constructs a Kademlia DHT bound to host.
func NewDHT(cfg DHTConfig) (*DHT, error) {
	if cfg.Host == nil {
		return nil, fmt.Errorf("dht host is required")
	}
	if cfg.Rendezvous == "" {
		cfg.Rendezvous = DefaultRendezvous
	}
	if cfg.Logger == nil {
		cfg.Logger = slog.Default()
	}
	kdht, err := NewKademlia(cfg.Host, cfg.Mode, cfg.Bootstrap)
	if err != nil {
		return nil, err
	}
	return &DHT{
		host:        cfg.Host,
		kdht:        kdht,
		routing:     drouting.NewRoutingDiscovery(kdht),
		rendezvous:  cfg.Rendezvous,
		bootstrap:   cfg.Bootstrap,
		handler:     cfg.Handler,
		log:         cfg.Logger,
		onStatus:    cfg.OnStatus,
		onAdvertise: cfg.OnAdvertise,
	}, nil
}

// IpfsDHT exposes the underlying DHT for bootnode use.
func (d *DHT) IpfsDHT() *dht.IpfsDHT {
	return d.kdht
}

func (d *DHT) Start(ctx context.Context) error {
	runCtx, cancel := context.WithCancel(ctx)
	d.cancel = cancel

	if err := d.kdht.Bootstrap(runCtx); err != nil {
		cancel()
		return fmt.Errorf("bootstrap dht: %w", err)
	}

	d.wg.Add(1)
	go func() {
		defer d.wg.Done()
		d.run(runCtx)
	}()
	return nil
}

func (d *DHT) run(ctx context.Context) {
	d.connectBootstrap(ctx)
	d.emitStatus()

	if len(d.bootstrap) == 0 {
		d.log.Info("dht discovery idle: no bootstrap peers")
		d.loopStatus(ctx)
		return
	}

	if err := d.waitReady(ctx); err != nil {
		d.log.Warn("dht routing table not ready", "err", err)
		if d.onAdvertise != nil {
			d.onAdvertise(false, err)
		}
		d.loopFind(ctx)
		return
	}

	if err := d.advertise(ctx); err != nil {
		d.log.Warn("dht advertise failed", "err", err)
		if d.onAdvertise != nil {
			d.onAdvertise(false, err)
		}
	} else if d.onAdvertise != nil {
		d.onAdvertise(true, nil)
	}

	d.wg.Add(1)
	go func() {
		defer d.wg.Done()
		d.readvertiseLoop(ctx)
	}()

	d.loopFind(ctx)
}

func (d *DHT) connectBootstrap(ctx context.Context) {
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

func (d *DHT) waitReady(ctx context.Context) error {
	deadline := time.Now().Add(readyTimeout)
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

	refreshCtx, cancel := context.WithTimeout(ctx, refreshTimeout)
	defer cancel()
	select {
	case err := <-d.kdht.RefreshRoutingTable():
		if err != nil {
			return fmt.Errorf("routing table refresh: %w", err)
		}
	case <-refreshCtx.Done():
		return fmt.Errorf("routing table refresh: %w", refreshCtx.Err())
	}
	d.emitStatus()
	return nil
}

func (d *DHT) advertise(ctx context.Context) error {
	advCtx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	_, err := d.routing.Advertise(advCtx, d.rendezvous)
	return err
}

func (d *DHT) readvertiseLoop(ctx context.Context) {
	ticker := time.NewTicker(2 * time.Minute)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			if err := d.advertise(ctx); err != nil {
				d.log.Warn("dht re-advertise failed", "err", err)
			}
		}
	}
}

func (d *DHT) loopFind(ctx context.Context) {
	backoff := NewBackoff(300*time.Millisecond, 4*time.Second, 1.6)
	seen := make(map[peer.ID]struct{})
	statusTick := time.NewTicker(2 * time.Second)
	defer statusTick.Stop()

	timer := time.NewTimer(0)
	defer timer.Stop()

	for {
		select {
		case <-ctx.Done():
			return
		case <-statusTick.C:
			d.emitStatus()
		case <-timer.C:
			foundNew := d.findOnce(ctx, seen)
			if foundNew {
				backoff.Reset()
			}
			timer.Reset(backoff.Next())
		}
	}
}

func (d *DHT) findOnce(ctx context.Context, seen map[peer.ID]struct{}) bool {
	findCtx, cancel := context.WithTimeout(ctx, findTimeout)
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
		if _, ok := seen[info.ID]; !ok {
			seen[info.ID] = struct{}{}
			foundNew = true
		}
		if d.handler != nil {
			d.handler(info, SourceRendezvous)
		}
	}
	return foundNew
}

func (d *DHT) loopStatus(ctx context.Context) {
	ticker := time.NewTicker(2 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			d.emitStatus()
		}
	}
}

func (d *DHT) Snapshot() Status {
	peers := d.kdht.RoutingTable().ListPeers()
	ids := make([]string, 0, len(peers))
	for _, p := range peers {
		ids = append(ids, p.String())
	}
	return Status{
		ConfiguredMode: ModeName(d.kdht.Mode()),
		ServerMode:     d.serverMode(),
		RoutingTable:   d.kdht.RoutingTable().Size(),
		RoutingPeers:   ids,
	}
}

func (d *DHT) serverMode() bool {
	want := protocol.ID(ProtocolPrefix + "/kad/1.0.0")
	for _, p := range d.host.Mux().Protocols() {
		if p == want {
			return true
		}
	}
	return false
}

func (d *DHT) emitStatus() {
	if d.onStatus != nil {
		d.onStatus(d.Snapshot())
	}
}

func (d *DHT) Close() error {
	if d.cancel != nil {
		d.cancel()
	}
	d.wg.Wait()
	if d.kdht != nil {
		return d.kdht.Close()
	}
	return nil
}

// NewKademlia constructs the experiment DHT with a private protocol prefix
// and with loopback / private addresses kept for local clusters.
func NewKademlia(h host.Host, mode dht.ModeOpt, bootstrap []peer.AddrInfo) (*dht.IpfsDHT, error) {
	opts := []dht.Option{
		dht.Mode(mode),
		dht.ProtocolPrefix(ProtocolPrefix),
		dht.AddressFilter(func(addrs []ma.Multiaddr) []ma.Multiaddr { return addrs }),
	}
	if len(bootstrap) > 0 {
		opts = append(opts, dht.BootstrapPeers(bootstrap...))
	}
	kdht, err := dht.New(h, opts...)
	if err != nil {
		return nil, fmt.Errorf("create dht: %w", err)
	}
	return kdht, nil
}

// StartServer starts a DHT without advertising a rendezvous.
func StartServer(ctx context.Context, h host.Host, mode dht.ModeOpt) (*dht.IpfsDHT, error) {
	kdht, err := NewKademlia(h, mode, nil)
	if err != nil {
		return nil, err
	}
	if err := kdht.Bootstrap(ctx); err != nil {
		_ = kdht.Close()
		return nil, err
	}
	return kdht, nil
}
