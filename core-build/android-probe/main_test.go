package main

import (
	"testing"
)

func TestStrictJSONRejectsAmbiguousDocuments(t *testing.T) {
	for _, text := range []string{`{"schemaVersion":1,"schemaVersion":2}`, `{} {}`, `[]`, `{"nested":{"id":1,"id":2}}`} {
		if _, err := fullJSON([]byte(text)); err == nil {
			t.Fatalf("admitted %s", text)
		}
	}
	report, err := fullJSON([]byte(`{"schemaVersion":1,"entries":[{"revision":1}]}`))
	if err != nil || report["schemaVersion"] == nil {
		t.Fatalf("valid report: %v %v", report, err)
	}
}

func TestLoopbackFixtureCountsActualTCPAndUDPSeparately(t *testing.T) {
	f := newFixtures(t.TempDir())
	defer f.close()
	if err := tcpCheck(f.primary, f.tcp, "dns.example.invalid"); err != nil {
		t.Fatal(err)
	}
	if err := udpCheck(f.primary, f.udp, "dns.example.invalid"); err != nil {
		t.Fatal(err)
	}
	if err := tcpCheck(f.backup, f.tcp, "127.0.0.1"); err != nil {
		t.Fatal(err)
	}
	if err := udpCheck(f.backup, f.udp, "127.0.0.1"); err != nil {
		t.Fatal(err)
	}
	for _, label := range []string{"primary", "fallback"} {
		if f.hits(label, "tcp", f.tcp) != 1 || f.hits(label, "udp", f.udp) != 1 {
			t.Fatal("protocol counters alias", label)
		}
	}
	f.mu.Lock()
	tcp, udp := f.tcpEcho, f.udpEcho
	f.mu.Unlock()
	if tcp != 2 || udp != 2 {
		t.Fatalf("endpoint counts %d/%d", tcp, udp)
	}
	if f.allowed("external.invalid", f.tcp) || f.allowed("127.0.0.1", 443) {
		t.Fatal("external fixture route admitted")
	}
}
