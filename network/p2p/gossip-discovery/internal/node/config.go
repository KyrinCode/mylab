package node

import (
	"fmt"
	"strings"
	"time"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/discovery"
	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/gossip"
	hostutil "github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/host"
	ma "github.com/multiformats/go-multiaddr"
)

// Config is the validated runtime configuration of a gossip node.
type Config struct {
	Discovery       string
	DHTMode         string
	Bootstrap       string
	Rendezvous      string
	MDNSTag         string
	Topic           string
	PublishInterval time.Duration
	PublishCount    int
	PublishDelay    time.Duration
	EventsPath      string
	Listen          string
	Duration        time.Duration
	Name            string
	AddrFile        string
}

// DefaultConfig returns the flag defaults.
func DefaultConfig() Config {
	return Config{
		Discovery:       "mdns",
		DHTMode:         "server",
		Rendezvous:      discovery.DefaultRendezvous,
		MDNSTag:         discovery.DefaultMDNSTag,
		Topic:           gossip.DefaultTopic,
		PublishInterval: 500 * time.Millisecond,
		Listen:          hostutil.DefaultListen,
		Name:            "node",
	}
}

// Validate checks flags before any host or discovery service starts.
func Validate(cfg Config) error {
	switch cfg.Discovery {
	case "mdns", "dht", "both":
	default:
		return fmt.Errorf("unknown discovery %q", cfg.Discovery)
	}
	if _, err := discovery.ParseMode(cfg.DHTMode); err != nil {
		return err
	}
	if strings.TrimSpace(cfg.Listen) == "" {
		return fmt.Errorf("listen address is required")
	}
	if _, err := ma.NewMultiaddr(cfg.Listen); err != nil {
		return fmt.Errorf("listen multiaddr: %w", err)
	}
	if _, err := hostutil.ParseBootstrap(cfg.Bootstrap); err != nil {
		return err
	}
	if cfg.PublishCount < 0 {
		return fmt.Errorf("count must be >= 0")
	}
	if cfg.PublishInterval < 0 {
		return fmt.Errorf("publish-interval must be >= 0")
	}
	if cfg.PublishDelay < 0 {
		return fmt.Errorf("publish-delay must be >= 0")
	}
	if cfg.Duration < 0 {
		return fmt.Errorf("duration must be >= 0")
	}
	if strings.TrimSpace(cfg.Name) == "" {
		return fmt.Errorf("name is required")
	}
	if strings.TrimSpace(cfg.Topic) == "" {
		return fmt.Errorf("topic is required")
	}
	if cfg.Discovery != "dht" && strings.TrimSpace(cfg.MDNSTag) == "" {
		return fmt.Errorf("mdns-tag is required")
	}
	if cfg.Discovery != "mdns" && strings.TrimSpace(cfg.Rendezvous) == "" {
		return fmt.Errorf("rendezvous is required")
	}
	return nil
}
