package runtime

import (
	"context"
	"encoding/json"
	"log/slog"
	"sync"
	"time"

	pubsub "github.com/libp2p/go-libp2p-pubsub"
	pb "github.com/libp2p/go-libp2p-pubsub/pb"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
)

type Message struct {
	SenderID   string `json:"sender_id"`
	Seq        uint64 `json:"seq"`
	SentUnixNs int64  `json:"sent_unix_nano"`
	Body       string `json:"body,omitempty"`
}

type gossipService struct {
	host   host.Host
	topic  *pubsub.Topic
	sub    *pubsub.Subscription
	log    *slog.Logger
	writer *Writer
	mu     sync.Mutex
	grafts map[string]struct{}
}

type graftTracer struct{ svc *gossipService }

func (t *graftTracer) Trace(evt *pb.TraceEvent) {
	if evt == nil || evt.GetType() != pb.TraceEvent_GRAFT || evt.GetGraft() == nil {
		return
	}
	if topic := evt.GetGraft().GetTopic(); topic != "" && topic != DefaultTopic {
		return
	}
	pid, err := peer.IDFromBytes(evt.GetGraft().GetPeerID())
	if err != nil {
		return
	}
	t.svc.noteGraft(pid.String())
}

func startGossip(ctx context.Context, h host.Host, log *slog.Logger, writer *Writer) (*gossipService, error) {
	svc := &gossipService{host: h, log: log, writer: writer, grafts: map[string]struct{}{}}
	ps, err := pubsub.NewGossipSub(ctx, h, pubsub.WithEventTracer(&graftTracer{svc: svc}))
	if err != nil {
		return nil, err
	}
	topic, err := ps.Join(DefaultTopic)
	if err != nil {
		return nil, err
	}
	sub, err := topic.Subscribe()
	if err != nil {
		return nil, err
	}
	svc.topic = topic
	svc.sub = sub
	go svc.readLoop(ctx)
	return svc, nil
}

func (s *gossipService) noteGraft(peerID string) {
	s.mu.Lock()
	_, seen := s.grafts[peerID]
	first := len(s.grafts) == 0
	s.grafts[peerID] = struct{}{}
	s.mu.Unlock()
	if seen {
		return
	}
	s.writer.Emit(EventMeshPeer, map[string]any{"remote_peer": peerID})
	if first {
		s.writer.Emit(EventFirstGraft, map[string]any{"remote_peer": peerID})
	}
}

func (s *gossipService) meshSize() int {
	if s == nil || s.topic == nil {
		return 0
	}
	return len(s.topic.ListPeers())
}

func (s *gossipService) readLoop(ctx context.Context) {
	for {
		msg, err := s.sub.Next(ctx)
		if err != nil {
			return
		}
		if msg.ReceivedFrom == s.host.ID() {
			continue
		}
		var decoded Message
		if err := json.Unmarshal(msg.Data, &decoded); err != nil || decoded.SenderID == "" {
			s.log.Warn("drop malformed gossip message", "err", err)
			continue
		}
		latency := 0.0
		if decoded.SentUnixNs > 0 {
			latency = float64(time.Since(time.Unix(0, decoded.SentUnixNs)).Microseconds()) / 1000
		}
		s.writer.Emit(EventMessageReceived, map[string]any{
			"sender_id": decoded.SenderID, "seq": decoded.Seq, "sent_unix_nano": decoded.SentUnixNs,
			"from": msg.ReceivedFrom.String(), "latency_ms": latency,
		})
	}
}

func (s *gossipService) Publish(ctx context.Context, seq uint64, body string) error {
	msg := Message{SenderID: s.host.ID().String(), Seq: seq, SentUnixNs: time.Now().UnixNano(), Body: body}
	data, err := json.Marshal(msg)
	if err != nil {
		return err
	}
	if err := s.topic.Publish(ctx, data); err != nil {
		return err
	}
	s.writer.Emit(EventMessagePublish, map[string]any{
		"sender_id": msg.SenderID, "seq": msg.Seq, "sent_unix_nano": msg.SentUnixNs,
	})
	return nil
}

func (s *gossipService) Close() error {
	if s.sub != nil {
		s.sub.Cancel()
	}
	if s.topic != nil {
		return s.topic.Close()
	}
	return nil
}
