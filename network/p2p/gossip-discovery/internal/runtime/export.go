package runtime

import (
	"github.com/libp2p/go-libp2p/core/crypto"
	"github.com/libp2p/go-libp2p/core/host"
)

func NewHost(listen string, priv crypto.PrivKey) (host.Host, error) {
	return newHost(listen, priv)
}

func BootstrapAddr(h host.Host) string {
	return joinAddrs(dialableAddrs(listenAddrs(h)))
}
