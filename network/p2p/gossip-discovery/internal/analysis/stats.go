package analysis

import (
	"math"
	"sort"
)

// Summary is the distribution of one metric across repeated runs.
type Summary struct {
	Median float64 `json:"median"`
	P90    float64 `json:"p90"`
	Min    float64 `json:"min"`
	Max    float64 `json:"max"`
	N      int     `json:"n"`
}

func summarize(values []float64) *Summary {
	if len(values) == 0 {
		return nil
	}
	cp := append([]float64(nil), values...)
	sort.Float64s(cp)
	med, _ := percentile(cp, 50)
	p90, _ := percentile(cp, 90)
	return &Summary{
		Median: med,
		P90:    p90,
		Min:    cp[0],
		Max:    cp[len(cp)-1],
		N:      len(cp),
	}
}

// Percentile returns the nearest-rank percentile of values.
func Percentile(values []float64, p float64) (float64, bool) {
	return percentile(values, p)
}

func percentile(values []float64, p float64) (float64, bool) {
	if len(values) == 0 {
		return 0, false
	}
	cp := values
	if !sort.Float64sAreSorted(cp) {
		cp = append([]float64(nil), values...)
		sort.Float64s(cp)
	}
	if p <= 0 {
		return cp[0], true
	}
	if p >= 100 {
		return cp[len(cp)-1], true
	}
	rank := int(math.Ceil((p / 100) * float64(len(cp))))
	if rank < 1 {
		rank = 1
	}
	if rank > len(cp) {
		rank = len(cp)
	}
	return cp[rank-1], true
}

func nsToMs(ns int64) float64 {
	return float64(ns) / 1e6
}
