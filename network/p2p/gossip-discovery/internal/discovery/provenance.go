package discovery

import (
	"sync"

	"github.com/libp2p/go-libp2p/core/peer"
)

// Provenance remembers how this node first learned about a peer so that
// later connections can be attributed to mdns, rendezvous, bootstrap, or
// kad-dht routing.
type Provenance struct {
	mu        sync.Mutex
	bootstrap map[peer.ID]struct{}
	intended  map[peer.ID]string
}

func NewProvenance(bootstrap []peer.ID) *Provenance {
	p := &Provenance{
		bootstrap: make(map[peer.ID]struct{}, len(bootstrap)),
		intended:  make(map[peer.ID]string),
	}
	for _, id := range bootstrap {
		p.bootstrap[id] = struct{}{}
	}
	return p
}

// NoteDiscovery records a discovery hit. The first mdns or rendezvous
// observation wins; bootstrap peers stay labeled as bootstrap.
func (p *Provenance) NoteDiscovery(id peer.ID, source string) {
	if p == nil || id == "" {
		return
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if _, boot := p.bootstrap[id]; boot {
		return
	}
	if _, exists := p.intended[id]; exists {
		return
	}
	if source == SourceMDNS || source == SourceRendezvous {
		p.intended[id] = source
	}
}

// Attribute returns the connection source and whether the remote dialed us.
func (p *Provenance) Attribute(id peer.ID, inbound bool) (source, direction string) {
	direction = "outbound"
	if inbound {
		direction = "inbound"
	}
	if p == nil {
		return SourceDHTRouting, direction
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if _, boot := p.bootstrap[id]; boot {
		return SourceBootstrap, direction
	}
	if source, ok := p.intended[id]; ok {
		return source, direction
	}
	return SourceDHTRouting, direction
}
