package gossip

import "testing"

func TestMessageRoundTrip(t *testing.T) {
	in := Message{SenderID: "peer-a", Seq: 7, SentUnixNs: 123, Body: "hello"}
	raw, err := EncodeMessage(in)
	if err != nil {
		t.Fatal(err)
	}
	out, err := DecodeMessage(raw)
	if err != nil {
		t.Fatal(err)
	}
	if out != in {
		t.Fatalf("got %+v", out)
	}
}

func TestDecodeMessageRejectsEmptySender(t *testing.T) {
	if _, err := DecodeMessage([]byte(`{"seq":1}`)); err == nil {
		t.Fatal("expected error")
	}
}
