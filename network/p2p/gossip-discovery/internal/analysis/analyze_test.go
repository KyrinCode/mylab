package analysis

import (
	"os"
	"path/filepath"
	"testing"
)

func TestAnalyzeRunSeparatesDiscoveryFromConnection(t *testing.T) {
	dir := t.TempDir()
	writeJSONL(t, filepath.Join(dir, "node-1.jsonl"), []string{
		`{"ts_unix_nano":1000000000,"node":"node-1","peer_id":"peer-a","type":"start"}`,
		`{"ts_unix_nano":1200000000,"node":"node-1","peer_id":"peer-a","type":"peer_connected","fields":{"remote_peer":"peer-b","source":"dht-routing"}}`,
		`{"ts_unix_nano":1800000000,"node":"node-1","peer_id":"peer-a","type":"mesh_peer","fields":{"remote_peer":"peer-b"}}`,
		`{"ts_unix_nano":2000000000,"node":"node-1","peer_id":"peer-a","type":"message_published","fields":{"sender_id":"peer-a","seq":1}}`,
		`{"ts_unix_nano":2100000000,"node":"node-1","peer_id":"peer-a","type":"message_received","fields":{"sender_id":"peer-b","seq":1,"latency_ms":10}}`,
	})
	writeJSONL(t, filepath.Join(dir, "node-2.jsonl"), []string{
		`{"ts_unix_nano":1100000000,"node":"node-2","peer_id":"peer-b","type":"start"}`,
		`{"ts_unix_nano":1300000000,"node":"node-2","peer_id":"peer-b","type":"peer_connected","fields":{"remote_peer":"peer-a","source":"dht-routing"}}`,
		`{"ts_unix_nano":1900000000,"node":"node-2","peer_id":"peer-b","type":"mesh_peer","fields":{"remote_peer":"peer-a"}}`,
		`{"ts_unix_nano":2000000000,"node":"node-2","peer_id":"peer-b","type":"message_published","fields":{"sender_id":"peer-b","seq":1}}`,
		`{"ts_unix_nano":2120000000,"node":"node-2","peer_id":"peer-b","type":"message_received","fields":{"sender_id":"peer-a","seq":1,"latency_ms":12}}`,
	})

	traces, err := LoadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	got := AnalyzeRun(traces)
	if got.TimeToFirstRendezvousDiscoveryMs != nil {
		t.Fatalf("expected no rendezvous discovery, got %v", *got.TimeToFirstRendezvousDiscoveryMs)
	}
	if got.TimeToFirstConnectionMs == nil || *got.TimeToFirstConnectionMs != 200 {
		t.Fatalf("first connection=%v", got.TimeToFirstConnectionMs)
	}
	if got.LaunchStaggerMs != 100 {
		t.Fatalf("stagger=%v", got.LaunchStaggerMs)
	}
	if got.DeliveryRate != 1 {
		t.Fatalf("delivery=%v", got.DeliveryRate)
	}
	if got.LatencyP99Ms == nil || *got.LatencyP99Ms != 12 {
		t.Fatalf("p99=%v", got.LatencyP99Ms)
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
