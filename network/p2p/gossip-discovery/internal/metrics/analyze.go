package metrics

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// NodeTrace is the parsed event stream of one node.
type NodeTrace struct {
	Path   string
	Node   string
	PeerID string
	Events []Event
}

// RunMetrics is the summary of one multi-node run.
type RunMetrics struct {
	Nodes               int             `json:"nodes"`
	TimeToFirstPeerMs   *float64        `json:"time_to_first_peer_ms"`
	TimeToFullConnectMs *float64        `json:"time_to_full_connectivity_ms"`
	TimeToMeshReadyMs   *float64        `json:"time_to_mesh_ready_ms"`
	DeliveryRate        float64         `json:"delivery_rate"`
	Published           int             `json:"published"`
	ExpectedDeliveries  int             `json:"expected_deliveries"`
	Received            int             `json:"received"`
	LatencyP50Ms        *float64        `json:"latency_p50_ms"`
	LatencyP95Ms        *float64        `json:"latency_p95_ms"`
	PeerCount           map[string]int  `json:"peer_count"`
	DiscoveredPeers     map[string]int  `json:"discovered_peers"`
	DiscoveredBySource  map[string]int  `json:"discovered_by_source"`
	DHTRoutingTable     map[string]int  `json:"dht_routing_table,omitempty"`
	DHTServerMode       map[string]bool `json:"dht_server_mode,omitempty"`
	Notes               []string        `json:"notes,omitempty"`
}

// LoadDir reads every *.jsonl file in dir.
func LoadDir(dir string) ([]NodeTrace, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	var traces []NodeTrace
	preferNodes := false
	for _, e := range entries {
		if !e.IsDir() && strings.HasPrefix(e.Name(), "node-") && strings.HasSuffix(e.Name(), ".jsonl") {
			preferNodes = true
			break
		}
	}
	for _, e := range entries {
		if e.IsDir() || !strings.HasSuffix(e.Name(), ".jsonl") {
			continue
		}
		if preferNodes && !strings.HasPrefix(e.Name(), "node-") {
			continue
		}
		tr, err := LoadFile(filepath.Join(dir, e.Name()))
		if err != nil {
			return nil, err
		}
		traces = append(traces, tr)
	}
	sort.Slice(traces, func(i, j int) bool { return traces[i].Node < traces[j].Node })
	return traces, nil
}

// LoadFile reads one JSONL event file.
func LoadFile(path string) (NodeTrace, error) {
	f, err := os.Open(path)
	if err != nil {
		return NodeTrace{}, err
	}
	defer f.Close()

	tr := NodeTrace{Path: path}
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" {
			continue
		}
		var ev Event
		if err := json.Unmarshal([]byte(line), &ev); err != nil {
			return NodeTrace{}, fmt.Errorf("%s: %w", path, err)
		}
		if tr.Node == "" {
			tr.Node = ev.Node
		}
		if tr.PeerID == "" {
			tr.PeerID = ev.PeerID
		}
		tr.Events = append(tr.Events, ev)
	}
	if err := sc.Err(); err != nil {
		return NodeTrace{}, err
	}
	if tr.Node == "" {
		tr.Node = strings.TrimSuffix(filepath.Base(path), ".jsonl")
	}
	return tr, nil
}

// AnalyzeRun computes discovery, mesh, delivery, and latency metrics.
func AnalyzeRun(traces []NodeTrace) RunMetrics {
	m := RunMetrics{
		Nodes:              len(traces),
		PeerCount:          map[string]int{},
		DiscoveredPeers:    map[string]int{},
		DiscoveredBySource: map[string]int{},
		DHTRoutingTable:    map[string]int{},
		DHTServerMode:      map[string]bool{},
	}
	if len(traces) == 0 {
		m.Notes = append(m.Notes, "no event files")
		return m
	}

	peerIDs := map[string]string{}
	for _, tr := range traces {
		peerIDs[tr.PeerID] = tr.Node
	}

	var firstPeerTimes []float64
	var meshTimes []float64
	fullConnect := make([]float64, 0, len(traces))
	var latencies []float64
	published := map[string]struct{}{}
	received := map[string]map[string]struct{}{}

	for _, tr := range traces {
		start := startTime(tr)
		connected := map[string]int64{}
		discovered := map[string]struct{}{}
		var firstPeer *int64
		var meshAt *int64
		recvSet := map[string]struct{}{}

		for _, ev := range tr.Events {
			switch ev.Type {
			case EventPeerDiscovered:
				src, _ := ev.Fields["source"].(string)
				if src != "" {
					m.DiscoveredBySource[src]++
				}
				remote, _ := ev.Fields["remote_peer"].(string)
				if remote != "" {
					discovered[remote] = struct{}{}
				}
			case EventPeerConnected:
				remote, _ := ev.Fields["remote_peer"].(string)
				bootstrap, _ := ev.Fields["bootstrap"].(bool)
				if remote == "" || bootstrap {
					continue
				}
				if _, isParticipant := peerIDs[remote]; !isParticipant && len(peerIDs) > 0 {
					// Count connections to other experiment nodes only.
					if !knownPeer(traces, remote) {
						continue
					}
				}
				if _, ok := connected[remote]; !ok {
					connected[remote] = ev.TsUnixNano
				}
				if firstPeer == nil {
					ts := ev.TsUnixNano
					firstPeer = &ts
				}
			case EventMeshPeer:
				if meshAt == nil {
					ts := ev.TsUnixNano
					meshAt = &ts
				}
			case EventMessagePublish:
				sender, _ := ev.Fields["sender_id"].(string)
				seq := asUint64(ev.Fields["seq"])
				published[MessageKey(sender, seq)] = struct{}{}
			case EventMessageReceived:
				sender, _ := ev.Fields["sender_id"].(string)
				seq := asUint64(ev.Fields["seq"])
				key := MessageKey(sender, seq)
				recvSet[key] = struct{}{}
				if lat, ok := asFloat(ev.Fields["latency_ms"]); ok {
					latencies = append(latencies, lat)
				}
			case EventDHTStatus:
				if rt, ok := asFloat(ev.Fields["routing_table"]); ok {
					m.DHTRoutingTable[tr.Node] = int(rt)
				}
				if sm, ok := ev.Fields["server_mode"].(bool); ok {
					m.DHTServerMode[tr.Node] = sm
				}
			}
		}

		m.PeerCount[tr.Node] = len(connected)
		m.DiscoveredPeers[tr.Node] = len(discovered)
		received[tr.Node] = recvSet

		if start > 0 && firstPeer != nil {
			firstPeerTimes = append(firstPeerTimes, nsToMs(*firstPeer-start))
		}
		if start > 0 && meshAt != nil {
			meshTimes = append(meshTimes, nsToMs(*meshAt-start))
		}

		need := len(traces) - 1
		if need < 0 {
			need = 0
		}
		if start > 0 && len(connected) >= need && need > 0 {
			var last int64
			for _, ts := range connected {
				if ts > last {
					last = ts
				}
			}
			fullConnect = append(fullConnect, nsToMs(last-start))
		}
	}

	m.Published = len(published)
	m.ExpectedDeliveries = m.Published * (len(traces) - 1)
	if m.ExpectedDeliveries < 0 {
		m.ExpectedDeliveries = 0
	}
	for node, keys := range received {
		for key := range keys {
			sender := senderOf(key)
			if sender == tracesPeer(traces, node) {
				continue
			}
			if _, ok := published[key]; ok {
				m.Received++
			}
		}
	}
	if m.ExpectedDeliveries > 0 {
		m.DeliveryRate = float64(m.Received) / float64(m.ExpectedDeliveries)
	}

	if v, ok := median(firstPeerTimes); ok {
		m.TimeToFirstPeerMs = &v
	}
	if len(fullConnect) == len(traces) && len(traces) > 1 {
		max := fullConnect[0]
		for _, v := range fullConnect[1:] {
			if v > max {
				max = v
			}
		}
		m.TimeToFullConnectMs = &max
	}
	if len(meshTimes) == len(traces) && len(traces) > 0 {
		max := meshTimes[0]
		for _, v := range meshTimes[1:] {
			if v > max {
				max = v
			}
		}
		m.TimeToMeshReadyMs = &max
	}
	if p, ok := percentile(latencies, 50); ok {
		m.LatencyP50Ms = &p
	}
	if p, ok := percentile(latencies, 95); ok {
		m.LatencyP95Ms = &p
	}
	return m
}

func tracesPeer(traces []NodeTrace, node string) string {
	for _, tr := range traces {
		if tr.Node == node {
			return tr.PeerID
		}
	}
	return ""
}

func knownPeer(traces []NodeTrace, peerID string) bool {
	for _, tr := range traces {
		if tr.PeerID == peerID {
			return true
		}
	}
	return false
}

func startTime(tr NodeTrace) int64 {
	for _, ev := range tr.Events {
		if ev.Type == EventStart {
			return ev.TsUnixNano
		}
	}
	if len(tr.Events) > 0 {
		return tr.Events[0].TsUnixNano
	}
	return 0
}

func senderOf(key string) string {
	i := strings.LastIndex(key, "/")
	if i < 0 {
		return key
	}
	return key[:i]
}

func MessageKey(sender string, seq uint64) string {
	return fmt.Sprintf("%s/%d", sender, seq)
}

func nsToMs(ns int64) float64 {
	return float64(ns) / 1e6
}

func asUint64(v any) uint64 {
	switch n := v.(type) {
	case float64:
		return uint64(n)
	case int:
		return uint64(n)
	case int64:
		return uint64(n)
	case json.Number:
		u, _ := n.Int64()
		return uint64(u)
	default:
		return 0
	}
}

func asFloat(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	default:
		return 0, false
	}
}

func median(values []float64) (float64, bool) {
	return percentile(values, 50)
}

// Percentile returns the nearest-rank percentile of values.
func Percentile(values []float64, p float64) (float64, bool) {
	return percentile(values, p)
}

func percentile(values []float64, p float64) (float64, bool) {
	if len(values) == 0 {
		return 0, false
	}
	cp := append([]float64(nil), values...)
	sort.Float64s(cp)
	if p <= 0 {
		return cp[0], true
	}
	if p >= 100 {
		return cp[len(cp)-1], true
	}
	rank := int(math.Ceil((p / 100) * float64(len(cp))))
	if rank < 1 {
		rank = 1
	}
	if rank > len(cp) {
		rank = len(cp)
	}
	return cp[rank-1], true
}

// AggregateRuns computes median metrics across repeated runs.
type Aggregate struct {
	Runs                int      `json:"runs"`
	TimeToFirstPeerMs   *float64 `json:"time_to_first_peer_ms"`
	TimeToFullConnectMs *float64 `json:"time_to_full_connectivity_ms"`
	TimeToMeshReadyMs   *float64 `json:"time_to_mesh_ready_ms"`
	DeliveryRate        *float64 `json:"delivery_rate"`
	LatencyP50Ms        *float64 `json:"latency_p50_ms"`
	LatencyP95Ms        *float64 `json:"latency_p95_ms"`
	MedianPeerCount     *float64 `json:"median_peer_count"`
}

func AggregateRuns(runs []RunMetrics) Aggregate {
	agg := Aggregate{Runs: len(runs)}
	var first, full, mesh, delivery, p50, p95, peers []float64
	for _, r := range runs {
		if r.TimeToFirstPeerMs != nil {
			first = append(first, *r.TimeToFirstPeerMs)
		}
		if r.TimeToFullConnectMs != nil {
			full = append(full, *r.TimeToFullConnectMs)
		}
		if r.TimeToMeshReadyMs != nil {
			mesh = append(mesh, *r.TimeToMeshReadyMs)
		}
		delivery = append(delivery, r.DeliveryRate)
		if r.LatencyP50Ms != nil {
			p50 = append(p50, *r.LatencyP50Ms)
		}
		if r.LatencyP95Ms != nil {
			p95 = append(p95, *r.LatencyP95Ms)
		}
		if len(r.PeerCount) > 0 {
			var sum float64
			for _, c := range r.PeerCount {
				sum += float64(c)
			}
			peers = append(peers, sum/float64(len(r.PeerCount)))
		}
	}
	if v, ok := median(first); ok {
		agg.TimeToFirstPeerMs = &v
	}
	if v, ok := median(full); ok {
		agg.TimeToFullConnectMs = &v
	}
	if v, ok := median(mesh); ok {
		agg.TimeToMeshReadyMs = &v
	}
	if v, ok := median(delivery); ok {
		agg.DeliveryRate = &v
	}
	if v, ok := median(p50); ok {
		agg.LatencyP50Ms = &v
	}
	if v, ok := median(p95); ok {
		agg.LatencyP95Ms = &v
	}
	if v, ok := median(peers); ok {
		agg.MedianPeerCount = &v
	}
	return agg
}
