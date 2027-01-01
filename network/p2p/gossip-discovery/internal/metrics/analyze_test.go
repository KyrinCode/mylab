package metrics

import (
	"os"
	"path/filepath"
	"testing"
)

func TestAnalyzeRunDeliveryAndLatency(t *testing.T) {
	dir := t.TempDir()
	writeJSONL(t, filepath.Join(dir, "a.jsonl"), []string{
		`{"ts_unix_nano":1000000000,"node":"a","peer_id":"peer-a","type":"start"}`,
		`{"ts_unix_nano":1400000000,"node":"a","peer_id":"peer-a","type":"peer_discovered","fields":{"remote_peer":"peer-b","source":"rendezvous"}}`,
		`{"ts_unix_nano":1500000000,"node":"a","peer_id":"peer-a","type":"peer_connected","fields":{"remote_peer":"peer-b","source":"rendezvous","bootstrap":false}}`,
		`{"ts_unix_nano":1800000000,"node":"a","peer_id":"peer-a","type":"mesh_peer","fields":{"remote_peer":"peer-b"}}`,
		`{"ts_unix_nano":2000000000,"node":"a","peer_id":"peer-a","type":"message_published","fields":{"sender_id":"peer-a","seq":1}}`,
		`{"ts_unix_nano":2100000000,"node":"a","peer_id":"peer-a","type":"message_received","fields":{"sender_id":"peer-b","seq":1,"latency_ms":10}}`,
	})
	writeJSONL(t, filepath.Join(dir, "b.jsonl"), []string{
		`{"ts_unix_nano":1000000000,"node":"b","peer_id":"peer-b","type":"start"}`,
		`{"ts_unix_nano":1450000000,"node":"b","peer_id":"peer-b","type":"peer_discovered","fields":{"remote_peer":"peer-a","source":"rendezvous"}}`,
		`{"ts_unix_nano":1600000000,"node":"b","peer_id":"peer-b","type":"peer_connected","fields":{"remote_peer":"peer-a","source":"dht-routing","bootstrap":false}}`,
		`{"ts_unix_nano":1900000000,"node":"b","peer_id":"peer-b","type":"mesh_peer","fields":{"remote_peer":"peer-a"}}`,
		`{"ts_unix_nano":2000000000,"node":"b","peer_id":"peer-b","type":"message_published","fields":{"sender_id":"peer-b","seq":1}}`,
		`{"ts_unix_nano":2120000000,"node":"b","peer_id":"peer-b","type":"message_received","fields":{"sender_id":"peer-a","seq":1,"latency_ms":12}}`,
	})

	traces, err := LoadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	got := AnalyzeRun(traces)
	if got.Published != 2 {
		t.Fatalf("published=%d", got.Published)
	}
	if got.Received != 2 || got.ExpectedDeliveries != 2 {
		t.Fatalf("received=%d expected=%d", got.Received, got.ExpectedDeliveries)
	}
	if got.DeliveryRate != 1 {
		t.Fatalf("delivery=%v", got.DeliveryRate)
	}
	if got.TimeToFirstPeerMs == nil || *got.TimeToFirstPeerMs != 500 {
		t.Fatalf("first peer=%v", got.TimeToFirstPeerMs)
	}
	if got.TimeToFullConnectMs == nil || *got.TimeToFullConnectMs != 600 {
		t.Fatalf("full connect=%v", got.TimeToFullConnectMs)
	}
	if got.TimeToMeshReadyMs == nil || *got.TimeToMeshReadyMs != 900 {
		t.Fatalf("mesh=%v", got.TimeToMeshReadyMs)
	}
	if got.LatencyP50Ms == nil || *got.LatencyP50Ms != 10 {
		t.Fatalf("p50=%v", got.LatencyP50Ms)
	}
	if got.LatencyP95Ms == nil || *got.LatencyP95Ms != 12 {
		t.Fatalf("p95=%v", got.LatencyP95Ms)
	}
	if got.TimeToFirstRendezvousMs == nil || *got.TimeToFirstRendezvousMs != 400 {
		t.Fatalf("first rendezvous=%v", got.TimeToFirstRendezvousMs)
	}
	if got.RendezvousPeers["a"] != 1 || got.RendezvousPeers["b"] != 1 {
		t.Fatalf("rendezvous peers=%v", got.RendezvousPeers)
	}
	if got.ConnectedBySource["rendezvous"] != 1 || got.ConnectedBySource["dht-routing"] != 1 {
		t.Fatalf("connected by source=%v", got.ConnectedBySource)
	}
	if got.TimeFromFirstConnToMeshMs == nil || *got.TimeFromFirstConnToMeshMs != 300 {
		t.Fatalf("mesh after conn=%v", got.TimeFromFirstConnToMeshMs)
	}
}

func TestPercentileNearestRank(t *testing.T) {
	v, ok := Percentile([]float64{1, 2, 3, 4, 5}, 50)
	if !ok || v != 3 {
		t.Fatalf("p50=%v ok=%v", v, ok)
	}
}

func writeJSONL(t *testing.T, path string, lines []string) {
	t.Helper()
	f, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	for _, line := range lines {
		if _, err := f.WriteString(line + "\n"); err != nil {
			t.Fatal(err)
		}
	}
}
