package main

import (
	"context"
	"flag"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"syscall"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/node"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "node: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	cfg := node.DefaultConfig()
	flag.StringVar(&cfg.Discovery, "discovery", cfg.Discovery, "discovery mechanism: mdns, dht, or both")
	flag.StringVar(&cfg.DHTMode, "dht-mode", cfg.DHTMode, "DHT mode: client, server, or auto")
	flag.StringVar(&cfg.Bootstrap, "bootstrap", "", "comma-separated bootstrap multiaddrs")
	flag.StringVar(&cfg.Rendezvous, "rendezvous", cfg.Rendezvous, "DHT rendezvous namespace")
	flag.StringVar(&cfg.MDNSTag, "mdns-tag", cfg.MDNSTag, "mDNS service tag")
	flag.StringVar(&cfg.Topic, "topic", cfg.Topic, "GossipSub topic")
	flag.DurationVar(&cfg.PublishInterval, "publish-interval", cfg.PublishInterval, "interval between published messages")
	flag.IntVar(&cfg.PublishCount, "count", 0, "number of messages to publish; 0 means until exit")
	flag.DurationVar(&cfg.PublishDelay, "publish-delay", 0, "wait before the first publish")
	flag.StringVar(&cfg.EventsPath, "events", "", "JSONL event file")
	flag.StringVar(&cfg.Listen, "listen", cfg.Listen, "listen multiaddr")
	flag.DurationVar(&cfg.Duration, "duration", 0, "run duration; 0 means until signal")
	flag.StringVar(&cfg.Name, "name", cfg.Name, "node name recorded in events")
	flag.StringVar(&cfg.AddrFile, "addr-file", "", "write dialable listen multiaddrs to this file")
	flag.Parse()

	if err := node.Validate(cfg); err != nil {
		return err
	}

	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	log := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo}))
	return node.Run(ctx, cfg, log)
}
