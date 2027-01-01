package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/discovery"
	hostutil "github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/host"
	dht "github.com/libp2p/go-libp2p-kad-dht"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "bootnode: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	listen := flag.String("listen", hostutil.DefaultListen, "listen multiaddr")
	keyFile := flag.String("key-file", "", "optional private key file for a stable peer ID")
	addrFile := flag.String("addr-file", "", "write dialable bootstrap multiaddrs to this file")
	flag.Parse()

	if *listen == "" {
		return fmt.Errorf("listen address is required")
	}

	priv, err := hostutil.LoadOrCreateKey(*keyFile)
	if err != nil {
		return err
	}
	h, err := hostutil.New(hostutil.Options{Listen: *listen, PrivKey: priv})
	if err != nil {
		return err
	}
	defer h.Close()

	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()

	kdht, err := discovery.StartServer(ctx, h, dht.ModeServer)
	if err != nil {
		return err
	}
	defer kdht.Close()

	addrs := hostutil.ListenMultiaddrs(h)
	fmt.Printf("peer_id %s\n", h.ID().String())
	for _, addr := range addrs {
		fmt.Println(hostutil.FormatListenAddr(addr))
	}
	dialable := hostutil.DialableAddrs(addrs)
	if len(dialable) == 0 {
		return fmt.Errorf("no listen addresses")
	}
	joined := hostutil.JoinMultiaddrs(dialable)
	fmt.Printf("bootstrap %s\n", joined)
	if *addrFile != "" {
		if err := os.WriteFile(*addrFile, []byte(joined+"\n"), 0o644); err != nil {
			return err
		}
	}

	<-ctx.Done()
	return nil
}
