package provider

import (
	"sync"
	"testing"
	"time"

	C "github.com/metacubex/mihomo/constant"
	P "github.com/metacubex/mihomo/constant/provider"
)

// Pause the actual subscription callback AFTER the actual provider has published.
// This is a valid scheduler interleaving, not a replacement membership algorithm.
func TestCoordinatorXraySelectionAdmissionCannotUseUnappliedPublication(t *testing.T) {
	for _, mode := range []string{XrayBasic, XrayBurst} {
		t.Run(mode, func(t *testing.T) {
			old := &observerTestProxy{name: "arbitrary/old"}
			next := &observerTestProxy{name: "arbitrary/new"}
			source, err := NewCompatibleProvider("actual-source", []C.Proxy{old}, NewHealthCheck(nil, "", 5000, 0, false, nil))
			if err != nil {
				t.Fatal(err)
			}
			defer source.Close()
			owner, err := NewXrayObservatory(XrayObserverPolicy{
				Measurement:     XrayMeasurement{Mode: mode, URL: "http://127.0.0.1:1"},
				SubjectSelector: []string{"arbitrary/"}, MaxNodes: 2,
			}, nil, []P.ProxyProvider{source}, nil)
			if err != nil {
				t.Fatal(err)
			}
			defer owner.Close()
			lease, err := owner.Acquire()
			if err != nil {
				t.Fatal(err)
			}
			defer lease.Close()
			published, release, updated := make(chan struct{}), make(chan struct{}), make(chan struct{})
			var releaseOnce sync.Once
			finish := func() { releaseOnce.Do(func() { close(release) }) }
			source.updateMutex.Lock()
			if len(source.xraySubscribers) != 1 {
				source.updateMutex.Unlock()
				t.Fatal("expected actual single subscriber")
			}
			for id, notify := range source.xraySubscribers {
				original := notify
				source.xraySubscribers[id] = func(proxies []C.Proxy, revision uint64) {
					close(published)
					<-release
					original(proxies, revision)
				}
			}
			source.updateMutex.Unlock()
			go func() { defer close(updated); source.setProxies([]C.Proxy{next}) }()
			defer func() {
				finish()
				select {
				case <-updated:
				case <-time.After(5 * time.Second):
					t.Error("actual publication did not finish")
				}
			}()
			select {
			case <-published:
			case <-time.After(5 * time.Second):
				t.Fatal("actual publication did not reach callback")
			}
			actual, _, closed := source.xrayGraphSnapshot()
			if closed || len(actual) != 1 || actual[0] != next {
				t.Fatal("new actual publication was not visible")
			}
			result := make(chan error, 1)
			go func() { result <- lease.ValidateSelection([]string{"arbitrary/"}, next) }()
			// A structural collision in the already-published membership must not
			// be admitted from the older applied owner snapshot. Waiting or an
			// explicit refusal is safe; immediate nil is the original defect.
			select {
			case err = <-result:
				if err == nil {
					t.Fatal("parser admitted fallback selected by an unapplied actual publication")
				}
			case <-time.After(time.Second):
				// The validator may correctly join the pending publication.
			}
			finish()
			select {
			case <-updated:
			case <-time.After(5 * time.Second):
				t.Fatal("callback did not apply")
			}
			if err = lease.ValidateSelection([]string{"arbitrary/"}, next); err == nil {
				t.Fatal("current selected fallback collision accepted")
			}
			if err = lease.ValidateSelection([]string{"unselected/"}, next); err != nil {
				t.Fatal("valid nonselected fallback rejected", err)
			}
			if err = lease.ValidateSelection([]string{"arbitrary/"}, old); err != nil {
				t.Fatal("removed fallback remained incorrectly selected", err)
			}
		})
	}
}
