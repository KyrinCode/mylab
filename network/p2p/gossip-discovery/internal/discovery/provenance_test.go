package discovery

import (
	"testing"

	"github.com/libp2p/go-libp2p/core/peer"
)

func TestProvenanceAttribute(t *testing.T) {
	boot := peer.ID("boot")
	found := peer.ID("found")
	other := peer.ID("other")
	p := NewProvenance([]peer.ID{boot})

	p.NoteDiscovery(found, SourceRendezvous)
	p.NoteDiscovery(found, SourceMDNS) // first observation wins
	p.NoteDiscovery(boot, SourceRendezvous)

	if src, dir := p.Attribute(boot, false); src != SourceBootstrap || dir != "outbound" {
		t.Fatalf("bootstrap: %s %s", src, dir)
	}
	if src, dir := p.Attribute(found, true); src != SourceRendezvous || dir != "inbound" {
		t.Fatalf("rendezvous inbound: %s %s", src, dir)
	}
	if src, dir := p.Attribute(other, true); src != SourceDHTRouting || dir != "inbound" {
		t.Fatalf("unknown inbound: %s %s", src, dir)
	}
	if src, _ := p.Attribute(other, false); src != SourceDHTRouting {
		t.Fatalf("unknown outbound: %s", src)
	}
}
