package runtime

import (
	"encoding/json"
	"os"
	"sync"
	"time"
)

const (
	EventStart           = "start"
	EventPeerDiscovered  = "peer_discovered"
	EventPeerConnected   = "peer_connected"
	EventFirstGraft      = "first_graft"
	EventMeshPeer        = "mesh_peer"
	EventMessagePublish  = "message_published"
	EventMessageReceived = "message_received"
	EventStop            = "stop"
)

type Event struct {
	TsUnixNano int64          `json:"ts_unix_nano"`
	Node       string         `json:"node"`
	PeerID     string         `json:"peer_id"`
	Type       string         `json:"type"`
	Fields     map[string]any `json:"fields,omitempty"`
}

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

func (w *Writer) Emit(eventType string, fields map[string]any) {
	if w == nil || w.file == nil {
		return
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	_ = json.NewEncoder(w.file).Encode(Event{
		TsUnixNano: time.Now().UnixNano(),
		Node:       w.node,
		PeerID:     w.peerID,
		Type:       eventType,
		Fields:     fields,
	})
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
