package discovery

import "time"

// Backoff is an exponential delay used between FindPeers attempts.
type Backoff struct {
	Min    time.Duration
	Max    time.Duration
	Factor float64
	cur    time.Duration
}

func NewBackoff(min, max time.Duration, factor float64) *Backoff {
	if min <= 0 {
		min = 300 * time.Millisecond
	}
	if max < min {
		max = min
	}
	if factor < 1 {
		factor = 2
	}
	return &Backoff{Min: min, Max: max, Factor: factor, cur: min}
}

func (b *Backoff) Reset() {
	b.cur = b.Min
}

func (b *Backoff) Next() time.Duration {
	d := b.cur
	next := time.Duration(float64(b.cur) * b.Factor)
	if next > b.Max {
		next = b.Max
	}
	if next < b.Min {
		next = b.Min
	}
	b.cur = next
	return d
}

func (b *Backoff) Current() time.Duration {
	return b.cur
}
