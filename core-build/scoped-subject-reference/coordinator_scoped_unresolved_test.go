package config

import "testing"

// An unrelated populated inline provider cannot legitimize a missing mapped tag.
// No Activate, connection or background observation is needed for admission.
func TestCoordinatorScopedMissingRuntimeDespiteUnrelatedProvider(t *testing.T) {
 for _, providerPresent := range []bool{false,true} {
  raw := scopedRaw(t, "{scope: opaque, entries: [{tag: original/A, proxy: 'display/Ω (2)'}, {tag: original/missing, proxy: absent-runtime}]}")
  if providerPresent {
   raw.ProxyProvider = map[string]map[string]any{"unrelated": {"type":"inline", "payload": []map[string]any{{"name":"not-the-mapped-one", "type":"direct"}}}}
  }
  proxies, owners, err := parseProxies(raw)
  if err == nil { closeProxyResources(proxies,owners) }
  if err == nil { t.Errorf("missing subject-map runtime admitted, unrelatedProvider=%t",providerPresent) }
 }
}
