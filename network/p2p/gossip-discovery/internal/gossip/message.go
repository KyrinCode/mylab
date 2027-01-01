package gossip

import (
	"encoding/json"
	"fmt"
)

// Message is the payload published on the experiment topic.
type Message struct {
	SenderID   string `json:"sender_id"`
	Seq        uint64 `json:"seq"`
	SentUnixNs int64  `json:"sent_unix_nano"`
	Body       string `json:"body,omitempty"`
}

func EncodeMessage(msg Message) ([]byte, error) {
	return json.Marshal(msg)
}

func DecodeMessage(data []byte) (Message, error) {
	var msg Message
	if err := json.Unmarshal(data, &msg); err != nil {
		return Message{}, err
	}
	if msg.SenderID == "" {
		return Message{}, fmt.Errorf("message missing sender_id")
	}
	return msg, nil
}

// MessageKey uniquely identifies a published message.
func MessageKey(sender string, seq uint64) string {
	return fmt.Sprintf("%s/%d", sender, seq)
}
