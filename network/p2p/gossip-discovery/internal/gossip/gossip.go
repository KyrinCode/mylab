package gossip

import (
	"context"
	"fmt"
	"log/slog"
	"sync"
	"time"

	pubsub "github.com/libp2p/go-libp2p-pubsub"
	pb "github.com/libp2p/go-libp2p-pubsub/pb"
	"github.com/libp2p/go-libp2p/core/host"
	"github.com/libp2p/go-libp2p/core/peer"
)

const DefaultTopic = "gossip-discovery/messages/v1"

// Callbacks reports gossip lifecycle events to the metrics layer.
type Callbacks struct {
	OnMeshPeer func(peerID string)
	OnPublish  func(msg Message)
	OnReceive  func(msg Message, from string, latency time.Duration)
}

// Service joins a single GossipSub topic and publishes sequenced messages.
type Service struct {
	host      host.Host
	pubsub    *pubsub.PubSub
	topic     *pubsub.Topic
	sub       *pubsub.Subscription
	topicName string
	log       *slog.Logger
	cb        Callbacks

	mu            sync.Mutex
	firstMeshPeer bool
}

type tracer struct {
	svc *Service
}

func (t *tracer) Trace(evt *pb.TraceEvent) {
	if evt == nil || evt.GetType() != pb.TraceEvent_GRAFT {
		return
	}
	graft := evt.GetGraft()
	if graft == nil {
		return
	}
	if topic := graft.GetTopic(); topic != "" && topic != t.svc.topicName {
		return
	}
	pid, err := peer.IDFromBytes(graft.GetPeerID())
	if err != nil {
		return
	}
	t.svc.noteMeshPeer(pid.String())
}

// New creates GossipSub, joins topic, and starts the subscriber loop.
func New(ctx context.Context, h host.Host, topicName string, log *slog.Logger, cb Callbacks) (*Service, error) {
	if topicName == "" {
		topicName = DefaultTopic
	}
	if log == nil {
		log = slog.Default()
	}
	svc := &Service{
		host:      h,
		topicName: topicName,
		log:       log,
		cb:        cb,
	}
	ps, err := pubsub.NewGossipSub(ctx, h, pubsub.WithEventTracer(&tracer{svc: svc}))
	if err != nil {
		return nil, fmt.Errorf("gossipsub: %w", err)
	}
	topic, err := ps.Join(topicName)
	if err != nil {
		return nil, fmt.Errorf("join topic: %w", err)
	}
	sub, err := topic.Subscribe()
	if err != nil {
		return nil, fmt.Errorf("subscribe: %w", err)
	}
	svc.pubsub = ps
	svc.topic = topic
	svc.sub = sub
	go svc.readLoop(ctx)
	return svc, nil
}

func (s *Service) noteMeshPeer(peerID string) {
	s.mu.Lock()
	first := !s.firstMeshPeer
	s.firstMeshPeer = true
	s.mu.Unlock()
	if first && s.cb.OnMeshPeer != nil {
		s.cb.OnMeshPeer(peerID)
	}
}

func (s *Service) readLoop(ctx context.Context) {
	for {
		msg, err := s.sub.Next(ctx)
		if err != nil {
			return
		}
		if msg.ReceivedFrom == s.host.ID() {
			continue
		}
		decoded, err := DecodeMessage(msg.Data)
		if err != nil {
			s.log.Warn("drop malformed gossip message", "err", err)
			continue
		}
		latency := time.Duration(0)
		if decoded.SentUnixNs > 0 {
			latency = time.Since(time.Unix(0, decoded.SentUnixNs))
		}
		if s.cb.OnReceive != nil {
			s.cb.OnReceive(decoded, msg.ReceivedFrom.String(), latency)
		}
	}
}

// Publish sends one sequenced message.
func (s *Service) Publish(ctx context.Context, seq uint64, body string) error {
	msg := Message{
		SenderID:   s.host.ID().String(),
		Seq:        seq,
		SentUnixNs: time.Now().UnixNano(),
		Body:       body,
	}
	data, err := EncodeMessage(msg)
	if err != nil {
		return err
	}
	if err := s.topic.Publish(ctx, data); err != nil {
		return err
	}
	if s.cb.OnPublish != nil {
		s.cb.OnPublish(msg)
	}
	return nil
}

// MeshPeers returns the current GossipSub mesh for the topic.
func (s *Service) MeshPeers() []peer.ID {
	return s.topic.ListPeers()
}

func (s *Service) Close() error {
	if s.sub != nil {
		s.sub.Cancel()
	}
	if s.topic != nil {
		return s.topic.Close()
	}
	return nil
}
