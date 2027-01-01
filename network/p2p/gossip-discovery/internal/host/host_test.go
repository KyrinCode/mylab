package host

import (
	"testing"

	"github.com/libp2p/go-libp2p/core/crypto"
	"github.com/libp2p/go-libp2p/core/peer"
	ma "github.com/multiformats/go-multiaddr"
)

func TestParseBootstrap(t *testing.T) {
	_, pub, err := crypto.GenerateKeyPair(crypto.Ed25519, -1)
	if err != nil {
		t.Fatal(err)
	}
	id, err := peer.IDFromPublicKey(pub)
	if err != nil {
		t.Fatal(err)
	}
	infos, err := ParseBootstrap("/ip4/127.0.0.1/tcp/4001/p2p/" + id.String())
	if err != nil {
		t.Fatal(err)
	}
	if len(infos) != 1 {
		t.Fatalf("len=%d", len(infos))
	}
	if infos[0].ID != id {
		t.Fatalf("id=%s", infos[0].ID.String())
	}
}

func TestFormatListenAddrMarksLoopback(t *testing.T) {
	loop, err := ma.NewMultiaddr("/ip4/127.0.0.1/tcp/1")
	if err != nil {
		t.Fatal(err)
	}
	got := FormatListenAddr(loop)
	if got != loop.String()+"  (loopback)" {
		t.Fatalf("got %q", got)
	}
}

func TestPreferDialable(t *testing.T) {
	loop, _ := ma.NewMultiaddr("/ip4/127.0.0.1/tcp/1")
	lan, _ := ma.NewMultiaddr("/ip4/10.0.0.8/tcp/1")
	got := PreferDialable([]ma.Multiaddr{loop, lan})
	if got.String() != lan.String() {
		t.Fatalf("got %s", got)
	}
}
