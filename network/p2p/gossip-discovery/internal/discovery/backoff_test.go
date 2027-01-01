package discovery

import (
	"testing"
	"time"
)

func TestBackoffGrowsAndCaps(t *testing.T) {
	b := NewBackoff(100*time.Millisecond, 400*time.Millisecond, 2)
	if got := b.Next(); got != 100*time.Millisecond {
		t.Fatalf("first=%s", got)
	}
	if got := b.Next(); got != 200*time.Millisecond {
		t.Fatalf("second=%s", got)
	}
	if got := b.Next(); got != 400*time.Millisecond {
		t.Fatalf("third=%s", got)
	}
	if got := b.Next(); got != 400*time.Millisecond {
		t.Fatalf("capped=%s", got)
	}
	b.Reset()
	if got := b.Next(); got != 100*time.Millisecond {
		t.Fatalf("reset=%s", got)
	}
}

func TestParseMode(t *testing.T) {
	if _, err := ParseMode("server"); err != nil {
		t.Fatal(err)
	}
	if _, err := ParseMode("nope"); err == nil {
		t.Fatal("expected error")
	}
}
