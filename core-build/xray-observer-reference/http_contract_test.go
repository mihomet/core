// This same test is executed against downstream and pinned Xray's real methods.
// The relay and HTTP(S) endpoints only accept loopback traffic.
package provider

import (
 "bufio"
 "context"
 "encoding/pem"
 "fmt"
 "io"
 "log"
 "net"
 "net/http"
 "net/http/httptest"
 "os"
 "os/exec"
 "path/filepath"
 "strings"
 "sync"
 "sync/atomic"
 "testing"
 "time"
)

type contractDialer func(context.Context, string, string) (net.Conn, error)
var contractProbe func(context.Context, string, string, string, time.Duration, contractDialer) (time.Duration, error)

func contractRelay(t *testing.T) (contractDialer, *atomic.Int64) {
 t.Helper()
 listener, err := net.Listen("tcp", "127.0.0.1:0")
 if err != nil { t.Fatal(err) }
 var wg sync.WaitGroup
 var count atomic.Int64
 var mu sync.Mutex
 connections := map[net.Conn]bool{}
 track := func(c net.Conn) { mu.Lock(); connections[c] = true; mu.Unlock() }
 forget := func(c net.Conn) { _ = c.Close(); mu.Lock(); delete(connections,c); mu.Unlock() }
 wg.Add(1)
 go func() {
  defer wg.Done()
  for {
   c, err := listener.Accept(); if err != nil { return }; track(c); wg.Add(1)
   go func() {
    defer wg.Done(); defer forget(c)
    _ = c.SetDeadline(time.Now().Add(12*time.Second))
    reader := bufio.NewReader(c)
    addr, err := reader.ReadString('\n'); if err != nil { return }
    addr = strings.TrimSpace(addr)
    host, _, err := net.SplitHostPort(addr)
    if err != nil || net.ParseIP(host) == nil || !net.ParseIP(host).IsLoopback() { return }
    upstream, err := net.DialTimeout("tcp", addr, time.Second); if err != nil { return }
    track(upstream); defer forget(upstream); count.Add(1)
    _, _ = c.Write([]byte{1})
    finished := make(chan struct{})
    go func() { _, _ = io.Copy(upstream, reader); _ = upstream.Close(); close(finished) }()
    _, _ = io.Copy(c, upstream)
    _ = c.Close(); _ = upstream.Close(); <-finished
   }()
  }
 }()
 t.Cleanup(func() {
  _ = listener.Close()
  mu.Lock(); for c := range connections { _ = c.Close() }; mu.Unlock()
  wg.Wait()
 })
 return func(ctx context.Context, network, addr string) (net.Conn, error) {
  if network != "tcp" { return nil, fmt.Errorf("non-TCP measurement: %s", network) }
  c, err := (&net.Dialer{}).DialContext(ctx,"tcp",listener.Addr().String()); if err != nil { return nil, err }
  _, err = fmt.Fprintf(c,"%s\n",addr)
  if err == nil { var ack [1]byte; _, err = io.ReadFull(c,ack[:]); if err == nil && ack[0] != 1 { err = fmt.Errorf("relay refused") } }
  if err != nil { _ = c.Close(); return nil,err }; return c,nil
 }, &count
}

func TestXrayHTTPContract(t *testing.T) {
 dial, count := contractRelay(t)
 var redirected atomic.Int64
 requests := make(chan *http.Request,32)
 server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request) {
  requests <- r.Clone(context.Background())
  switch r.URL.Path {
  case "/redirect": w.Header().Set("Location","/followed"); w.WriteHeader(302)
  case "/followed": redirected.Add(1)
  case "/status": w.WriteHeader(503)
  default: w.WriteHeader(204)
  }
 }))
 defer server.Close()
 for _, mode := range []string{"xray-basic","xray-burst"} {
  methods := []string{"GET"}; if mode == "xray-burst" { methods = []string{"HEAD","GET"} }
  for _,method := range methods {
   for _,path := range []string{"/status","/redirect","/empty"} {
    t.Run(mode+"/"+method+path,func(t *testing.T) {
     ctx,cancel := context.WithTimeout(context.Background(),7*time.Second); defer cancel()
     rtt,err := contractProbe(ctx,mode,method,server.URL+path,150*time.Millisecond,dial)
     if err != nil || rtt < 0 { t.Fatalf("RTT=%s error=%v",rtt,err) }
     r := <-requests
     if r.Method != method { t.Fatalf("method=%s",r.Method) }
     for name,want := range map[string]string{"Accept-Language":"en-US,en;q=0.9","Sec-Fetch-Dest":"document","Sec-Fetch-Mode":"navigate","Sec-Fetch-Site":"none","Sec-Fetch-User":"?1","Upgrade-Insecure-Requests":"1"} {
      if got:=r.Header.Get(name); got != want { t.Errorf("%s=%q want %q",name,got,want) }
     }
     if !strings.Contains(r.Header.Get("User-Agent"),"Chrome/") || !strings.Contains(r.Header.Get("Accept"),"text/html") || r.Header.Get("Sec-Ch-Ua") == "" { t.Fatalf("missing navigation headers: %v",r.Header) }
     if mode == "xray-burst" && !r.Close { t.Fatal("burst reused keepalive") }
    })
   }
  }
 }
 if redirected.Load()!=0 || count.Load()!=9 { t.Fatalf("followed=%d relay dials=%d",redirected.Load(),count.Load()) }
}

func TestXrayHTTPBodyBoundary(t *testing.T) {
 dial,_:=contractRelay(t)
 for _,mode:=range []string{"xray-basic","xray-burst"} {
  for _,method:=range []string{"GET","HEAD"} {
   if mode=="xray-basic" && method=="HEAD" { continue }
   t.Run(mode+"/"+method,func(t *testing.T) {
    flushed:=make(chan struct{}); release:=make(chan struct{}); var once sync.Once
    server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request) {
     w.Header().Set("Content-Length","8"); w.WriteHeader(200); w.(http.Flusher).Flush(); close(flushed)
     select { case <-release: case <-r.Context().Done(): }
     _,_=io.WriteString(w,"complete")
    }))
    defer server.Close(); defer once.Do(func(){close(release)})
    result:=make(chan error,1)
    go func(){ _,err:=contractProbe(context.Background(),mode,method,server.URL,2*time.Second,dial); result<-err }()
    <-flushed
    if mode=="xray-burst" && method=="GET" {
     select { case err:=<-result: t.Fatalf("GET ended before body: %v",err); case <-time.After(50*time.Millisecond): }
     once.Do(func(){close(release)})
     if err:=<-result; err!=nil { t.Fatal(err) }
    } else {
     select { case err:=<-result: if err!=nil {t.Fatal(err)}; case <-time.After(time.Second): t.Fatal("measurement waited for body") }
    }
   })
  }
 }
}

func TestXrayHTTPBodyFailureAndTimeout(t *testing.T) {
 dial,_:=contractRelay(t)
 for _,path:=range []string{"/short","/slow-header","/slow-body"} {
  t.Run(path,func(t *testing.T) {
   server:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request) {
    if path=="/slow-header" { <-r.Context().Done(); return }
    w.Header().Set("Content-Length","100"); _,_=io.WriteString(w,"short"); w.(http.Flusher).Flush()
    if path=="/slow-body" { <-r.Context().Done() }
   }))
   defer server.Close()
   start:=time.Now()
   _,err:=contractProbe(context.Background(),"xray-burst","GET",server.URL+path,80*time.Millisecond,dial)
   if err==nil { t.Fatal("accepted incomplete/timeout response") }
   if time.Since(start)>2*time.Second { t.Fatal("request timeout was not enforced") }
  })
 }
}

func TestXrayHTTPTLSAndDefaultTrust(t *testing.T) {
 if os.Getenv("MIHOMET_CONTRACT_TRUSTED_CHILD")=="1" {
  dial,_:=contractRelay(t)
  for _,mode:=range []string{"xray-basic","xray-burst"} {
   if _,err:=contractProbe(context.Background(),mode,"GET",os.Getenv("MIHOMET_CONTRACT_TLS_URL"),time.Second,dial); err!=nil { t.Fatal(err) }
  }
  return
 }
 dial,_:=contractRelay(t)
 server:=httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request) { w.WriteHeader(204) }))
 server.Config.ErrorLog=log.New(io.Discard,"",0)
 server.StartTLS(); defer server.Close()
 for _,mode:=range []string{"xray-basic","xray-burst"} {
  if _,err:=contractProbe(context.Background(),mode,"GET",server.URL,time.Second,dial); err==nil { t.Fatal("trusted an untrusted localhost certificate") }
 }
 certPath:=filepath.Join(t.TempDir(),"root.pem")
 if err:=os.WriteFile(certPath,pem.EncodeToMemory(&pem.Block{Type:"CERTIFICATE",Bytes:server.Certificate().Raw}),0600); err!=nil { t.Fatal(err) }
 // A separate process initializes Go's default root pool from the controlled CA.
 command:=exec.Command(os.Args[0],"-test.run=^TestXrayHTTPTLSAndDefaultTrust$","-test.v")
 command.Env=append(os.Environ(),"MIHOMET_CONTRACT_TRUSTED_CHILD=1","MIHOMET_CONTRACT_TLS_URL="+server.URL,"SSL_CERT_FILE="+certPath,"SSL_CERT_DIR="+t.TempDir())
 if output,err:=command.CombinedOutput(); err!=nil { t.Fatalf("system-root child: %v\n%s",err,output) } else { t.Log(strings.TrimSpace(string(output))) }
}

func TestXrayHTTPTLSHandshakeTimeout(t *testing.T) {
 dial,_:=contractRelay(t)
 listener,err:=net.Listen("tcp","127.0.0.1:0"); if err!=nil {t.Fatal(err)}
 var wg sync.WaitGroup
 done:=make(chan struct{})
 wg.Add(1); go func(){ defer wg.Done(); for {c,err:=listener.Accept(); if err!=nil{return}; wg.Add(1); go func(){defer wg.Done(); defer c.Close(); <-done}() } }()
 defer func(){ _=listener.Close(); close(done); wg.Wait() }()
 for _,mode:=range []string{"xray-basic","xray-burst"} {
  start:=time.Now()
  _,err:=contractProbe(context.Background(),mode,"GET","https://"+listener.Addr().String(),80*time.Millisecond,dial)
  elapsed:=time.Since(start)
  if err==nil {t.Fatal("accepted incomplete TLS handshake")}
  if mode=="xray-basic" { if elapsed<4*time.Second || elapsed>7*time.Second {t.Fatalf("basic TLS/request timeout: %s",elapsed)} } else if elapsed>time.Second {t.Fatalf("burst request timeout: %s",elapsed)}
 }
}
