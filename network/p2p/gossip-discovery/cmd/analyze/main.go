package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/analysis"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "analyze: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	dir := flag.String("dir", "", "one run directory")
	runs := flag.String("runs", "", "directory of run subdirectories")
	expect := flag.String("expect", "", "comma-separated required event files")
	requirePeers := flag.Bool("require-peers", false, "fail if every node has 0 peers")
	jsonOut := flag.Bool("json", false, "print JSON only")
	flag.Parse()
	if *runs != "" {
		return analyzeRuns(*runs, *expect, *requirePeers, *jsonOut)
	}
	if *dir == "" {
		return fmt.Errorf("provide --dir or --runs")
	}
	if err := requireExpected(*dir, *expect); err != nil {
		return err
	}
	traces, err := analysis.LoadDir(*dir)
	if err != nil {
		return err
	}
	result, err := analysis.AnalyzeRun(traces)
	if err != nil {
		return err
	}
	if *requirePeers && peerTotal(result) == 0 {
		return fmt.Errorf("peer count is 0")
	}
	if analysis.ConnectedWithoutPublishes(result) {
		return fmt.Errorf("peers connected but published count is 0")
	}
	joiners, err := analysis.AnalyzeJoiners(*dir)
	if err != nil {
		return err
	}
	payload := map[string]any{"run": result, "joiners": joiners}
	if _, err := os.Stat(filepath.Join(*dir, "bootnode-killed-at")); err == nil {
		after, err := analysis.AnalyzeAfterKill(*dir)
		if err != nil {
			return err
		}
		payload["after_kill"] = after
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if !*jsonOut {
		fmt.Printf("nodes: %d\n", result.Nodes)
		fmt.Printf("delivery_rate: %.3f\n", result.DeliveryRate)
	}
	return enc.Encode(payload)
}

func requireExpected(dir, expect string) error {
	if strings.TrimSpace(expect) == "" {
		return nil
	}
	var names []string
	for _, name := range strings.Split(expect, ",") {
		name = strings.TrimSpace(name)
		if name != "" {
			names = append(names, name)
		}
	}
	return analysis.RequireFiles(dir, names)
}

func peerTotal(result analysis.RunMetrics) int {
	total := 0
	for _, n := range result.PeerCount {
		total += n
	}
	return total
}

func analyzeRuns(root, expect string, requirePeers, jsonOnly bool) error {
	entries, err := os.ReadDir(root)
	if err != nil {
		return err
	}
	var names []string
	for _, e := range entries {
		if e.IsDir() {
			names = append(names, e.Name())
		}
	}
	sort.Strings(names)
	var runs []analysis.RunMetrics
	var joiners []analysis.JoinerMetrics
	var after []analysis.AfterKill
	for _, name := range names {
		dir := filepath.Join(root, name)
		if err := requireExpected(dir, expect); err != nil {
			return err
		}
		traces, err := analysis.LoadDir(dir)
		if err != nil {
			return err
		}
		result, err := analysis.AnalyzeRun(traces)
		if err != nil {
			return err
		}
		if requirePeers && peerTotal(result) == 0 {
			return fmt.Errorf("%s: peer count is 0", name)
		}
		if analysis.ConnectedWithoutPublishes(result) {
			return fmt.Errorf("%s: peers connected but published count is 0", name)
		}
		runs = append(runs, result)
		js, err := analysis.AnalyzeJoiners(dir)
		if err != nil {
			return err
		}
		joiners = append(joiners, js...)
		if _, err := os.Stat(filepath.Join(dir, "bootnode-killed-at")); err == nil {
			ak, err := analysis.AnalyzeAfterKill(dir)
			if err != nil {
				return err
			}
			after = append(after, *ak)
		}
	}
	if len(runs) == 0 {
		return fmt.Errorf("no runs in %s", root)
	}
	payload := map[string]any{"aggregate": analysis.AggregateRuns(runs), "runs": runs, "joiners": joiners, "after_kill": after}
	if !jsonOnly {
		fmt.Printf("runs: %d\n", len(runs))
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(payload)
}
