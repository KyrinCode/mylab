package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/metrics"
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
	traces, err := metrics.LoadDir(*dir)
	if err != nil {
		return err
	}
	result := metrics.AnalyzeRun(traces)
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
	var runs []metrics.RunMetrics
	for _, name := range names {
		traces, err := metrics.LoadDir(filepath.Join(root, name))
		if err != nil {
			return err
		}
		if len(traces) == 0 {
			continue
		}
		runs = append(runs, metrics.AnalyzeRun(traces))
	}
	agg := metrics.AggregateRuns(runs)
	payload := map[string]any{"aggregate": agg, "runs": runs}
	if jsonOnly {
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		return enc.Encode(payload)
	}
	fmt.Printf("runs: %d\n", agg.Runs)
	fmt.Printf("time_to_first_peer_ms: %s\n", fmtPtr(agg.TimeToFirstPeerMs))
	fmt.Printf("time_to_full_connectivity_ms: %s\n", fmtPtr(agg.TimeToFullConnectMs))
	fmt.Printf("time_to_mesh_ready_ms: %s\n", fmtPtr(agg.TimeToMeshReadyMs))
	fmt.Printf("time_from_first_connection_to_mesh_ms: %s\n", fmtPtr(agg.TimeFromFirstConnToMeshMs))
	fmt.Printf("time_to_first_rendezvous_peer_ms: %s\n", fmtPtr(agg.TimeToFirstRendezvousMs))
	fmt.Printf("time_to_first_mdns_peer_ms: %s\n", fmtPtr(agg.TimeToFirstMDNSMs))
	fmt.Printf("delivery_rate: %s\n", fmtPtr(agg.DeliveryRate))
	fmt.Printf("latency_p50_ms: %s\n", fmtPtr(agg.LatencyP50Ms))
	fmt.Printf("latency_p95_ms: %s\n", fmtPtr(agg.LatencyP95Ms))
	fmt.Printf("median_peer_count: %s\n", fmtPtr(agg.MedianPeerCount))
	fmt.Printf("median_rendezvous_peer_count: %s\n", fmtPtr(agg.MedianRendezvousPeerCount))
	fmt.Printf("median_mdns_peer_count: %s\n", fmtPtr(agg.MedianMDNSPeerCount))
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(payload)
}

func printRun(m metrics.RunMetrics) {
	fmt.Printf("nodes: %d\n", m.Nodes)
	fmt.Printf("time_to_first_peer_ms: %s\n", fmtPtr(m.TimeToFirstPeerMs))
	fmt.Printf("time_to_full_connectivity_ms: %s\n", fmtPtr(m.TimeToFullConnectMs))
	fmt.Printf("time_to_mesh_ready_ms: %s\n", fmtPtr(m.TimeToMeshReadyMs))
	fmt.Printf("time_from_first_connection_to_mesh_ms: %s\n", fmtPtr(m.TimeFromFirstConnToMeshMs))
	fmt.Printf("time_to_first_rendezvous_peer_ms: %s\n", fmtPtr(m.TimeToFirstRendezvousMs))
	fmt.Printf("time_to_first_mdns_peer_ms: %s\n", fmtPtr(m.TimeToFirstMDNSMs))
	fmt.Printf("delivery_rate: %.3f (%d/%d)\n", m.DeliveryRate, m.Received, m.ExpectedDeliveries)
	fmt.Printf("latency_p50_ms: %s\n", fmtPtr(m.LatencyP50Ms))
	fmt.Printf("latency_p95_ms: %s\n", fmtPtr(m.LatencyP95Ms))
	keys := make([]string, 0, len(m.PeerCount))
	for k := range m.PeerCount {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		fmt.Printf("peers[%s]: %d discovered=%d rendezvous=%d mdns=%d\n",
			k, m.PeerCount[k], m.DiscoveredPeers[k], m.RendezvousPeers[k], m.MDNSPeers[k])
	}
	printCountMap("discovered", m.DiscoveredBySource)
	printCountMap("connected", m.ConnectedBySource)
	if len(m.DHTRoutingTable) > 0 {
		nodes := make([]string, 0, len(m.DHTRoutingTable))
		for n := range m.DHTRoutingTable {
			nodes = append(nodes, n)
		}
		sort.Strings(nodes)
		for _, n := range nodes {
			fmt.Printf("dht_rt[%s]: %d server=%v\n", n, m.DHTRoutingTable[n], m.DHTServerMode[n])
		}
	}
	fmt.Println(strings.Repeat("-", 24))
}

func printCountMap(prefix string, counts map[string]int) {
	if len(counts) == 0 {
		return
	}
	keys := make([]string, 0, len(counts))
	for k := range counts {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		fmt.Printf("%s[%s]: %d\n", prefix, k, counts[k])
	}
}

func fmtPtr(v *float64) string {
	if v == nil {
		return "n/a"
	}
	return fmt.Sprintf("%.2f", *v)
}
