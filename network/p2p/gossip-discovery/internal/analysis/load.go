package analysis

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/metrics"
)

// NodeTrace is the parsed event stream of one node.
type NodeTrace struct {
	Path   string
	Node   string
	PeerID string
	Events []metrics.Event
}

// LoadDir reads JSONL traces. When node-*.jsonl files exist, only those
// original cluster members are loaded so late joiners do not change the
// connectivity denominator.
func LoadDir(dir string) ([]NodeTrace, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	preferNodes := false
	for _, e := range entries {
		if !e.IsDir() && strings.HasPrefix(e.Name(), "node-") && strings.HasSuffix(e.Name(), ".jsonl") {
			preferNodes = true
			break
		}
	}
	var traces []NodeTrace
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
		var ev metrics.Event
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
