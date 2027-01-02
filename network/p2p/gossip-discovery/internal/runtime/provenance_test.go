package runtime

import (
	"testing"

	"github.com/libp2p/go-libp2p/core/peer"
)

func TestInboundBeforeDiscoveryIsUnknown(t *testing.T) {
	p := NewProvenance(nil, false)
	source, direction := p.Attribute(peer.ID("remote"), true)
	if source != SourceUnknown || direction != "inbound" {
		t.Fatalf("got %s %s", source, direction)
	}
}

func TestDiscoveryWinsOverUnknown(t *testing.T) {
	p := NewProvenance(nil, true)
	id := peer.ID("remote")
	p.NoteDiscovery(id, SourceMDNS)
	source, direction := p.Attribute(id, true)
	if source != SourceMDNS || direction != "inbound" {
		t.Fatalf("got %s %s", source, direction)
	}
}

func TestOutboundDHTWithoutDiscoveryIsRouting(t *testing.T) {
	p := NewProvenance(nil, true)
	source, _ := p.Attribute(peer.ID("remote"), false)
	if source != SourceDHTRouting {
		t.Fatalf("got %s", source)
	}
}
