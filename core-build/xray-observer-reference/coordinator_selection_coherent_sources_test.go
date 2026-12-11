package provider

import (
    "sync"
    "sync/atomic"
    "testing"
    "time"

    C "github.com/metacubex/mihomo/constant"
    P "github.com/metacubex/mihomo/constant/provider"
)

// All storage/publication/subscription work is the actual provider. Only pause
// the returned immutable A snapshot so two real provider publishers can run.
type coordinatorPausedSource struct {
    *CompatibleProvider
    armed atomic.Bool
    paused atomic.Bool
    read chan struct{}
    release chan struct{}
}

func (p *coordinatorPausedSource) xrayGraphSnapshot() ([]C.Proxy, uint64, bool) {
    proxies, revision, closed := p.CompatibleProvider.xrayGraphSnapshot()
    if p.armed.Load() && p.paused.CompareAndSwap(false, true) {
        close(p.read)
        <-p.release
    }
    return proxies, revision, closed
}

func TestCoordinatorXraySelectionCannotAdmitMixedSourcePublication(t *testing.T) {
    for _, mode := range []string{XrayBasic, XrayBurst} {
        t.Run(mode, func(t *testing.T) {
            excluded := &observerTestProxy{name: "excluded/static"}
            fallback := &observerTestProxy{name: "arbitrary/fallback"}
            actualA, err := NewCompatibleProvider("A", []C.Proxy{excluded}, NewHealthCheck(nil, "", 5000, 0, false, nil))
            if err != nil { t.Fatal(err) }
            defer actualA.Close()
            actualB, err := NewCompatibleProvider("B", []C.Proxy{fallback}, NewHealthCheck(nil, "", 5000, 0, false, nil))
            if err != nil { t.Fatal(err) }
            defer actualB.Close()
            sourceA := &coordinatorPausedSource{CompatibleProvider: actualA, read: make(chan struct{}), release: make(chan struct{})}
            owner, err := NewXrayObservatory(XrayObserverPolicy{
                Measurement: XrayMeasurement{Mode: mode, URL: "http://127.0.0.1:1"},
                SubjectSelector: []string{"arbitrary/"}, MaxNodes: 2,
            }, nil, []P.ProxyProvider{sourceA, actualB}, nil)
            if err != nil { t.Fatal(err) }
            defer owner.Close()
            lease, err := owner.Acquire()
            if err != nil { t.Fatal(err) }
            defer lease.Close()
            var releaseOnce sync.Once
            release := func() { releaseOnce.Do(func() { close(sourceA.release) }) }
            defer release()
            sourceA.armed.Store(true)
            result := make(chan error, 1)
            go func() { result <- lease.ValidateSelection([]string{"arbitrary/"}, fallback) }()
            select {
            case <-sourceA.read:
            case err := <-result:
                if err == nil { t.Fatal("selected fallback admitted without coherent source read") }
                return // Refusing the already-selected initial fallback is safe.
            case <-time.After(5*time.Second):
                t.Fatal("validator neither read the source nor refused")
            }
            doneA, doneB := make(chan struct{}), make(chan struct{})
            defer func() {
                release()
                for _, done := range []chan struct{}{doneA, doneB} {
                    select { case <-done: case <-time.After(5*time.Second): t.Error("actual provider publication did not retire") }
                }
            }()
            go func() { defer close(doneA); actualA.setProxies([]C.Proxy{fallback}) }()
            deadline := time.Now().Add(5*time.Second)
            for {
                current, _, _ := actualA.xrayGraphSnapshot()
                if len(current)==1 && current[0]==fallback { break }
                if time.Now().After(deadline) { t.Fatal("A did not actually publish fallback") }
                time.Sleep(time.Millisecond)
            }
            // Move F only after A published it: F is selected throughout this
            // validation, first in B, then in both, finally in A alone.
            go func() { defer close(doneB); actualB.setProxies(nil) }()
            deadline = time.Now().Add(5*time.Second)
            for {
                current, _, _ := actualB.xrayGraphSnapshot()
                if len(current)==0 { break }
                if time.Now().After(deadline) { t.Fatal("B did not actually remove fallback") }
                time.Sleep(time.Millisecond)
            }
            release()
            select {
            case err := <-result:
                if err == nil { t.Fatal("mixed A-old/B-new snapshots admitted fallback selected throughout validation") }
            case <-time.After(5*time.Second):
                t.Fatal("validator did not finish or explicitly refuse changing publication")
            }
            for _, done := range []chan struct{}{doneA, doneB} {
                select { case <-done: case <-time.After(5*time.Second): t.Fatal("actual publication callback did not finish") }
            }
            if err = lease.ValidateSelection([]string{"arbitrary/"}, fallback); err == nil { t.Fatal("stable selected fallback accepted") }
            if err = lease.ValidateSelection([]string{"unselected/"}, fallback); err != nil { t.Fatal("stable nonselected fallback rejected", err) }
        })
    }
}
