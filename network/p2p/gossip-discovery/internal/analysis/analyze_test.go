package analysis

import (
	"os"
	"path/filepath"
	"testing"
)

func TestDedupeAndInboundBackfill(t *testing.T) {
	dir := t.TempDir()
	writeJSONL(t, filepath.Join(dir, "node-1.jsonl"), []string{
		`{"ts_unix_nano":1000000000,"node":"node-1","peer_id":"peer-a","type":"start"}`,
		`{"ts_unix_nano":1100000000,"node":"node-1","peer_id":"peer-a","type":"peer_discovered","fields":{"remote_peer":"peer-b","source":"mdns"}}`,
		`{"ts_unix_nano":1110000000,"node":"node-1","peer_id":"peer-a","type":"peer_discovered","fields":{"remote_peer":"peer-b","source":"mdns"}}`,
		`{"ts_unix_nano":1200000000,"node":"node-1","peer_id":"peer-a","type":"peer_connected","fields":{"remote_peer":"peer-b","source":"mdns","direction":"outbound"}}`,
		`{"ts_unix_nano":1800000000,"node":"node-1","peer_id":"peer-a","type":"first_graft","fields":{"remote_peer":"peer-b"}}`,
		`{"ts_unix_nano":1900000000,"node":"node-1","peer_id":"peer-a","type":"stop","fields":{"mesh_size":1}}`,
	})
	writeJSONL(t, filepath.Join(dir, "node-2.jsonl"), []string{
		`{"ts_unix_nano":1050000000,"node":"node-2","peer_id":"peer-b","type":"start"}`,
		`{"ts_unix_nano":1200000000,"node":"node-2","peer_id":"peer-b","type":"peer_connected","fields":{"remote_peer":"peer-a","source":"unknown","direction":"inbound"}}`,
		`{"ts_unix_nano":1300000000,"node":"node-2","peer_id":"peer-b","type":"peer_discovered","fields":{"remote_peer":"peer-a","source":"mdns"}}`,
		`{"ts_unix_nano":1850000000,"node":"node-2","peer_id":"peer-b","type":"first_graft","fields":{"remote_peer":"peer-a"}}`,
		`{"ts_unix_nano":1900000000,"node":"node-2","peer_id":"peer-b","type":"stop","fields":{"mesh_size":1}}`,
	})
	traces, err := LoadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	got, err := AnalyzeRun(traces)
	if err != nil {
		t.Fatal(err)
	}
	if got.MDNSPeers["node-1"] != 1 {
		t.Fatalf("deduped mdns peers=%d", got.MDNSPeers["node-1"])
	}
	if got.ConnectedBySource["mdns"] != 2 {
		t.Fatalf("backfilled sources=%v", got.ConnectedBySource)
	}
	if got.ConnectedBySource["dht-routing"] != 0 || got.ConnectedBySource["unknown"] != 0 {
		t.Fatalf("unexpected sources=%v", got.ConnectedBySource)
	}
	if got.ConnectedByDirection["inbound"]["mdns"] != 1 {
		t.Fatalf("direction=%v", got.ConnectedByDirection)
	}
	if got.MeshSize["node-1"] != 1 {
		t.Fatalf("mesh=%v", got.MeshSize)
	}
}

func TestBackfillUsesNearestOutboundWithinWindow(t *testing.T) {
	dir := t.TempDir()
	writeJSONL(t, filepath.Join(dir, "node-1.jsonl"), []string{
		`{"ts_unix_nano":1000000000,"node":"node-1","peer_id":"peer-a","type":"start"}`,
		`{"ts_unix_nano":1200000000,"node":"node-1","peer_id":"peer-a","type":"peer_connected","fields":{"remote_peer":"peer-b","source":"mdns","direction":"outbound"}}`,
		`{"ts_unix_nano":9000000000,"node":"node-1","peer_id":"peer-a","type":"peer_connected","fields":{"remote_peer":"peer-b","source":"dht-routing","direction":"outbound"}}`,
		`{"ts_unix_nano":9100000000,"node":"node-1","peer_id":"peer-a","type":"stop","fields":{"mesh_size":1}}`,
	})
	writeJSONL(t, filepath.Join(dir, "node-2.jsonl"), []string{
		`{"ts_unix_nano":1050000000,"node":"node-2","peer_id":"peer-b","type":"start"}`,
		`{"ts_unix_nano":1205000000,"node":"node-2","peer_id":"peer-b","type":"peer_connected","fields":{"remote_peer":"peer-a","source":"unknown","direction":"inbound"}}`,
		`{"ts_unix_nano":5000000000,"node":"node-2","peer_id":"peer-b","type":"peer_connected","fields":{"remote_peer":"peer-a","source":"unknown","direction":"inbound"}}`,
		`{"ts_unix_nano":9100000000,"node":"node-2","peer_id":"peer-b","type":"stop","fields":{"mesh_size":1}}`,
	})
	traces, err := LoadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	got, err := AnalyzeRun(traces)
	if err != nil {
		t.Fatal(err)
	}
	if got.ConnectedByDirection["inbound"]["mdns"] != 1 {
		t.Fatalf("first inbound should backfill to mdns: %v", got.ConnectedByDirection)
	}
	if got.ConnectedBySource["unknown"] != 0 {
		t.Fatalf("later reconnect is ignored after the first connection: %v", got.ConnectedBySource)
	}
	if got.ConnectedBySource["dht-routing"] != 0 {
		t.Fatalf("stale later outbound must not rewrite the first inbound: %v", got.ConnectedBySource)
	}
}

func TestConnectedWithoutPublishes(t *testing.T) {
	if !ConnectedWithoutPublishes(RunMetrics{PeerCount: map[string]int{"node-1": 4}, Published: 0}) {
		t.Fatal("expected connected run with zero publishes to be flagged")
	}
	if ConnectedWithoutPublishes(RunMetrics{PeerCount: map[string]int{"node-1": 0}, Published: 0}) {
		t.Fatal("zero peers and zero publishes is the no-connect case")
	}
	if ConnectedWithoutPublishes(RunMetrics{PeerCount: map[string]int{"node-1": 4}, Published: 4}) {
		t.Fatal("published run should not be flagged")
	}
}

func TestEmptyDirAndEmptyRunFail(t *testing.T) {
	if _, err := LoadDir(t.TempDir()); err == nil {
		t.Fatal("empty dir should fail")
	}
	if _, err := AnalyzeRun(nil); err == nil {
		t.Fatal("empty traces should fail")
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
