package metrics

// Event names written to JSONL traces.
const (
	EventStart           = "start"
	EventPeerDiscovered  = "peer_discovered"
	EventPeerConnected   = "peer_connected"
	EventMeshPeer        = "mesh_peer"
	EventMessagePublish  = "message_published"
	EventMessageReceived = "message_received"
	EventDHTStatus       = "dht_status"
	EventAdvertise       = "advertise"
	EventStop            = "stop"
)

// Discovery sources recorded on peer_discovered events.
const (
	SourceMDNS = "mdns"
	SourceDHT  = "dht"
)

// Event is one timestamped JSONL record.
type Event struct {
	TsUnixNano int64          `json:"ts_unix_nano"`
	Node       string         `json:"node"`
	PeerID     string         `json:"peer_id"`
	Type       string         `json:"type"`
	Fields     map[string]any `json:"fields,omitempty"`
}
