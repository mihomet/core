package burst

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/xtls/xray-core/features/routing"
)

type referenceStats struct {
	All, Fail                    int
	Average, Deviation, Min, Max time.Duration
}
type referenceSample struct {
	AtNS   time.Duration `json:"atNs"`
	RTTNS  time.Duration `json:"rttNs"`
	Failed bool          `json:"failed"`
}
type referenceVectors struct {
	XrayCommit   string `json:"xrayCommit"`
	MihomoCommit string `json:"mihomoCommit"`
	Source       string `json:"source"`
	Statistics   []struct {
		Name       string            `json:"name"`
		IntervalNS time.Duration     `json:"intervalNs"`
		Sampling   int               `json:"sampling"`
		Samples    []referenceSample `json:"samples"`
		NowNS      time.Duration     `json:"nowNs"`
		Want       referenceStats    `json:"want"`
	} `json:"statistics"`
	Round struct {
		IntervalNS time.Duration     `json:"intervalNs"`
		Sampling   int               `json:"sampling"`
		JitterNS   []time.Duration   `json:"jitterNs"`
		Results    []referenceSample `json:"results"`
		Steps      []struct {
			AtNS     time.Duration  `json:"atNs"`
			Requests int            `json:"requests"`
			Pending  int            `json:"pending"`
			Want     referenceStats `json:"want"`
		} `json:"steps"`
	} `json:"round"`
}

func loadReferenceVectors(t *testing.T) referenceVectors {
	t.Helper()
	file, err := os.Open(os.Getenv("MIHOMET_OBSERVER_VECTORS"))
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	var vectors referenceVectors
	decoder := json.NewDecoder(file)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&vectors); err != nil {
		t.Fatal(err)
	}
	if vectors.XrayCommit != "a4a3dff5b20c2faae567b742c172c7b95e75c083" || vectors.MihomoCommit != "0455d0d28c4526937380505153e65a843d8612e8" {
		t.Fatal("unexpected reference provenance")
	}
	return vectors
}
func referenceStatsOf(stats *HealthPingStats) referenceStats {
	return referenceStats{stats.All, stats.Fail, stats.Average, stats.Deviation, stats.Min, stats.Max}
}

func assertReferenceObservation(t *testing.T, ping *HealthPing, want referenceStats) {
	t.Helper()
	statuses := (&Observer{hp: ping}).createResult()
	if len(statuses) != 1 {
		t.Fatalf("pinned observer snapshot count=%d", len(statuses))
	}
	status := statuses[0]
	stats := status.HealthPing
	if status.OutboundTag != "node" || status.Alive != (want.All > want.Fail) || status.Delay != want.Average.Milliseconds() ||
		stats.All != int64(want.All) || stats.Fail != int64(want.Fail) || stats.Average != int64(want.Average) ||
		stats.Deviation != int64(want.Deviation) || stats.Min != int64(want.Min) || stats.Max != int64(want.Max) {
		t.Fatalf("pinned Observer.createResult=%+v statistics=%+v want=%+v", status, stats, want)
	}
}

func TestMihometObserverStatisticsReference(t *testing.T) {
	clock := newReferenceClock()
	oldNow := mihometReferenceNow
	mihometReferenceNow = clock.Now
	defer func() { mihometReferenceNow = oldNow }()
	for _, vector := range loadReferenceVectors(t).Statistics {
		t.Run(vector.Name, func(t *testing.T) {
			result := NewHealthPingResult(vector.Sampling, vector.IntervalNS*time.Duration(vector.Sampling)*2)
			for _, sample := range vector.Samples {
				clock.Set(sample.AtNS)
				if sample.Failed {
					result.Put(rttFailed)
				} else if sample.RTTNS > 0 {
					result.Put(sample.RTTNS)
				}
			}
			clock.Set(vector.NowNS)
			if got := referenceStatsOf(result.Get()); got != vector.Want {
				t.Fatalf("actual pinned statistics=%+v want=%+v", got, vector.Want)
			}
			assertReferenceObservation(t, &HealthPing{Results: map[string]*HealthPingRTTS{"node": result}}, vector.Want)
		})
	}
}

type referenceClock struct {
	mu      sync.Mutex
	now     time.Time
	timers  map[*referenceTimer]struct{}
	tickers map[*referenceTicker]struct{}
}
type referenceTimer struct {
	clock *referenceClock
	due   time.Time
	fn    func()
}
type referenceTicker struct {
	clock  *referenceClock
	due    time.Time
	period time.Duration
	ch     chan time.Time
}

func newReferenceClock() *referenceClock {
	return &referenceClock{now: time.Unix(100, 0), timers: map[*referenceTimer]struct{}{}, tickers: map[*referenceTicker]struct{}{}}
}
func (c *referenceClock) Now() time.Time { c.mu.Lock(); defer c.mu.Unlock(); return c.now }
func (c *referenceClock) Set(at time.Duration) {
	c.mu.Lock()
	c.now = time.Unix(100, 0).Add(at)
	c.mu.Unlock()
}
func (c *referenceClock) AfterFunc(d time.Duration, fn func()) mihometReferenceTimer {
	c.mu.Lock()
	timer := &referenceTimer{c, c.now.Add(d), fn}
	if d > 0 {
		c.timers[timer] = struct{}{}
	}
	c.mu.Unlock()
	if d <= 0 {
		go fn()
	}
	return timer
}
func (t *referenceTimer) Stop() bool {
	t.clock.mu.Lock()
	defer t.clock.mu.Unlock()
	_, ok := t.clock.timers[t]
	delete(t.clock.timers, t)
	return ok
}
func (c *referenceClock) NewTicker(d time.Duration) mihometReferenceTicker {
	c.mu.Lock()
	defer c.mu.Unlock()
	ticker := &referenceTicker{c, c.now.Add(d), d, make(chan time.Time, 1)}
	c.tickers[ticker] = struct{}{}
	return ticker
}
func (t *referenceTicker) C() <-chan time.Time { return t.ch }
func (t *referenceTicker) Stop() {
	t.clock.mu.Lock()
	defer t.clock.mu.Unlock()
	delete(t.clock.tickers, t)
}
func (c *referenceClock) Advance(d time.Duration) {
	c.mu.Lock()
	c.now = c.now.Add(d)
	var callbacks []func()
	for timer := range c.timers {
		if !timer.due.After(c.now) {
			callbacks = append(callbacks, timer.fn)
			delete(c.timers, timer)
		}
	}
	for ticker := range c.tickers {
		if !ticker.due.After(c.now) {
			select {
			case ticker.ch <- c.now:
			default:
			}
			ticker.due = c.now.Add(ticker.period - c.now.Sub(ticker.due)%ticker.period)
		}
	}
	c.mu.Unlock()
	for _, fn := range callbacks {
		go fn()
	}
}
func (c *referenceClock) Pending() int { c.mu.Lock(); defer c.mu.Unlock(); return len(c.timers) }

type referencePing struct {
	measure func(string) (time.Duration, error)
}

func (p referencePing) MeasureDelay(method string) (time.Duration, error) { return p.measure(method) }
func waitReference(t *testing.T, condition func() bool) {
	t.Helper()
	deadline := time.NewTimer(5 * time.Second)
	defer deadline.Stop()
	poll := time.NewTicker(time.Millisecond)
	defer poll.Stop()
	for !condition() {
		select {
		case <-poll.C:
		case <-deadline.C:
			t.Fatal("pinned Xray round did not settle")
		}
	}
}
func TestMihometObserverInitialAndTwoRoundsReference(t *testing.T) {
	vector := loadReferenceVectors(t).Round
	clock := newReferenceClock()
	oldNow, oldAfter, oldTicker, oldRoll, oldPing := mihometReferenceNow, mihometReferenceAfterFunc, mihometReferenceNewTicker, mihometReferenceRoll, mihometReferencePing
	defer func() {
		mihometReferenceNow, mihometReferenceAfterFunc, mihometReferenceNewTicker, mihometReferenceRoll, mihometReferencePing = oldNow, oldAfter, oldTicker, oldRoll, oldPing
	}()
	mihometReferenceNow, mihometReferenceAfterFunc, mihometReferenceNewTicker = clock.Now, clock.AfterFunc, clock.NewTicker
	var resultMu sync.Mutex
	nextResult, nextJitter := 0, 0
	mihometReferenceRoll = func(n int64) int64 {
		resultMu.Lock()
		defer resultMu.Unlock()
		if n != int64(vector.IntervalNS)*int64(vector.Sampling) || nextJitter >= len(vector.JitterNS) {
			t.Error("pinned period or jitter count differs")
			return n - 1
		}
		value := vector.JitterNS[nextJitter]
		nextJitter++
		return int64(value)
	}
	mihometReferencePing = func(context.Context, routing.Dispatcher, string, time.Duration, string) mihometReferenceClient {
		return referencePing{func(method string) (time.Duration, error) {
			resultMu.Lock()
			defer resultMu.Unlock()
			if method != "HEAD" || nextResult >= len(vector.Results) {
				t.Error("unexpected pinned probe")
				return 0, fmt.Errorf("unexpected probe")
			}
			result := vector.Results[nextResult]
			nextResult++
			if result.Failed {
				return 0, fmt.Errorf("vector failure")
			}
			return result.RTTNS, nil
		}}
	}
	ping := NewHealthPing(context.Background(), nil, &HealthPingConfig{Interval: int64(vector.IntervalNS), SamplingCount: int32(vector.Sampling), HttpMethod: "HEAD", Timeout: int64(5 * time.Second)})
	ping.StartScheduler(func() ([]string, error) { return []string{"node"}, nil })
	defer ping.StopScheduler()
	var previous time.Duration
	for _, step := range vector.Steps {
		clock.Advance(step.AtNS - previous)
		previous = step.AtNS
		waitReference(t, func() bool {
			resultMu.Lock()
			count := nextResult
			resultMu.Unlock()
			ping.access.Lock()
			defer ping.access.Unlock()
			result := ping.Results["node"]
			return result != nil && count == step.Requests && clock.Pending() == step.Pending && referenceStatsOf(result.Get()) == step.Want
		})
		assertReferenceObservation(t, ping, step.Want)
	}
	ping.StopScheduler()
	waitReference(t, func() bool { ping.access.Lock(); defer ping.access.Unlock(); return clock.Pending() == 0 })
}

func TestMihometObserverPinnedHEADStatusSemantics(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "HEAD" {
			t.Error("unexpected method")
		}
		w.WriteHeader(503)
	}))
	defer server.Close()
	client := newDirectPingClient(server.URL, time.Second)
	if rtt, err := client.MeasureDelay("HEAD"); err != nil || rtt <= 0 {
		t.Fatalf("pinned Xray accepts HTTP 503: duration=%v error=%v", rtt, err)
	}
}
