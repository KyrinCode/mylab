package main

import (
	"context"
	"flag"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"syscall"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/runtime"
)

func main() {
	cfg := runtime.DefaultConfig()
	flag.StringVar(&cfg.Discovery, "discovery", cfg.Discovery, "mdns, dht, or both")
	flag.StringVar(&cfg.DHTMode, "dht-mode", cfg.DHTMode, "server or auto")
	flag.StringVar(&cfg.Bootstrap, "bootstrap", "", "comma-separated bootstrap multiaddrs")
	flag.StringVar(&cfg.Rendezvous, "rendezvous", cfg.Rendezvous, "DHT rendezvous namespace")
	flag.DurationVar(&cfg.PublishInterval, "publish-interval", cfg.PublishInterval, "publish interval")
	flag.IntVar(&cfg.PublishCount, "count", 0, "messages to publish; 0 means until exit")
	flag.DurationVar(&cfg.PublishDelay, "publish-delay", 0, "delay before the first publish")
	flag.StringVar(&cfg.EventsPath, "events", "", "JSONL event file")
	flag.DurationVar(&cfg.Duration, "duration", 0, "run duration; 0 means until signal")
	flag.StringVar(&cfg.Name, "name", cfg.Name, "node name")
	flag.StringVar(&cfg.AddrFile, "addr-file", "", "write dialable listen addresses")
	flag.Parse()
	if err := runtime.Validate(cfg); err != nil {
		fmt.Fprintf(os.Stderr, "node: %v\n", err)
		os.Exit(1)
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	log := slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo}))
	if err := runtime.Run(ctx, cfg, log); err != nil {
		fmt.Fprintf(os.Stderr, "node: %v\n", err)
		os.Exit(1)
	}
}
