package burst

import (
 "context"
 "fmt"
 "sync"
 "testing"
 "time"

 "github.com/xtls/xray-core/features/routing"
)
type mihometBurstCall struct{ctx context.Context;tag string;finish chan bool;at time.Time}
func TestMihometXrayBurstDefaultsAndClampsReference(t *testing.T){
 for _,interval:=range []time.Duration{0,-1,1,9*time.Second}{
  ping:=NewHealthPing(context.Background(),nil,&HealthPingConfig{Interval:int64(interval),SamplingCount:-1,Timeout:-1})
  want:=10*time.Second;if interval==0{want=time.Minute}
  s:=ping.Settings
  if s.Interval!=want || s.SamplingCount!=10 || s.Timeout!=5*time.Second || s.HttpMethod!="HEAD" || s.Destination!="https://connectivitycheck.gstatic.com/generate_204"{t.Fatalf("pinned defaults/clamps %+v",s)}
  ping.cancelCtx()
 }
 ping:=NewHealthPing(context.Background(),nil,&HealthPingConfig{HttpMethod:" GET ",Destination:" http://127.0.0.1/ ",Interval:int64(15*time.Second),SamplingCount:2,Timeout:int64(time.Second)})
 defer ping.cancelCtx()
 if ping.Settings.HttpMethod!="GET" || ping.Settings.Destination!="http://127.0.0.1/" || ping.Settings.Timeout!=time.Second{t.Fatal(ping.Settings)}
}
func TestMihometXrayBurstSaturationWarmupReference(t *testing.T){
 clock:=newReferenceClock()
 roundDone:=make(chan struct{},16)
 oldRoundDone:=mihometReferenceRoundDone
 mihometReferenceRoundDone=func(_ context.Context,duration time.Duration){if duration>0{roundDone<-struct{}{}}}
 defer func(){mihometReferenceRoundDone=oldRoundDone}()
 oldNow,oldAfter,oldTicker,oldRoll,oldPing:=mihometReferenceNow,mihometReferenceAfterFunc,mihometReferenceNewTicker,mihometReferenceRoll,mihometReferencePing
 defer func(){mihometReferenceNow,mihometReferenceAfterFunc,mihometReferenceNewTicker,mihometReferenceRoll,mihometReferencePing=oldNow,oldAfter,oldTicker,oldRoll,oldPing}()
 mihometReferenceNow,mihometReferenceAfterFunc,mihometReferenceNewTicker=clock.Now,clock.AfterFunc,clock.NewTicker
 mihometReferenceRoll=func(limit int64)int64{return limit/2}
 calls:=make(chan mihometBurstCall,512)
 var workers sync.WaitGroup
 mihometReferencePing=func(ctx context.Context,_ routing.Dispatcher,_ string,_ time.Duration,tag string)mihometReferenceClient{
  return referencePing{func(method string)(time.Duration,error){
   workers.Add(1);defer workers.Done()
   call:=mihometBurstCall{ctx:ctx,tag:tag,finish:make(chan bool,1),at:clock.Now()};calls<-call
   select{case good:=<-call.finish:if good{elapsed:=clock.Now().Sub(call.at);if elapsed<=0{elapsed=1};return elapsed,nil};return 0,fmt.Errorf("proxy failed");case <-ctx.Done():return 0,ctx.Err()}
  }}
 }
 ping:=NewHealthPing(context.Background(),nil,&HealthPingConfig{Interval:int64(10*time.Second),SamplingCount:2,Timeout:int64(45*time.Second)})
 if ping.Settings.Timeout<=ping.Settings.Interval*time.Duration(ping.Settings.SamplingCount){t.Fatal("cross-round timeout is not reachable")}
 var tags []string;for i:=range 24{tags=append(tags,fmt.Sprintf("node/%02d",i))}
 ping.StartScheduler(func()([]string,error){return tags,nil})
 defer func(){ping.StopScheduler();workers.Wait()}()
 next:=func()mihometBurstCall{select{case call:=<-calls:return call;case <-time.After(time.Second):t.Fatal("pinned request queued at legacy ten");return mihometBurstCall{}}}
 initial:=make([]mihometBurstCall,24);for i:=range initial{initial[i]=next()}
 waitReference(t,func()bool{return clock.Pending()==48})
 clock.Advance(10*time.Second)
 scheduled:=make([]mihometBurstCall,48);for i:=range scheduled{scheduled[i]=next()}
 // All 72 requests have fired: Xray has no ten-worker queue/replacement.
 clock.Advance(10*time.Second)
 waitReference(t,func()bool{return clock.Pending()==48})
 select{case <-roundDone:case <-time.After(time.Second):t.Fatal("previous round collector did not cancel")}
 for _,call:=range initial{if call.ctx.Err()!=nil{t.Fatal("warmup canceled on round swap")};call.finish<-true}
 for _,call:=range scheduled{if call.ctx.Err()!=nil{t.Fatal("fired request canceled on round swap")};call.finish<-false}
 waitReference(t,func()bool{
  ping.access.Lock();defer ping.access.Unlock()
  if len(ping.Results)!=24{return false}
  for _,result:=range ping.Results{if stats:=result.Get();stats.All!=1 || stats.Fail!=0 || stats.Average!=20*time.Second || stats.Deviation!=10*time.Second{return false}}
  return true
 })
 ping.StopScheduler()
 waitReference(t,func()bool{return clock.Pending()==0})
}
