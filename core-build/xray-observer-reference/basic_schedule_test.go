package observatory

import (
 "context"
 "sync"
 "testing"
 "time"

 "github.com/xtls/xray-core/common/signal/done"
 "github.com/xtls/xray-core/features/outbound"
)
type mihometReferenceManager struct{outbound.Manager;tags []string}
func(m mihometReferenceManager)Select([]string)[]string{return append([]string(nil),m.tags...)}
type mihometBasicCall struct{tag string;finish chan bool}
func TestMihometBasicSerialAndLatestReference(t *testing.T){
 oldSleep,oldProbe:=mihometReferenceBasicSleep,mihometReferenceBasicProbe
 defer func(){mihometReferenceBasicSleep,mihometReferenceBasicProbe=oldSleep,oldProbe}()
 calls:=make(chan mihometBasicCall,8);sleeps:=make(chan time.Duration,8);wake:=make(chan struct{})
 mihometReferenceBasicSleep=func(d time.Duration){sleeps<-d;<-wake}
 mihometReferenceBasicProbe=func(_ *Observer,tag string)ProbeResult{
  call:=mihometBasicCall{tag:tag,finish:make(chan bool,1)};calls<-call
  alive:=<-call.finish;return ProbeResult{Alive:alive,Delay:1}
 }
 observer:=&Observer{ctx:context.Background(),config:&Config{ProbeInterval:int64(10*time.Second)},ohm:mihometReferenceManager{tags:[]string{"ζ/arbitrary","A/東京"}},finished:done.New()}
 finished:=make(chan struct{});go func(){defer close(finished);observer.background()}()
 first:=<-calls;if first.tag!="A/東京"{t.Fatal(first.tag)};first.finish<-true
 if d:=<-sleeps;d!=10*time.Second{t.Fatal(d)}
 observer.statusLock.Lock();alive:=observer.status[0].Alive;delay:=observer.status[0].Delay;observer.statusLock.Unlock()
 if !alive || delay!=1{t.Fatal("pinned basic does not retain latest successful integer delay")}
 wake<-struct{}{}
 second:=<-calls;if second.tag!="ζ/arbitrary"{t.Fatal(second.tag)};second.finish<-false
 if d:=<-sleeps;d!=10*time.Second{t.Fatal(d)}
 observer.statusLock.Lock();alive=observer.status[1].Alive;delay=observer.status[1].Delay;observer.statusLock.Unlock()
 if alive || delay!=99999999{t.Fatal("pinned failure latest status differs")}
 wake<-struct{}{}
 again:=<-calls;if again.tag!="A/東京"{t.Fatal(again.tag)}
 _ = observer.Close();again.finish<-false
 select{case <-finished:case <-time.After(time.Second):t.Fatal("basic reference did not exit")}
 observer.statusLock.Lock();alive=observer.status[0].Alive;observer.statusLock.Unlock();if alive{t.Fatal("old success still alive")}
}
func TestMihometBasicConcurrencyReference(t *testing.T){
 oldSleep,oldProbe:=mihometReferenceBasicSleep,mihometReferenceBasicProbe
 defer func(){mihometReferenceBasicSleep,mihometReferenceBasicProbe=oldSleep,oldProbe}()
 calls:=make(chan mihometBasicCall,8);sleeps:=make(chan time.Duration,8);wake:=make(chan struct{})
 mihometReferenceBasicSleep=func(d time.Duration){sleeps<-d;<-wake}
 var probes sync.WaitGroup
 mihometReferenceBasicProbe=func(_ *Observer,tag string)ProbeResult{
  probes.Add(1);defer probes.Done()
  call:=mihometBasicCall{tag:tag,finish:make(chan bool,1)};calls<-call
  alive:=<-call.finish;return ProbeResult{Alive:alive,Delay:1}
 }
 observer:=&Observer{ctx:context.Background(),config:&Config{EnableConcurrency:true},ohm:mihometReferenceManager{tags:[]string{"one","two"}},finished:done.New()}
 finished:=make(chan struct{});go func(){defer close(finished);observer.background()}()
 first,second:=<-calls,<-calls
 first.finish<-true
 select{case <-sleeps:t.Fatal("batch slept before all probes");case <-time.After(10*time.Millisecond):}
 second.finish<-true
 if d:=<-sleeps;d!=10*time.Second{t.Fatal("basic default interval",d)}
 _=observer.Close();close(wake);<-finished;probes.Wait()
}
