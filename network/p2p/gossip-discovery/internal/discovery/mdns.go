package discovery

import (
	"context"
	"fmt"
	"sync"

	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
	"github.com/libp2p/go-libp2p/p2p/discovery/mdns"
)

// MDNS discovers peers on the local network using multicast DNS.
type MDNS struct {
	host    host.Host
	tag     string
	handler Handler
	service mdns.Service

	mu     sync.Mutex
	closed bool
}

func NewMDNS(h host.Host, tag string, handler Handler) *MDNS {
	if tag == "" {
		tag = DefaultMDNSTag
	}
	return &MDNS{host: h, tag: tag, handler: handler}
}

func (m *MDNS) Start(ctx context.Context) error {
	_ = ctx
	svc := mdns.NewMdnsService(m.host, m.tag, m)
	if err := svc.Start(); err != nil {
		return fmt.Errorf("start mdns: %w", err)
	}
	m.mu.Lock()
	m.service = svc
	m.mu.Unlock()
	return nil
}

func (m *MDNS) HandlePeerFound(info peer.AddrInfo) {
	if info.ID == m.host.ID() {
		return
	}
	if m.handler != nil {
		m.handler(info, SourceMDNS)
	}
}

func (m *MDNS) Close() error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.closed {
		return nil
	}
	m.closed = true
	if m.service == nil {
		return nil
	}
	return m.service.Close()
}
