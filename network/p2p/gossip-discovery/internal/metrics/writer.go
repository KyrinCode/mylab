package metrics

import (
	"encoding/json"
	"os"
	"sync"
	"time"
)

// Writer appends timestamped events to a JSONL file.
type Writer struct {
	mu     sync.Mutex
	file   *os.File
	node   string
	peerID string
}

func NewWriter(path, node, peerID string) (*Writer, error) {
	if path == "" {
		return &Writer{node: node, peerID: peerID}, nil
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o644)
	if err != nil {
		return nil, err
	}
	return &Writer{file: f, node: node, peerID: peerID}, nil
}

func (w *Writer) SetPeerID(peerID string) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.peerID = peerID
}

func (w *Writer) Emit(eventType string, fields map[string]any) {
	if w == nil {
		return
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.file == nil {
		return
	}
	ev := Event{
		TsUnixNano: time.Now().UnixNano(),
		Node:       w.node,
		PeerID:     w.peerID,
		Type:       eventType,
		Fields:     fields,
	}
	enc := json.NewEncoder(w.file)
	_ = enc.Encode(ev)
}

func (w *Writer) Close() error {
	if w == nil || w.file == nil {
		return nil
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	err := w.file.Close()
	w.file = nil
	return err
}
