package analysis

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/runtime"
)

type dial struct {
	ts     int64
	source string
}

type RunMetrics struct {
	Nodes                            int                       `json:"nodes"`
	LaunchStaggerMs                  float64                   `json:"launch_stagger_ms"`
	TimeToFirstMDNSDiscoveryMs       *float64                  `json:"time_to_first_mdns_discovery_ms"`
	TimeToFirstRendezvousDiscoveryMs *float64                  `json:"time_to_first_rendezvous_discovery_ms"`
	TimeToFirstConnectionMs          *float64                  `json:"time_to_first_connection_ms"`
	TimeToFullConnectivityMs         *float64                  `json:"time_to_full_connectivity_ms"`
	TimeToFirstGraftMs               *float64                  `json:"time_to_first_graft_ms"`
	TimeFromFirstConnectionToGraftMs *float64                  `json:"time_from_first_connection_to_first_graft_ms"`
	DeliveryRate                     float64                   `json:"delivery_rate"`
	Published                        int                       `json:"published"`
	ExpectedDeliveries               int                       `json:"expected_deliveries"`
	Received                         int                       `json:"received"`
	LatencyP50Ms                     *float64                  `json:"latency_p50_ms"`
	LatencyP95Ms                     *float64                  `json:"latency_p95_ms"`
	LatencyP99Ms                     *float64                  `json:"latency_p99_ms"`
	PeerCount                        map[string]int            `json:"peer_count"`
	MDNSPeers                        map[string]int            `json:"mdns_peers"`
	RendezvousPeers                  map[string]int            `json:"rendezvous_peers"`
	MeshSize                         map[string]int            `json:"mesh_size"`
	ConnectedBySource                map[string]int            `json:"connected_by_source"`
	ConnectedByDirection             map[string]map[string]int `json:"connected_by_direction"`
	FirstDiscoveryWins               map[string]int            `json:"first_discovery_wins,omitempty"`
	SubnetASame                      *float64                  `json:"subnet_a_same_peers,omitempty"`
	SubnetACross                     *float64                  `json:"subnet_a_cross_peers,omitempty"`
	SubnetBSame                      *float64                  `json:"subnet_b_same_peers,omitempty"`
	SubnetBCross                     *float64                  `json:"subnet_b_cross_peers,omitempty"`
	CrossSubnetDelivery              *float64                  `json:"cross_subnet_delivery_rate,omitempty"`
}

type connRec struct {
	remote    string
	source    string
	direction string
	ts        int64
}

func ConnectedWithoutPublishes(m RunMetrics) bool {
	total := 0
	for _, n := range m.PeerCount {
		total += n
	}
	return total > 0 && m.Published == 0
}

func AnalyzeRun(traces []NodeTrace) (RunMetrics, error) {
	m := RunMetrics{
		Nodes: len(traces), PeerCount: map[string]int{}, MDNSPeers: map[string]int{},
		RendezvousPeers: map[string]int{}, MeshSize: map[string]int{},
		ConnectedBySource: map[string]int{}, ConnectedByDirection: map[string]map[string]int{},
		FirstDiscoveryWins: map[string]int{},
	}
	if len(traces) == 0 {
		return m, fmt.Errorf("no node traces")
	}

	byPeer := map[string]NodeTrace{}
	starts := make([]int64, 0, len(traces))
	for _, tr := range traces {
		byPeer[tr.PeerID] = tr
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
	if maxStart > minStart {
		m.LaunchStaggerMs = nsToMs(maxStart - minStart)
	}

	outbound := map[string]map[string][]dial{}
	for _, tr := range traces {
		outbound[tr.PeerID] = map[string][]dial{}
		for _, ev := range tr.Events {
			if ev.Type != runtime.EventPeerConnected {
				continue
			}
			if dir, _ := ev.Fields["direction"].(string); dir != "outbound" {
				continue
			}
			remote, _ := ev.Fields["remote_peer"].(string)
			src := sourceOf(ev)
			if remote != "" && src != "" && src != runtime.SourceUnknown {
				outbound[tr.PeerID][remote] = append(outbound[tr.PeerID][remote], dial{ts: ev.TsUnixNano, source: src})
			}
		}
	}

	var graftAfter []float64
	var latencies []float64
	var firstMDNS, firstRV, firstConn, firstGraft, fullAt int64
	graftNodes, fullNodes := 0, 0
	published := map[string]string{}
	received := map[string]map[string]struct{}{}
	var aSame, aCross, bSame, bCross []float64

	for _, tr := range traces {
		start := startTime(tr)
		discovered := map[string]string{}
		conns := map[string]connRec{}
		var nodeFirstConn, nodeGraft *int64
		recv := map[string]struct{}{}
		mesh := 0

		for _, ev := range tr.Events {
			switch ev.Type {
			case runtime.EventPeerDiscovered:
				remote, _ := ev.Fields["remote_peer"].(string)
				src, _ := ev.Fields["source"].(string)
				if remote == "" || src == "" {
					continue
				}
				key := remote + "/" + src
				if _, seen := discovered[key]; !seen {
					discovered[key] = src
				}
				if _, seen := discovered[remote]; !seen {
					discovered[remote] = src
					m.FirstDiscoveryWins[src]++
				}
			case runtime.EventPeerConnected:
				remote, _ := ev.Fields["remote_peer"].(string)
				if remote == "" || !knownPeer(traces, remote) {
					continue
				}
				src := sourceOf(ev)
				dir, _ := ev.Fields["direction"].(string)
				if src == runtime.SourceUnknown && dir == "inbound" {
					if back, ok := nearestDial(outbound[remote][tr.PeerID], ev.TsUnixNano, 2*time.Second); ok {
						src = back
					}
				}
				if src == runtime.SourceBootstrap {
					continue
				}
				if _, ok := conns[remote]; !ok {
					conns[remote] = connRec{remote: remote, source: src, direction: dir, ts: ev.TsUnixNano}
				}
				if nodeFirstConn == nil {
					ts := ev.TsUnixNano
					nodeFirstConn = &ts
				}
			case runtime.EventFirstGraft:
				if nodeGraft == nil {
					ts := ev.TsUnixNano
					nodeGraft = &ts
				}
			case runtime.EventMessagePublish:
				sender, _ := ev.Fields["sender_id"].(string)
				published[msgKey(sender, asUint(ev.Fields["seq"]))] = tr.Node
			case runtime.EventMessageReceived:
				sender, _ := ev.Fields["sender_id"].(string)
				recv[msgKey(sender, asUint(ev.Fields["seq"]))] = struct{}{}
				if lat, ok := asFloat(ev.Fields["latency_ms"]); ok {
					latencies = append(latencies, lat)
				}
			case runtime.EventStop:
				if v, ok := asFloat(ev.Fields["mesh_size"]); ok {
					mesh = int(v)
				}
			}
		}

		mdnsN, rvN := 0, 0
		var firstMDNSNode, firstRVNode int64
		for key, src := range discovered {
			if !strings.Contains(key, "/") {
				continue
			}
			switch src {
			case runtime.SourceMDNS:
				mdnsN++
			case runtime.SourceRendezvous:
				rvN++
			}
		}
		for _, ev := range tr.Events {
			if ev.Type != runtime.EventPeerDiscovered {
				continue
			}
			src, _ := ev.Fields["source"].(string)
			if src == runtime.SourceMDNS && (firstMDNSNode == 0 || ev.TsUnixNano < firstMDNSNode) {
				firstMDNSNode = ev.TsUnixNano
			}
			if src == runtime.SourceRendezvous && (firstRVNode == 0 || ev.TsUnixNano < firstRVNode) {
				firstRVNode = ev.TsUnixNano
			}
		}
		m.PeerCount[tr.Node] = len(conns)
		m.MDNSPeers[tr.Node] = mdnsN
		m.RendezvousPeers[tr.Node] = rvN
		m.MeshSize[tr.Node] = mesh
		received[tr.Node] = recv

		for _, c := range conns {
			m.ConnectedBySource[c.source]++
			if m.ConnectedByDirection[c.direction] == nil {
				m.ConnectedByDirection[c.direction] = map[string]int{}
			}
			m.ConnectedByDirection[c.direction][c.source]++
		}

		if firstMDNSNode > 0 && (firstMDNS == 0 || firstMDNSNode < firstMDNS) {
			firstMDNS = firstMDNSNode
		}
		if firstRVNode > 0 && (firstRV == 0 || firstRVNode < firstRV) {
			firstRV = firstRVNode
		}
		if nodeFirstConn != nil && (firstConn == 0 || *nodeFirstConn < firstConn) {
			firstConn = *nodeFirstConn
		}
		if nodeGraft != nil {
			graftNodes++
			if *nodeGraft > firstGraft {
				firstGraft = *nodeGraft
			}
		}
		if nodeFirstConn != nil && nodeGraft != nil && *nodeGraft >= *nodeFirstConn {
			graftAfter = append(graftAfter, nsToMs(*nodeGraft-*nodeFirstConn))
		}
		need := len(traces) - 1
		if need > 0 && len(conns) >= need {
			fullNodes++
			var last int64
			for _, c := range conns {
				if c.ts > last {
					last = c.ts
				}
			}
			if last > fullAt {
				fullAt = last
			}
		}
		if side := subnetOf(tr.Node); side != "" {
			var same, cross int
			for remote := range conns {
				other := byPeer[remote].Node
				if subnetOf(other) == "" {
					continue
				}
				if subnetOf(other) == side {
					same++
				} else {
					cross++
				}
			}
			if side == "a" {
				aSame = append(aSame, float64(same))
				aCross = append(aCross, float64(cross))
			} else {
				bSame = append(bSame, float64(same))
				bCross = append(bCross, float64(cross))
			}
		}
		_ = start
	}

	m.Published = len(published)
	m.ExpectedDeliveries = m.Published * (len(traces) - 1)
	crossRecv, crossExp := 0, 0
	for node, keys := range received {
		for key := range keys {
			if senderOf(key) == peerOf(traces, node) {
				continue
			}
			if src, ok := published[key]; ok {
				m.Received++
				if subnetOf(src) != "" && subnetOf(node) != "" && subnetOf(src) != subnetOf(node) {
					crossRecv++
				}
			}
		}
	}
	if m.ExpectedDeliveries > 0 {
		m.DeliveryRate = float64(m.Received) / float64(m.ExpectedDeliveries)
	}
	for _, src := range published {
		if subnetOf(src) == "" {
			continue
		}
		for _, tr := range traces {
			if tr.Node != src && subnetOf(tr.Node) != "" && subnetOf(tr.Node) != subnetOf(src) {
				crossExp++
			}
		}
	}
	if crossExp > 0 {
		rate := float64(crossRecv) / float64(crossExp)
		m.CrossSubnetDelivery = &rate
	}

	if minStart > 0 && firstMDNS > 0 {
		v := nsToMs(firstMDNS - minStart)
		m.TimeToFirstMDNSDiscoveryMs = &v
	}
	if minStart > 0 && firstRV > 0 {
		v := nsToMs(firstRV - minStart)
		m.TimeToFirstRendezvousDiscoveryMs = &v
	}
	if minStart > 0 && firstConn > 0 {
		v := nsToMs(firstConn - minStart)
		m.TimeToFirstConnectionMs = &v
	}
	if minStart > 0 && fullNodes == len(traces) && len(traces) > 1 {
		v := nsToMs(fullAt - minStart)
		m.TimeToFullConnectivityMs = &v
	}
	if minStart > 0 && graftNodes == len(traces) {
		v := nsToMs(firstGraft - minStart)
		m.TimeToFirstGraftMs = &v
	}
	m.TimeFromFirstConnectionToGraftMs = medianPtr(graftAfter)
	m.LatencyP50Ms = percentilePtr(latencies, 50)
	m.LatencyP95Ms = percentilePtr(latencies, 95)
	m.LatencyP99Ms = percentilePtr(latencies, 99)
	m.SubnetASame = medianPtr(aSame)
	m.SubnetACross = medianPtr(aCross)
	m.SubnetBSame = medianPtr(bSame)
	m.SubnetBCross = medianPtr(bCross)
	if len(m.FirstDiscoveryWins) == 0 {
		m.FirstDiscoveryWins = nil
	}
	return m, nil
}

func nearestDial(dials []dial, at int64, window time.Duration) (string, bool) {
	best := ""
	bestDelta := int64(window) + 1
	for _, d := range dials {
		delta := d.ts - at
		if delta < 0 {
			delta = -delta
		}
		if delta <= int64(window) && delta < bestDelta {
			best = d.source
			bestDelta = delta
		}
	}
	return best, best != ""
}

type Aggregate struct {
	Runs                             int      `json:"runs"`
	LaunchStaggerMs                  *Summary `json:"launch_stagger_ms"`
	TimeToFirstMDNSDiscoveryMs       *Summary `json:"time_to_first_mdns_discovery_ms"`
	TimeToFirstRendezvousDiscoveryMs *Summary `json:"time_to_first_rendezvous_discovery_ms"`
	TimeToFirstConnectionMs          *Summary `json:"time_to_first_connection_ms"`
	TimeToFullConnectivityMs         *Summary `json:"time_to_full_connectivity_ms"`
	TimeToFirstGraftMs               *Summary `json:"time_to_first_graft_ms"`
	TimeFromFirstConnectionToGraftMs *Summary `json:"time_from_first_connection_to_first_graft_ms"`
	DeliveryRate                     *Summary `json:"delivery_rate"`
	LatencyP50Ms                     *Summary `json:"latency_p50_ms"`
	LatencyP95Ms                     *Summary `json:"latency_p95_ms"`
	LatencyP99Ms                     *Summary `json:"latency_p99_ms"`
	PeerCount                        *Summary `json:"peer_count"`
	MeshSize                         *Summary `json:"mesh_size"`
	MDNSPeerCount                    *Summary `json:"mdns_peer_count"`
	RendezvousPeerCount              *Summary `json:"rendezvous_peer_count"`
	SubnetASame                      *Summary `json:"subnet_a_same_peers,omitempty"`
	SubnetACross                     *Summary `json:"subnet_a_cross_peers,omitempty"`
	SubnetBSame                      *Summary `json:"subnet_b_same_peers,omitempty"`
	SubnetBCross                     *Summary `json:"subnet_b_cross_peers,omitempty"`
	CrossSubnetDelivery              *Summary `json:"cross_subnet_delivery_rate,omitempty"`
}

func AggregateRuns(runs []RunMetrics) Aggregate {
	agg := Aggregate{Runs: len(runs)}
	var stagger, mdns, rv, conn, full, graft, after, delivery, p50, p95, p99 []float64
	var peers, mesh, mdnsN, rvN, aSame, aCross, bSame, bCross, crossDel []float64
	for _, r := range runs {
		stagger = append(stagger, r.LaunchStaggerMs)
		appendPtr(&mdns, r.TimeToFirstMDNSDiscoveryMs)
		appendPtr(&rv, r.TimeToFirstRendezvousDiscoveryMs)
		appendPtr(&conn, r.TimeToFirstConnectionMs)
		appendPtr(&full, r.TimeToFullConnectivityMs)
		appendPtr(&graft, r.TimeToFirstGraftMs)
		appendPtr(&after, r.TimeFromFirstConnectionToGraftMs)
		delivery = append(delivery, r.DeliveryRate)
		appendPtr(&p50, r.LatencyP50Ms)
		appendPtr(&p95, r.LatencyP95Ms)
		appendPtr(&p99, r.LatencyP99Ms)
		if v, ok := meanMap(r.PeerCount); ok {
			peers = append(peers, v)
		}
		if v, ok := meanMap(r.MeshSize); ok {
			mesh = append(mesh, v)
		}
		if v, ok := meanMap(r.MDNSPeers); ok {
			mdnsN = append(mdnsN, v)
		}
		if v, ok := meanMap(r.RendezvousPeers); ok {
			rvN = append(rvN, v)
		}
		appendPtr(&aSame, r.SubnetASame)
		appendPtr(&aCross, r.SubnetACross)
		appendPtr(&bSame, r.SubnetBSame)
		appendPtr(&bCross, r.SubnetBCross)
		appendPtr(&crossDel, r.CrossSubnetDelivery)
	}
	agg.LaunchStaggerMs = summarize(stagger)
	agg.TimeToFirstMDNSDiscoveryMs = summarize(mdns)
	agg.TimeToFirstRendezvousDiscoveryMs = summarize(rv)
	agg.TimeToFirstConnectionMs = summarize(conn)
	agg.TimeToFullConnectivityMs = summarize(full)
	agg.TimeToFirstGraftMs = summarize(graft)
	agg.TimeFromFirstConnectionToGraftMs = summarize(after)
	agg.DeliveryRate = summarize(delivery)
	agg.LatencyP50Ms = summarize(p50)
	agg.LatencyP95Ms = summarize(p95)
	agg.LatencyP99Ms = summarize(p99)
	agg.PeerCount = summarize(peers)
	agg.MeshSize = summarize(mesh)
	agg.MDNSPeerCount = summarize(mdnsN)
	agg.RendezvousPeerCount = summarize(rvN)
	agg.SubnetASame = summarize(aSame)
	agg.SubnetACross = summarize(aCross)
	agg.SubnetBSame = summarize(bSame)
	agg.SubnetBCross = summarize(bCross)
	agg.CrossSubnetDelivery = summarize(crossDel)
	return agg
}

type JoinerMetrics struct {
	Name                string `json:"name"`
	RendezvousPeers     int    `json:"rendezvous_peers"`
	ConnectedPeers      int    `json:"connected_peers"`
	Received            int    `json:"received"`
	MeshSize            int    `json:"mesh_size"`
	OriginalsConnected  int    `json:"originals_connected"`
	OriginalsDiscovered int    `json:"originals_discovered"`
}

func AnalyzeJoiners(dir string) ([]JoinerMetrics, error) {
	originals, err := LoadDir(dir)
	if err != nil {
		return nil, err
	}
	joiners, err := LoadJoiners(dir)
	if err != nil {
		return nil, err
	}
	var out []JoinerMetrics
	for _, j := range joiners {
		jm := JoinerMetrics{Name: j.Node}
		rv := map[string]struct{}{}
		conn := map[string]struct{}{}
		for _, ev := range j.Events {
			switch ev.Type {
			case runtime.EventPeerDiscovered:
				if src, _ := ev.Fields["source"].(string); src == runtime.SourceRendezvous {
					if remote, _ := ev.Fields["remote_peer"].(string); remote != "" {
						rv[remote] = struct{}{}
					}
				}
			case runtime.EventPeerConnected:
				if boot, _ := ev.Fields["bootstrap"].(bool); boot {
					continue
				}
				if remote, _ := ev.Fields["remote_peer"].(string); remote != "" {
					conn[remote] = struct{}{}
				}
			case runtime.EventMessageReceived:
				jm.Received++
			case runtime.EventStop:
				if v, ok := asFloat(ev.Fields["mesh_size"]); ok {
					jm.MeshSize = int(v)
				}
			}
		}
		jm.RendezvousPeers = len(rv)
		jm.ConnectedPeers = len(conn)
		for _, o := range originals {
			connected, discovered := false, false
			for _, ev := range o.Events {
				remote, _ := ev.Fields["remote_peer"].(string)
				if remote != j.PeerID {
					continue
				}
				if ev.Type == runtime.EventPeerConnected {
					connected = true
				}
				if ev.Type == runtime.EventPeerDiscovered {
					discovered = true
				}
			}
			if connected {
				jm.OriginalsConnected++
			}
			if discovered {
				jm.OriginalsDiscovered++
			}
		}
		out = append(out, jm)
	}
	return out, nil
}

type AfterKill struct {
	DeliveryRate      float64 `json:"delivery_rate"`
	CrossDeliveryRate float64 `json:"cross_subnet_delivery_rate"`
	Received          int     `json:"received"`
	Expected          int     `json:"expected"`
	CrossReceived     int     `json:"cross_received"`
	CrossExpected     int     `json:"cross_expected"`
}

func AnalyzeAfterKill(dir string) (*AfterKill, error) {
	raw, err := os.ReadFile(filepath.Join(dir, "bootnode-killed-at"))
	if err != nil {
		return nil, err
	}
	var killed int64
	if _, err := fmt.Sscan(strings.TrimSpace(string(raw)), &killed); err != nil {
		return nil, err
	}
	traces, err := LoadDir(dir)
	if err != nil {
		return nil, err
	}
	published := map[string]string{}
	for _, tr := range traces {
		for _, ev := range tr.Events {
			if ev.Type == runtime.EventMessagePublish && ev.TsUnixNano >= killed {
				sender, _ := ev.Fields["sender_id"].(string)
				published[msgKey(sender, asUint(ev.Fields["seq"]))] = tr.Node
			}
		}
	}
	out := &AfterKill{}
	for _, tr := range traces {
		got := map[string]struct{}{}
		for _, ev := range tr.Events {
			if ev.Type == runtime.EventMessageReceived && ev.TsUnixNano >= killed {
				sender, _ := ev.Fields["sender_id"].(string)
				got[msgKey(sender, asUint(ev.Fields["seq"]))] = struct{}{}
			}
		}
		for key, src := range published {
			if src == tr.Node {
				continue
			}
			out.Expected++
			cross := subnetOf(src) != "" && subnetOf(tr.Node) != "" && subnetOf(src) != subnetOf(tr.Node)
			if cross {
				out.CrossExpected++
			}
			if _, ok := got[key]; ok {
				out.Received++
				if cross {
					out.CrossReceived++
				}
			}
		}
	}
	if out.Expected > 0 {
		out.DeliveryRate = float64(out.Received) / float64(out.Expected)
	}
	if out.CrossExpected > 0 {
		out.CrossDeliveryRate = float64(out.CrossReceived) / float64(out.CrossExpected)
	}
	return out, nil
}

func sourceOf(ev runtime.Event) string {
	if src, _ := ev.Fields["source"].(string); src != "" {
		return src
	}
	if boot, _ := ev.Fields["bootstrap"].(bool); boot {
		return runtime.SourceBootstrap
	}
	return runtime.SourceUnknown
}

func startTime(tr NodeTrace) int64 {
	for _, ev := range tr.Events {
		if ev.Type == runtime.EventStart {
			return ev.TsUnixNano
		}
	}
	return 0
}

func knownPeer(traces []NodeTrace, id string) bool {
	for _, tr := range traces {
		if tr.PeerID == id {
			return true
		}
	}
	return false
}

func peerOf(traces []NodeTrace, node string) string {
	for _, tr := range traces {
		if tr.Node == node {
			return tr.PeerID
		}
	}
	return ""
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

func msgKey(sender string, seq uint64) string { return fmt.Sprintf("%s/%d", sender, seq) }

func senderOf(key string) string {
	i := strings.LastIndex(key, "/")
	if i < 0 {
		return key
	}
	return key[:i]
}

func appendPtr(dst *[]float64, v *float64) {
	if v != nil {
		*dst = append(*dst, *v)
	}
}

func medianPtr(values []float64) *float64 { return percentilePtr(values, 50) }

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

func asUint(v any) uint64 {
	switch n := v.(type) {
	case float64:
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
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	default:
		return 0, false
	}
}
