package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/analysis"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintf(os.Stderr, "analyze: %v\n", err)
		os.Exit(1)
	}
}

func run() error {
	dir := flag.String("dir", "", "directory of JSONL event files for one run")
	runsDir := flag.String("runs", "", "directory of per-run subdirectories to aggregate")
	jsonOut := flag.Bool("json", false, "print JSON only")
	flag.Parse()

	if *runsDir != "" {
		return analyzeRuns(*runsDir, *jsonOut)
	}
	if *dir == "" && flag.NArg() > 0 {
		*dir = flag.Arg(0)
	}
	if *dir == "" {
		return fmt.Errorf("provide --dir or --runs")
	}
	traces, err := analysis.LoadDir(*dir)
	if err != nil {
		return err
	}
	result := analysis.AnalyzeRun(traces)
	if *jsonOut {
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		return enc.Encode(result)
	}
	printRun(result)
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(result)
}

func analyzeRuns(root string, jsonOnly bool) error {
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
	for _, name := range names {
		traces, err := analysis.LoadDir(filepath.Join(root, name))
		if err != nil {
			return err
		}
		if len(traces) == 0 {
			continue
		}
		runs = append(runs, analysis.AnalyzeRun(traces))
	}
	agg := analysis.AggregateRuns(runs)
	payload := map[string]any{"aggregate": agg, "runs": runs}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	if jsonOnly {
		return enc.Encode(payload)
	}
	printAgg(agg)
	return enc.Encode(payload)
}

func printRun(m analysis.RunMetrics) {
	fmt.Printf("nodes: %d\n", m.Nodes)
	fmt.Printf("launch_stagger_ms: %.2f\n", m.LaunchStaggerMs)
	fmt.Printf("time_to_first_mdns_discovery_ms: %s\n", fmtPtr(m.TimeToFirstMDNSDiscoveryMs))
	fmt.Printf("time_to_first_rendezvous_discovery_ms: %s\n", fmtPtr(m.TimeToFirstRendezvousDiscoveryMs))
	fmt.Printf("time_to_first_connection_ms: %s\n", fmtPtr(m.TimeToFirstConnectionMs))
	fmt.Printf("time_to_full_connectivity_ms: %s\n", fmtPtr(m.TimeToFullConnectivityMs))
	fmt.Printf("time_to_mesh_ready_ms: %s\n", fmtPtr(m.TimeToMeshReadyMs))
	fmt.Printf("time_from_first_connection_to_mesh_ready_ms: %s\n", fmtPtr(m.TimeFromFirstConnectionToMeshMs))
	fmt.Printf("delivery_rate: %.3f (%d/%d)\n", m.DeliveryRate, m.Received, m.ExpectedDeliveries)
	fmt.Printf("latency_p50_ms: %s\n", fmtPtr(m.LatencyP50Ms))
	fmt.Printf("latency_p95_ms: %s\n", fmtPtr(m.LatencyP95Ms))
	fmt.Printf("latency_p99_ms: %s\n", fmtPtr(m.LatencyP99Ms))
}

func printAgg(agg analysis.Aggregate) {
	fmt.Printf("runs: %d\n", agg.Runs)
	printSummary("launch_stagger_ms", agg.LaunchStaggerMs)
	printSummary("time_to_first_mdns_discovery_ms", agg.TimeToFirstMDNSDiscoveryMs)
	printSummary("time_to_first_rendezvous_discovery_ms", agg.TimeToFirstRendezvousDiscoveryMs)
	printSummary("time_to_first_connection_ms", agg.TimeToFirstConnectionMs)
	printSummary("time_to_full_connectivity_ms", agg.TimeToFullConnectivityMs)
	printSummary("time_to_mesh_ready_ms", agg.TimeToMeshReadyMs)
	printSummary("time_from_first_connection_to_mesh_ready_ms", agg.TimeFromFirstConnectionToMeshMs)
	printSummary("delivery_rate", agg.DeliveryRate)
	printSummary("latency_p50_ms", agg.LatencyP50Ms)
	printSummary("latency_p95_ms", agg.LatencyP95Ms)
	printSummary("latency_p99_ms", agg.LatencyP99Ms)
	printSummary("peer_count", agg.PeerCount)
	printSummary("rendezvous_peer_count", agg.RendezvousPeerCount)
	printSummary("mdns_peer_count", agg.MDNSPeerCount)
	printSummary("cross_subnet_delivery_rate", agg.CrossSubnetDelivery)
}

func printSummary(name string, s *analysis.Summary) {
	if s == nil {
		fmt.Printf("%s: n/a\n", name)
		return
	}
	fmt.Printf("%s: median=%.2f p90=%.2f min=%.2f max=%.2f n=%d\n", name, s.Median, s.P90, s.Min, s.Max, s.N)
}

func fmtPtr(v *float64) string {
	if v == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.2f", *v)
}
