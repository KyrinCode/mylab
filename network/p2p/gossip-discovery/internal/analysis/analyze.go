package analysis

import (
	"encoding/json"
	"fmt"
	"strings"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/metrics"
)

// RunMetrics is the summary of one multi-node run.
//
// Per-node times are measured from that node's start event. Cluster times are
// measured from the run baseline: the start event of the first node to launch.
// LaunchStaggerMs is the gap between the first and last node start.
type RunMetrics struct {
	Nodes int `json:"nodes"`

	LaunchStaggerMs     float64 `json:"launch_stagger_ms"`
	RunBaselineUnixNano int64   `json:"run_baseline_unix_nano"`

	TimeToFirstMDNSDiscoveryMs       *float64 `json:"time_to_first_mdns_discovery_ms"`
	TimeToFirstRendezvousDiscoveryMs *float64 `json:"time_to_first_rendezvous_discovery_ms"`
	TimeToFirstConnectionMs          *float64 `json:"time_to_first_connection_ms"`
	TimeToFullConnectivityMs         *float64 `json:"time_to_full_connectivity_ms"`
	TimeToMeshReadyMs                *float64 `json:"time_to_mesh_ready_ms"`
	TimeFromFirstConnectionToMeshMs  *float64 `json:"time_from_first_connection_to_mesh_ready_ms"`

	PerNodeTimeToFirstConnectionMs          *float64 `json:"per_node_time_to_first_connection_ms"`
	PerNodeTimeToFullConnectivityMs         *float64 `json:"per_node_time_to_full_connectivity_ms"`
	PerNodeTimeToMeshReadyMs                *float64 `json:"per_node_time_to_mesh_ready_ms"`
	PerNodeTimeToFirstMDNSDiscoveryMs       *float64 `json:"per_node_time_to_first_mdns_discovery_ms"`
	PerNodeTimeToFirstRendezvousDiscoveryMs *float64 `json:"per_node_time_to_first_rendezvous_discovery_ms"`

	DeliveryRate       float64  `json:"delivery_rate"`
	Published          int      `json:"published"`
	ExpectedDeliveries int      `json:"expected_deliveries"`
	Received           int      `json:"received"`
	LatencyP50Ms       *float64 `json:"latency_p50_ms"`
	LatencyP95Ms       *float64 `json:"latency_p95_ms"`
	LatencyP99Ms       *float64 `json:"latency_p99_ms"`

	PeerCount          map[string]int               `json:"peer_count"`
	MDNSPeers          map[string]int               `json:"mdns_peers"`
	RendezvousPeers    map[string]int               `json:"rendezvous_peers"`
	DiscoveredBySource map[string]int               `json:"discovered_by_source"`
	ConnectedBySource  map[string]int               `json:"connected_by_source"`
	FirstDiscoverySrc  map[string]map[string]string `json:"first_discovery_source,omitempty"`
	FirstDiscoveryWins map[string]int               `json:"first_discovery_wins,omitempty"`

	SameSubnetPeers     *float64 `json:"same_subnet_peers,omitempty"`
	CrossSubnetPeers    *float64 `json:"cross_subnet_peers,omitempty"`
	CrossSubnetDelivery *float64 `json:"cross_subnet_delivery_rate,omitempty"`

	DHTRoutingTable map[string]int  `json:"dht_routing_table,omitempty"`
	DHTServerMode   map[string]bool `json:"dht_server_mode,omitempty"`
	Notes           []string        `json:"notes,omitempty"`
}

// AnalyzeRun computes discovery, connectivity, mesh, delivery, and latency metrics.
func AnalyzeRun(traces []NodeTrace) RunMetrics {
	m := RunMetrics{
		Nodes:              len(traces),
		PeerCount:          map[string]int{},
		MDNSPeers:          map[string]int{},
		RendezvousPeers:    map[string]int{},
		DiscoveredBySource: map[string]int{},
		ConnectedBySource:  map[string]int{},
		FirstDiscoverySrc:  map[string]map[string]string{},
		FirstDiscoveryWins: map[string]int{},
		DHTRoutingTable:    map[string]int{},
		DHTServerMode:      map[string]bool{},
	}
	if len(traces) == 0 {
		m.Notes = append(m.Notes, "no event files")
		return m
	}

	starts := make([]int64, 0, len(traces))
	peerIDs := map[string]string{}
	for _, tr := range traces {
		peerIDs[tr.PeerID] = tr.Node
		starts = append(starts, startTime(tr))
	}
	minStart, maxStart := starts[0], starts[0]
	for _, ts := range starts[1:] {
		if ts < minStart {
			minStart = ts
		}
		if ts > maxStart {
			maxStart = ts
		}
	}
	// Cluster times use the first node start as the run baseline.
	// Launch stagger records how far behind the last node started.
	m.RunBaselineUnixNano = minStart
	if maxStart > minStart {
		m.LaunchStaggerMs = nsToMs(maxStart - minStart)
	}

	var (
		meshAfterConn                              []float64
		perNodeFirstConn, perNodeFull, perNodeMesh []float64
		perNodeMDNS, perNodeRendezvous             []float64
		latencies                                  []float64
		sameSubnet, crossSubnet                    []float64
		clusterFirstMDNS, clusterFirstRendezvous   int64
		clusterFirstConn, clusterFull, clusterMesh int64
		fullNodes, meshNodes                       int
	)
	published := map[string]struct{}{}
	received := map[string]map[string]struct{}{}
	crossPublished := map[string]string{}
	crossReceived := 0
	crossExpected := 0

	for _, tr := range traces {
		start := startTime(tr)
		connected := map[string]int64{}
		mdnsPeers := map[string]struct{}{}
		rendezvous := map[string]struct{}{}
		firstSrc := map[string]string{}
		var firstMDNS, firstRendezvous, firstConn, meshAt *int64
		recvSet := map[string]struct{}{}

		for _, ev := range tr.Events {
			switch ev.Type {
			case metrics.EventPeerDiscovered:
				src, _ := ev.Fields["source"].(string)
				if src != "" {
					m.DiscoveredBySource[src]++
				}
				remote, _ := ev.Fields["remote_peer"].(string)
				if remote == "" {
					continue
				}
				if _, seen := firstSrc[remote]; !seen && (src == metrics.SourceMDNS || src == metrics.SourceRendezvous) {
					firstSrc[remote] = src
					m.FirstDiscoveryWins[src]++
				}
				switch src {
				case metrics.SourceMDNS:
					mdnsPeers[remote] = struct{}{}
					if firstMDNS == nil {
						ts := ev.TsUnixNano
						firstMDNS = &ts
					}
				case metrics.SourceRendezvous, "dht":
					rendezvous[remote] = struct{}{}
					if firstRendezvous == nil {
						ts := ev.TsUnixNano
						firstRendezvous = &ts
					}
				}
			case metrics.EventPeerConnected:
				remote, _ := ev.Fields["remote_peer"].(string)
				source := connectionSource(ev)
				if remote == "" || source == metrics.SourceBootstrap {
					continue
				}
				if !knownPeer(traces, remote) {
					continue
				}
				if _, ok := connected[remote]; !ok {
					connected[remote] = ev.TsUnixNano
					m.ConnectedBySource[source]++
				}
				if firstConn == nil {
					ts := ev.TsUnixNano
					firstConn = &ts
				}
			case metrics.EventMeshPeer:
				if meshAt == nil {
					ts := ev.TsUnixNano
					meshAt = &ts
				}
			case metrics.EventMessagePublish:
				sender, _ := ev.Fields["sender_id"].(string)
				seq := asUint64(ev.Fields["seq"])
				key := messageKey(sender, seq)
				published[key] = struct{}{}
				crossPublished[key] = tr.Node
			case metrics.EventMessageReceived:
				sender, _ := ev.Fields["sender_id"].(string)
				seq := asUint64(ev.Fields["seq"])
				recvSet[messageKey(sender, seq)] = struct{}{}
				if lat, ok := asFloat(ev.Fields["latency_ms"]); ok {
					latencies = append(latencies, lat)
				}
			case metrics.EventDHTStatus:
				if rt, ok := asFloat(ev.Fields["routing_table"]); ok {
					m.DHTRoutingTable[tr.Node] = int(rt)
				}
				if sm, ok := ev.Fields["server_mode"].(bool); ok {
					m.DHTServerMode[tr.Node] = sm
				}
			}
		}

		m.PeerCount[tr.Node] = len(connected)
		m.MDNSPeers[tr.Node] = len(mdnsPeers)
		m.RendezvousPeers[tr.Node] = len(rendezvous)
		m.FirstDiscoverySrc[tr.Node] = firstSrc
		received[tr.Node] = recvSet

		if start > 0 && firstConn != nil {
			perNodeFirstConn = append(perNodeFirstConn, nsToMs(*firstConn-start))
		}
		if start > 0 && firstMDNS != nil {
			perNodeMDNS = append(perNodeMDNS, nsToMs(*firstMDNS-start))
		}
		if start > 0 && firstRendezvous != nil {
			perNodeRendezvous = append(perNodeRendezvous, nsToMs(*firstRendezvous-start))
		}
		if start > 0 && meshAt != nil {
			perNodeMesh = append(perNodeMesh, nsToMs(*meshAt-start))
		}
		if firstConn != nil && meshAt != nil && *meshAt >= *firstConn {
			meshAfterConn = append(meshAfterConn, nsToMs(*meshAt-*firstConn))
		}

		need := len(traces) - 1
		if start > 0 && need > 0 && len(connected) >= need {
			var last int64
			for _, ts := range connected {
				if ts > last {
					last = ts
				}
			}
			perNodeFull = append(perNodeFull, nsToMs(last-start))
		}

		if firstMDNS != nil && (clusterFirstMDNS == 0 || *firstMDNS < clusterFirstMDNS) {
			clusterFirstMDNS = *firstMDNS
		}
		if firstRendezvous != nil && (clusterFirstRendezvous == 0 || *firstRendezvous < clusterFirstRendezvous) {
			clusterFirstRendezvous = *firstRendezvous
		}
		if firstConn != nil && (clusterFirstConn == 0 || *firstConn < clusterFirstConn) {
			clusterFirstConn = *firstConn
		}
		if meshAt != nil {
			meshNodes++
			if *meshAt > clusterMesh {
				clusterMesh = *meshAt
			}
		}
		if need > 0 && len(connected) >= need {
			fullNodes++
			var last int64
			for _, ts := range connected {
				if ts > last {
					last = ts
				}
			}
			if last > clusterFull {
				clusterFull = last
			}
		}

		if subnet := subnetOf(tr.Node); subnet != "" {
			var same, cross int
			for remote := range connected {
				other := peerIDs[remote]
				if subnetOf(other) == "" {
					continue
				}
				if subnetOf(other) == subnet {
					same++
				} else {
					cross++
				}
			}
			sameSubnet = append(sameSubnet, float64(same))
			crossSubnet = append(crossSubnet, float64(cross))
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
			if srcNode, ok := crossPublished[key]; ok {
				if subnetOf(srcNode) != "" && subnetOf(node) != "" && subnetOf(srcNode) != subnetOf(node) {
					crossReceived++
				}
			}
		}
	}
	if m.ExpectedDeliveries > 0 {
		m.DeliveryRate = float64(m.Received) / float64(m.ExpectedDeliveries)
	}
	for key, srcNode := range crossPublished {
		srcSubnet := subnetOf(srcNode)
		if srcSubnet == "" {
			continue
		}
		for _, tr := range traces {
			if tr.Node == srcNode || subnetOf(tr.Node) == "" || subnetOf(tr.Node) == srcSubnet {
				continue
			}
			crossExpected++
			_ = key
		}
	}
	if crossExpected > 0 {
		rate := float64(crossReceived) / float64(crossExpected)
		m.CrossSubnetDelivery = &rate
	}

	if minStart > 0 && clusterFirstMDNS > 0 {
		v := nsToMs(clusterFirstMDNS - minStart)
		m.TimeToFirstMDNSDiscoveryMs = &v
	}
	if minStart > 0 && clusterFirstRendezvous > 0 {
		v := nsToMs(clusterFirstRendezvous - minStart)
		m.TimeToFirstRendezvousDiscoveryMs = &v
	}
	if minStart > 0 && clusterFirstConn > 0 {
		v := nsToMs(clusterFirstConn - minStart)
		m.TimeToFirstConnectionMs = &v
	}
	if minStart > 0 && fullNodes == len(traces) && len(traces) > 1 {
		v := nsToMs(clusterFull - minStart)
		m.TimeToFullConnectivityMs = &v
	}
	if minStart > 0 && meshNodes == len(traces) {
		v := nsToMs(clusterMesh - minStart)
		m.TimeToMeshReadyMs = &v
	}
	m.TimeFromFirstConnectionToMeshMs = medianPtr(meshAfterConn)
	m.PerNodeTimeToFirstConnectionMs = medianPtr(perNodeFirstConn)
	m.PerNodeTimeToFullConnectivityMs = medianPtr(perNodeFull)
	m.PerNodeTimeToMeshReadyMs = medianPtr(perNodeMesh)
	m.PerNodeTimeToFirstMDNSDiscoveryMs = medianPtr(perNodeMDNS)
	m.PerNodeTimeToFirstRendezvousDiscoveryMs = medianPtr(perNodeRendezvous)
	m.LatencyP50Ms = percentilePtr(latencies, 50)
	m.LatencyP95Ms = percentilePtr(latencies, 95)
	m.LatencyP99Ms = percentilePtr(latencies, 99)
	m.SameSubnetPeers = medianPtr(sameSubnet)
	m.CrossSubnetPeers = medianPtr(crossSubnet)
	if len(m.FirstDiscoveryWins) == 0 {
		m.FirstDiscoveryWins = nil
		m.FirstDiscoverySrc = nil
	}
	return m
}

// Aggregate is the distribution of run metrics across repeated runs.
type Aggregate struct {
	Runs int `json:"runs"`

	LaunchStaggerMs                  *Summary `json:"launch_stagger_ms"`
	TimeToFirstMDNSDiscoveryMs       *Summary `json:"time_to_first_mdns_discovery_ms"`
	TimeToFirstRendezvousDiscoveryMs *Summary `json:"time_to_first_rendezvous_discovery_ms"`
	TimeToFirstConnectionMs          *Summary `json:"time_to_first_connection_ms"`
	TimeToFullConnectivityMs         *Summary `json:"time_to_full_connectivity_ms"`
	TimeToMeshReadyMs                *Summary `json:"time_to_mesh_ready_ms"`
	TimeFromFirstConnectionToMeshMs  *Summary `json:"time_from_first_connection_to_mesh_ready_ms"`
	PerNodeTimeToFirstConnectionMs   *Summary `json:"per_node_time_to_first_connection_ms"`
	PerNodeTimeToFullConnectivityMs  *Summary `json:"per_node_time_to_full_connectivity_ms"`
	DeliveryRate                     *Summary `json:"delivery_rate"`
	LatencyP50Ms                     *Summary `json:"latency_p50_ms"`
	LatencyP95Ms                     *Summary `json:"latency_p95_ms"`
	LatencyP99Ms                     *Summary `json:"latency_p99_ms"`
	PeerCount                        *Summary `json:"peer_count"`
	MDNSPeerCount                    *Summary `json:"mdns_peer_count"`
	RendezvousPeerCount              *Summary `json:"rendezvous_peer_count"`
	SameSubnetPeers                  *Summary `json:"same_subnet_peers,omitempty"`
	CrossSubnetPeers                 *Summary `json:"cross_subnet_peers,omitempty"`
	CrossSubnetDelivery              *Summary `json:"cross_subnet_delivery_rate,omitempty"`
}

func AggregateRuns(runs []RunMetrics) Aggregate {
	agg := Aggregate{Runs: len(runs)}
	var stagger, mdns, rendezvous, firstConn, full, mesh, meshAfter []float64
	var perConn, perFull, delivery, p50, p95, p99, peers, mdnsN, rendezvousN []float64
	var same, cross, crossDel []float64
	for _, r := range runs {
		stagger = append(stagger, r.LaunchStaggerMs)
		appendPtr(&mdns, r.TimeToFirstMDNSDiscoveryMs)
		appendPtr(&rendezvous, r.TimeToFirstRendezvousDiscoveryMs)
		appendPtr(&firstConn, r.TimeToFirstConnectionMs)
		appendPtr(&full, r.TimeToFullConnectivityMs)
		appendPtr(&mesh, r.TimeToMeshReadyMs)
		appendPtr(&meshAfter, r.TimeFromFirstConnectionToMeshMs)
		appendPtr(&perConn, r.PerNodeTimeToFirstConnectionMs)
		appendPtr(&perFull, r.PerNodeTimeToFullConnectivityMs)
		delivery = append(delivery, r.DeliveryRate)
		appendPtr(&p50, r.LatencyP50Ms)
		appendPtr(&p95, r.LatencyP95Ms)
		appendPtr(&p99, r.LatencyP99Ms)
		if v, ok := meanMap(r.PeerCount); ok {
			peers = append(peers, v)
		}
		if v, ok := meanMap(r.MDNSPeers); ok {
			mdnsN = append(mdnsN, v)
		}
		if v, ok := meanMap(r.RendezvousPeers); ok {
			rendezvousN = append(rendezvousN, v)
		}
		appendPtr(&same, r.SameSubnetPeers)
		appendPtr(&cross, r.CrossSubnetPeers)
		appendPtr(&crossDel, r.CrossSubnetDelivery)
	}
	agg.LaunchStaggerMs = summarize(stagger)
	agg.TimeToFirstMDNSDiscoveryMs = summarize(mdns)
	agg.TimeToFirstRendezvousDiscoveryMs = summarize(rendezvous)
	agg.TimeToFirstConnectionMs = summarize(firstConn)
	agg.TimeToFullConnectivityMs = summarize(full)
	agg.TimeToMeshReadyMs = summarize(mesh)
	agg.TimeFromFirstConnectionToMeshMs = summarize(meshAfter)
	agg.PerNodeTimeToFirstConnectionMs = summarize(perConn)
	agg.PerNodeTimeToFullConnectivityMs = summarize(perFull)
	agg.DeliveryRate = summarize(delivery)
	agg.LatencyP50Ms = summarize(p50)
	agg.LatencyP95Ms = summarize(p95)
	agg.LatencyP99Ms = summarize(p99)
	agg.PeerCount = summarize(peers)
	agg.MDNSPeerCount = summarize(mdnsN)
	agg.RendezvousPeerCount = summarize(rendezvousN)
	agg.SameSubnetPeers = summarize(same)
	agg.CrossSubnetPeers = summarize(cross)
	agg.CrossSubnetDelivery = summarize(crossDel)
	return agg
}

func appendPtr(dst *[]float64, v *float64) {
	if v != nil {
		*dst = append(*dst, *v)
	}
}

func medianPtr(values []float64) *float64 {
	return percentilePtr(values, 50)
}

func percentilePtr(values []float64, p float64) *float64 {
	v, ok := percentile(values, p)
	if !ok {
		return nil
	}
	return &v
}

func meanMap(values map[string]int) (float64, bool) {
	if len(values) == 0 {
		return 0, false
	}
	var sum float64
	for _, c := range values {
		sum += float64(c)
	}
	return sum / float64(len(values)), true
}

func connectionSource(ev metrics.Event) string {
	if src, _ := ev.Fields["source"].(string); src != "" {
		if src == "dht" {
			return metrics.SourceRendezvous
		}
		return src
	}
	if boot, _ := ev.Fields["bootstrap"].(bool); boot {
		return metrics.SourceBootstrap
	}
	return metrics.SourceDHTRouting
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
		if ev.Type == metrics.EventStart {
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

func messageKey(sender string, seq uint64) string {
	return fmt.Sprintf("%s/%d", sender, seq)
}

func subnetOf(node string) string {
	switch {
	case strings.HasPrefix(node, "node-a-"):
		return "a"
	case strings.HasPrefix(node, "node-b-"):
		return "b"
	default:
		return ""
	}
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
