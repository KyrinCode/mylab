package runtime

import (
	"fmt"
	"os"
	"strings"

	"github.com/libp2p/go-libp2p"
	"github.com/libp2p/go-libp2p/core/crypto"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
	"github.com/libp2p/go-libp2p/p2p/transport/tcp"
	ma "github.com/multiformats/go-multiaddr"
	manet "github.com/multiformats/go-multiaddr/net"
)

const (
	DefaultListen     = "/ip4/0.0.0.0/tcp/0"
	DefaultMDNSTag    = "mylab-gossip-discovery"
	DefaultRendezvous = "mylab/gossip-discovery/v1"
	DefaultTopic      = "gossip-discovery/messages/v1"
	ProtocolPrefix    = "/mylab"
)

func newHost(listen string, priv crypto.PrivKey) (host.Host, error) {
	if listen == "" {
		listen = DefaultListen
	}
	opts := []libp2p.Option{
		libp2p.NoTransports,
		libp2p.Transport(tcp.NewTCPTransport),
		libp2p.ListenAddrStrings(listen),
		libp2p.DisableRelay(),
		libp2p.Ping(false),
		libp2p.AddrsFactory(dialableAddrs),
	}
	if priv != nil {
		opts = append(opts, libp2p.Identity(priv))
	}
	return libp2p.New(opts...)
}

func listenAddrs(h host.Host) []ma.Multiaddr {
	info := peer.AddrInfo{ID: h.ID(), Addrs: h.Addrs()}
	addrs, err := peer.AddrInfoToP2pAddrs(&info)
	if err != nil {
		return nil
	}
	return addrs
}

func isLoopback(addr ma.Multiaddr) bool {
	ip, err := manet.ToIP(addr)
	if err != nil {
		return strings.Contains(addr.String(), "/ip4/127.")
	}
	return ip.IsLoopback()
}

func dialableAddrs(addrs []ma.Multiaddr) []ma.Multiaddr {
	var out []ma.Multiaddr
	for _, a := range addrs {
		if !isLoopback(a) {
			out = append(out, a)
		}
	}
	if len(out) == 0 {
		return addrs
	}
	return out
}

func joinAddrs(addrs []ma.Multiaddr) string {
	parts := make([]string, 0, len(addrs))
	for _, a := range addrs {
		parts = append(parts, a.String())
	}
	return strings.Join(parts, ",")
}

func ParseBootstrap(raw string) ([]peer.AddrInfo, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, nil
	}
	var out []peer.AddrInfo
	for _, part := range strings.Split(raw, ",") {
		part = strings.TrimSpace(part)
		if part == "" {
			continue
		}
		maddr, err := ma.NewMultiaddr(part)
		if err != nil {
			return nil, fmt.Errorf("bootstrap multiaddr %q: %w", part, err)
		}
		info, err := peer.AddrInfoFromP2pAddr(maddr)
		if err != nil {
			return nil, fmt.Errorf("bootstrap peer info %q: %w", part, err)
		}
		out = append(out, *info)
	}
	return out, nil
}

func NewHost(listen string, priv crypto.PrivKey) (host.Host, error) {
	return newHost(listen, priv)
}

func BootstrapAddr(h host.Host) string {
	return joinAddrs(dialableAddrs(listenAddrs(h)))
}

func LoadOrCreateKey(path string) (crypto.PrivKey, error) {
	if path == "" {
		priv, _, err := crypto.GenerateKeyPair(crypto.Ed25519, -1)
		return priv, err
	}
	data, err := os.ReadFile(path)
	if err == nil {
		return crypto.UnmarshalPrivateKey(data)
	}
	if !os.IsNotExist(err) {
		return nil, err
	}
	priv, _, err := crypto.GenerateKeyPair(crypto.Ed25519, -1)
	if err != nil {
		return nil, err
	}
	raw, err := crypto.MarshalPrivateKey(priv)
	if err != nil {
		return nil, err
	}
	if err := os.WriteFile(path, raw, 0o600); err != nil {
		return nil, fmt.Errorf("write key file: %w", err)
	}
	return priv, nil
}
