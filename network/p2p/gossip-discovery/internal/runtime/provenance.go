package runtime

import (
	"sync"

	"github.com/libp2p/go-libp2p/core/peer"
)

const (
	SourceMDNS       = "mdns"
	SourceRendezvous = "rendezvous"
	SourceDHTRouting = "dht-routing"
	SourceBootstrap  = "bootstrap"
	SourceUnknown    = "unknown"
)

// Provenance attributes a connection from local discovery records.
// Inbound connections with no local record stay unknown; the analyzer
// backfills those from the remote peer's outbound record.
type Provenance struct {
	mu        sync.Mutex
	bootstrap map[peer.ID]struct{}
	intended  map[peer.ID]string
	dht       bool
}

func NewProvenance(bootstrap []peer.ID, dht bool) *Provenance {
	p := &Provenance{
		bootstrap: make(map[peer.ID]struct{}, len(bootstrap)),
		intended:  make(map[peer.ID]string),
		dht:       dht,
	}
	for _, id := range bootstrap {
		p.bootstrap[id] = struct{}{}
	}
	return p
}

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

func (p *Provenance) Attribute(id peer.ID, inbound bool) (source, direction string) {
	direction = "outbound"
	if inbound {
		direction = "inbound"
	}
	if p == nil {
		return SourceUnknown, direction
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if _, boot := p.bootstrap[id]; boot {
		return SourceBootstrap, direction
	}
	if source, ok := p.intended[id]; ok {
		return source, direction
	}
	if !inbound && p.dht {
		return SourceDHTRouting, direction
	}
	return SourceUnknown, direction
}
