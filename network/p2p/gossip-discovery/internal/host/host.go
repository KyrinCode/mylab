package host

import (
	"fmt"
	"net"
	"strings"

	"github.com/libp2p/go-libp2p"
	"github.com/libp2p/go-libp2p/core/crypto"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
	"github.com/libp2p/go-libp2p/p2p/transport/tcp"
	ma "github.com/multiformats/go-multiaddr"
	manet "github.com/multiformats/go-multiaddr/net"
)

const DefaultListen = "/ip4/0.0.0.0/tcp/0"

// Options for constructing a TCP-only libp2p host.
type Options struct {
	Listen  string
	PrivKey crypto.PrivKey
}

func advertiseDialable(addrs []ma.Multiaddr) []ma.Multiaddr {
	return DialableAddrs(addrs)
}

// New constructs a libp2p host that speaks TCP only.
func New(opts Options) (host.Host, error) {
	listen := opts.Listen
	if listen == "" {
		listen = DefaultListen
	}
	cfg := []libp2p.Option{
		libp2p.NoTransports,
		libp2p.Transport(tcp.NewTCPTransport),
		libp2p.ListenAddrStrings(listen),
		libp2p.DisableRelay(),
		libp2p.Ping(false),
		libp2p.AddrsFactory(advertiseDialable),
	}
	if opts.PrivKey != nil {
		cfg = append(cfg, libp2p.Identity(opts.PrivKey))
	}
	return libp2p.New(cfg...)
}

// ListenMultiaddrs returns /p2p/<id> listen addresses for the host.
func ListenMultiaddrs(h host.Host) []ma.Multiaddr {
	info := peer.AddrInfo{ID: h.ID(), Addrs: h.Addrs()}
	addrs, err := peer.AddrInfoToP2pAddrs(&info)
	if err != nil {
		out := make([]ma.Multiaddr, 0, len(h.Addrs()))
		for _, a := range h.Addrs() {
			p2p, err := ma.NewMultiaddr("/p2p/" + h.ID().String())
			if err != nil {
				continue
			}
			out = append(out, a.Encapsulate(p2p))
		}
		return out
	}
	return addrs
}

// FormatListenAddr annotates whether a listen address is loopback.
func FormatListenAddr(addr ma.Multiaddr) string {
	kind := "non-loopback"
	if IsLoopback(addr) {
		kind = "loopback"
	}
	return fmt.Sprintf("%s  (%s)", addr.String(), kind)
}

// IsLoopback reports whether the multiaddr IP is a loopback address.
func IsLoopback(addr ma.Multiaddr) bool {
	ip, err := manet.ToIP(addr)
	if err != nil {
		return strings.Contains(addr.String(), "/ip4/127.") || strings.Contains(addr.String(), "/ip6/::1")
	}
	return ip.IsLoopback()
}

// PreferDialable returns a non-loopback listen address when one exists.
func PreferDialable(addrs []ma.Multiaddr) ma.Multiaddr {
	var loop ma.Multiaddr
	for _, a := range addrs {
		if IsLoopback(a) {
			if loop == nil {
				loop = a
			}
			continue
		}
		return a
	}
	return loop
}

// DialableAddrs returns non-loopback listen addresses, or all addresses if
// the host only has loopback addresses.
func DialableAddrs(addrs []ma.Multiaddr) []ma.Multiaddr {
	var out []ma.Multiaddr
	for _, a := range addrs {
		if !IsLoopback(a) {
			out = append(out, a)
		}
	}
	if len(out) == 0 {
		return addrs
	}
	return out
}

// JoinMultiaddrs formats multiaddrs as a comma-separated bootstrap list.
func JoinMultiaddrs(addrs []ma.Multiaddr) string {
	parts := make([]string, 0, len(addrs))
	for _, a := range addrs {
		parts = append(parts, a.String())
	}
	return strings.Join(parts, ",")
}

// ParseBootstrap splits a comma-separated list of p2p multiaddrs.
func ParseBootstrap(raw string) ([]peer.AddrInfo, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, nil
	}
	parts := strings.Split(raw, ",")
	out := make([]peer.AddrInfo, 0, len(parts))
	for _, part := range parts {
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

// LocalIPv4 returns a non-loopback IPv4 address if one is configured.
func LocalIPv4() string {
	ifaces, err := net.Interfaces()
	if err != nil {
		return ""
	}
	for _, iface := range ifaces {
		if iface.Flags&net.FlagUp == 0 || iface.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, err := iface.Addrs()
		if err != nil {
			continue
		}
		for _, addr := range addrs {
			var ip net.IP
			switch v := addr.(type) {
			case *net.IPNet:
				ip = v.IP
			case *net.IPAddr:
				ip = v.IP
			}
			if ip == nil || ip.IsLoopback() {
				continue
			}
			if v4 := ip.To4(); v4 != nil {
				return v4.String()
			}
		}
	}
	return ""
}
