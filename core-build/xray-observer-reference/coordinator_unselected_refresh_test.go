package provider

import (
 "context"
 "sync/atomic"
 "testing"
 "time"
 C "github.com/metacubex/mihomo/constant"
 P "github.com/metacubex/mihomo/constant/provider"
)

// A completely excluded provider must not reset shared measurements of a stable
// selected provider. Measure uses the real scheduler; no network I/O occurs.
func TestCoordinatorXrayExcludedSourceRefreshKeepsSelectedObservation(t *testing.T) {
 selected:=&observerTestProxy{name:"chosen/東京"}
 source,err:=NewCompatibleProvider("selected-source",[]C.Proxy{selected},NewHealthCheck(nil,"",5000,0,false,nil))
 if err!=nil {t.Fatal(err)}
 defer source.Close()
 other,err:=NewCompatibleProvider("excluded-source",[]C.Proxy{&observerTestProxy{name:"unrelated/a"}},NewHealthCheck(nil,"",5000,0,false,nil))
 if err!=nil {t.Fatal(err)}
 defer other.Close()
 owner,err:=NewXrayObservatory(XrayObserverPolicy{Measurement:XrayMeasurement{Mode:XrayBasic,URL:"http://127.0.0.1:1"},SubjectSelector:[]string{"chosen/"},Interval:10*time.Second,MaxNodes:4},nil,[]P.ProxyProvider{source,other},nil)
 if err!=nil {t.Fatal(err)}
 defer owner.Close()
 clock:=newFakeHealthClock();owner.hc.clock=clock
 owner.hc.xray.stream.cancel();owner.hc.resetXrayStream(owner.hc.xray)
 var calls atomic.Int32
 owner.hc.xray.measure=func(ctx context.Context,_ XrayMeasurement,_ C.Proxy)(time.Duration,error){
  if calls.Add(1)==1{return 12*time.Millisecond,nil}
  <-ctx.Done();return 0,ctx.Err()
 }
 lease,err:=owner.Acquire();if err!=nil{t.Fatal(err)}
 defer lease.Close()
 if err=owner.Activate();err!=nil{t.Fatal(err)}
 waitHealth(t,clock,func()bool{
  s,e:=lease.Snapshot();return e==nil&&len(s)==1&&s[0].Alive&&clock.ActiveTimers()==1
 })
 before,err:=lease.Snapshot();if err!=nil{t.Fatal(err)}
 other.setProxies([]C.Proxy{&observerTestProxy{name:"unrelated/b"}})
 after,err:=lease.Snapshot();if err!=nil{t.Fatal(err)}
 if len(after)!=1 || after[0].Proxy!=selected || !after[0].Alive || after[0].DelayMillis!=before[0].DelayMillis || after[0].Generation!=before[0].Generation {
  t.Fatalf("excluded refresh destroyed selected observation: before=%+v after=%+v measurements=%d",before,after,calls.Load())
 }
 if calls.Load()!=1 {t.Fatalf("excluded refresh rescheduled selected node: calls=%d",calls.Load())}
}
