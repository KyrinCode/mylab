package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/runtime"
)

func main() {
	listen := flag.String("listen", runtime.DefaultListen, "listen multiaddr")
	keyFile := flag.String("key-file", "", "optional private key file")
	addrFile := flag.String("addr-file", "", "write dialable bootstrap multiaddrs")
	flag.Parse()
	if err := run(*listen, *keyFile, *addrFile); err != nil {
		fmt.Fprintf(os.Stderr, "bootnode: %v\n", err)
		os.Exit(1)
	}
}

func run(listen, keyFile, addrFile string) error {
	priv, err := runtime.LoadOrCreateKey(keyFile)
	if err != nil {
		return err
	}
	h, err := runtime.NewHost(listen, priv)
	if err != nil {
		return err
	}
	defer h.Close()
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	kdht, err := runtime.StartBootnode(ctx, h)
	if err != nil {
		return err
	}
	defer kdht.Close()
	joined := runtime.BootstrapAddr(h)
	if joined == "" {
		return fmt.Errorf("no listen addresses")
	}
	fmt.Printf("bootstrap %s\n", joined)
	if addrFile != "" {
		if err := os.WriteFile(addrFile, []byte(joined+"\n"), 0o644); err != nil {
			return err
		}
	}
	<-ctx.Done()
	return nil
}
