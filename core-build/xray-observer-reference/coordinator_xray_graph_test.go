package config

import (
 "fmt"
 "testing"

 "github.com/metacubex/mihomo/adapter/outboundgroup"
)

// Parse the real named-observatory graph only. No providers are activated and
// no recursive dial is attempted: the admitted subject/dialer edges prove the loop.
func TestCoordinatorXraySubjectDialerCannotReenterItsBalancer(t *testing.T) {
 for _, mode := range []string{"basic", "burst"} {
  for _, cyclic := range []bool{false, true} {
   t.Run(fmt.Sprintf("%s/cyclic=%v", mode, cyclic), func(t *testing.T) {
    raw := DefaultRawConfig()
    observer := "named: {mode: " + mode + ", subject-selector: ['arbitrary/'], max-nodes: 4"
    if mode == "burst" { observer += ", ping-config: {}" }
    raw.XrayObservatories = xrayNodeFor(t, observer + "}")
    next := "transport-hop"
    if cyclic { next = "native" }
    raw.Proxy = []map[string]any{{"name":"arbitrary/subject", "type":"socks5", "server":"127.0.0.1", "port":9, "dialer-proxy":next}}
    raw.ProxyGroup = []map[string]any{
     {"name":"transport-hop", "type":"select", "proxies":[]string{"DIRECT"}},
     {"name":"native", "type":"load-balance", "strategy":"least-load", "least-load":map[string]any{"observatory":"named", "selector":[]string{"arbitrary/"}}},
    }
    proxies, owners, err := parseProxies(raw)
    if err != nil {
     if !cyclic { t.Fatalf("legitimate transport group rejected: %v", err) }
     t.Logf("cyclic named-observer graph rejected: %v", err)
     return
    }
    defer closeProxyResources(proxies, owners)
    group := proxies["native"].Adapter().(*outboundgroup.LoadBalance)
    subjects := group.Proxies()
    if len(subjects) != 1 || subjects[0].Name() != "arbitrary/subject" {
     t.Fatalf("did not exercise actual named-observer subject selection: %+v", subjects)
    }
    if subjects[0].ProxyInfo().DialerProxy != next { t.Fatal("fixture lost its real dialer-proxy edge") }
    if cyclic {
     t.Errorf("parser admitted actual cycle: native -> %s -> dialer-proxy=%s; no observer or dial was started", subjects[0].Name(), subjects[0].ProxyInfo().DialerProxy)
    }
   })
  }
 }
}
