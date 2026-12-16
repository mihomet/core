package provider

import (
 "sync"
 "testing"
 "time"
 C "github.com/metacubex/mihomo/constant"
 P "github.com/metacubex/mihomo/constant/provider"
)

// Exercises real provider publication while new observers subscribe. No scheduler
// is activated and no network I/O occurs; construction/retirement must be safe.
func TestCoordinatorXrayConstructorDuringRefresh(t *testing.T) {
 p := &observerTestProxy{name:"arbitrary/東京"}
 source, err := NewCompatibleProvider("owned-source", []C.Proxy{p}, NewHealthCheck(nil,"",5000,0,false,nil))
 if err != nil { t.Fatal(err) }
 defer source.Close()
 stop := make(chan struct{})
 started := make(chan struct{})
 var wg sync.WaitGroup
 wg.Add(1)
 go func() {
  defer wg.Done()
  close(started)
  for {
   select { case <-stop:return; default: }
   source.setProxies([]C.Proxy{p})
  }
 }()
 <-started
 policy:=XrayObserverPolicy{Measurement:XrayMeasurement{Mode:XrayBasic},SubjectSelector:[]string{"arbitrary/"},Interval:10*time.Second,MaxNodes:4}
 for range 200 {
  observer, err := NewXrayObservatory(policy,nil,[]P.ProxyProvider{source},nil)
  if err != nil { close(stop);wg.Wait();t.Fatal(err) }
  // Keep the successfully constructed observer alive while its real source publishes.
  // Sleep does not synchronize field reads with the publisher goroutine.
  time.Sleep(time.Millisecond)
  if err := observer.Close();err!=nil { close(stop);wg.Wait();t.Fatal(err) }
 }
 close(stop)
 wg.Wait()
 source.updateMutex.Lock()
 retained:=len(source.xraySubscribers)
 source.updateMutex.Unlock()
 if retained!=0 { t.Fatalf("retained subscriptions: %d",retained) }
}
