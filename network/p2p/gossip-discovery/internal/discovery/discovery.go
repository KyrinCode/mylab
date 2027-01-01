package discovery

import (
	"context"

	"github.com/libp2p/go-libp2p/core/peer"
)

const (
	DefaultMDNSTag    = "mylab-gossip-discovery"
	DefaultRendezvous = "mylab/gossip-discovery/v1"
	SourceMDNS        = "mdns"
	SourceRendezvous  = "rendezvous"
	SourceDHTRouting  = "dht-routing"
	SourceBootstrap   = "bootstrap"
)

// Handler is invoked when a discovery mechanism finds a peer.
type Handler func(info peer.AddrInfo, source string)

// Discoverer finds peers and reports them through Handler.
type Discoverer interface {
	Start(ctx context.Context) error
	Close() error
}
