package analysis

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/KyrinCode/mylab/network/p2p/gossip-discovery/internal/runtime"
)

type NodeTrace struct {
	Path   string
	Node   string
	PeerID string
	Events []runtime.Event
}

func LoadDir(dir string) ([]NodeTrace, error) {
	traces, err := loadMatching(dir, func(name string) bool {
		return strings.HasPrefix(name, "node-") && strings.HasSuffix(name, ".jsonl")
	})
	if err != nil {
		return nil, err
	}
	if len(traces) == 0 {
		return nil, fmt.Errorf("%s: no node traces", dir)
	}
	return traces, nil
}

func LoadJoiners(dir string) ([]NodeTrace, error) {
	return loadMatching(dir, func(name string) bool {
		return strings.HasPrefix(name, "joiner-") && strings.HasSuffix(name, ".jsonl")
	})
}

func loadMatching(dir string, keep func(string) bool) ([]NodeTrace, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	var traces []NodeTrace
	for _, e := range entries {
		if e.IsDir() || !keep(e.Name()) {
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

func RequireFiles(dir string, names []string) error {
	for _, name := range names {
		path := filepath.Join(dir, name)
		info, err := os.Stat(path)
		if err != nil {
			return fmt.Errorf("missing %s", name)
		}
		if info.Size() == 0 {
			return fmt.Errorf("empty %s", name)
		}
	}
	return nil
}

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
		var ev runtime.Event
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
	if tr.Node == "" {
		tr.Node = strings.TrimSuffix(filepath.Base(path), ".jsonl")
	}
	return tr, sc.Err()
}
