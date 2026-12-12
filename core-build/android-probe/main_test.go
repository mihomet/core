package main

import (
	"bytes"
	"os"
	"strings"
	"testing"
)

const stdoutTypedDiagnostic = "xray subject-map: each runtime adapter must represent exactly one original tag"

// This test is also run as a child process by TestRunCapturesTypedDiagnosticsFromStdout.
func TestProbeOutputCaptureChild(t *testing.T) {
	if os.Getenv("MIHOMET_PROBE_CAPTURE_CHILD") != "1" {
		return
	}
	_, _ = os.Stdout.WriteString(stdoutTypedDiagnostic + "\n")
	t.Fail()
}

func TestRunCapturesTypedDiagnosticsFromStdout(t *testing.T) {
	t.Setenv("MIHOMET_PROBE_CAPTURE_CHILD", "1")
	s := &suite{root: t.TempDir(), core: os.Args[0]}
	_, code := s.run("stdout-diagnostic", "-test.run=^TestProbeOutputCaptureChild$")
	if code != 1 {
		t.Fatalf("child exit code=%d, want 1", code)
	}
	stdout, err := os.ReadFile(s.root + "/stdout-diagnostic.stdout")
	if err != nil {
		t.Fatal(err)
	}
	stderr, err := os.ReadFile(s.root + "/stdout-diagnostic.stderr")
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Contains(stdout, []byte(stdoutTypedDiagnostic)) {
		t.Fatalf("stdout did not retain typed error: %q", stdout)
	}
	if len(stderr) != 0 {
		t.Fatalf("test child should reproduce stdout-only core diagnostics, stderr=%q", stderr)
	}
	if !matchesExpectedDiagnostic(stdout, stderr, stdoutTypedDiagnostic) {
		t.Fatal("combined diagnostic matcher missed exact stdout contract error")
	}
}

func TestAdmissionDiagnosticRecordRetainsStdoutAndCombinedDiagnostic(t *testing.T) {
	stdout := []byte("time=info\n" + stdoutTypedDiagnostic + "\n")
	stderr := []byte("")
	record := admissionDiagnosticRecord(1, false, stdout, stderr, stdoutTypedDiagnostic)
	if record["errorMatched"] != true {
		t.Fatalf("stdout-only diagnostic was not matched: %#v", record)
	}
	if record["diagnostics"] != string(stdout) || record["stdout"] != string(stdout) || record["stderr"] != "" {
		t.Fatalf("diagnostic provenance was not retained: %#v", record)
	}
}

func TestExpectedDiagnosticMatchesLoggerEscapedFieldName(t *testing.T) {
	stdout := []byte(`level=error msg="xray observatory: invalid declaration: json: unknown field \"users\""`)
	if !matchesExpectedDiagnostic(stdout, nil, `unknown field \"users\"`) {
		t.Fatalf("escaped diagnostic was not matched: %q", stdout)
	}
	if matchesExpectedDiagnostic(stdout, nil, `unknown field "users"`) {
		t.Fatalf("unescaped diagnostic unexpectedly matched logger output: %q", stdout)
	}
}

func TestSemanticMembershipOracleKeepsScopesIndependent(t *testing.T) {
	scopeA := map[string]bool{"display primary Ω (2)": true, "display equal Ω": true, "display cost x9": true}
	scopeB := map[string]bool{"scope β runtime": true}
	if !semanticMembershipMatches("semantic-scope-a", scopeA) {
		t.Fatal("valid scope A membership rejected")
	}
	if !semanticMembershipMatches("semantic-scope-b", scopeB) {
		t.Fatal("valid scope B membership rejected")
	}
	if semanticMembershipMatches("semantic-scope-b", scopeA) || semanticMembershipMatches("semantic-scope-a", scopeB) {
		t.Fatal("membership from another scope was accepted")
	}
	withObserver := map[string]bool{"display primary Ω (2)": true, "display equal Ω": true, "display cost x9": true, "observer only 東京": true}
	if semanticMembershipMatches("semantic-scope-a", withObserver) {
		t.Fatal("observer-only subject leaked into scope A balancer")
	}
}

func TestMappedSubjectAdmissionConfigKeepsProbeURLOutOfProxyList(t *testing.T) {
	probeURL := "http://127.0.0.1:43123/check"
	proxyRows := `  - {name: "runtime Ω", type: direct}`
	subjectRows := `        - {tag: "original/subject", proxy: "runtime Ω"}`
	groupRows := "  - name: mapped-group\n    type: load-balance\n"
	config := mappedSubjectAdmissionConfig(probeURL, proxyRows, subjectRows, groupRows)

	if !strings.Contains(config, "proxies:\n"+proxyRows+"\nxray-observatories:\n") {
		t.Fatalf("proxy rows were not rendered under proxies:\n%s", config)
	}
	if !strings.Contains(config, "    probe-url: \""+probeURL+"\"\n") {
		t.Fatalf("probe URL was not rendered as probe-url:\n%s", config)
	}
	if !strings.Contains(config, "      entries:\n"+subjectRows+"\nproxy-groups:\n"+groupRows) {
		t.Fatalf("subject/group rows were not rendered in their sections:\n%s", config)
	}
	if strings.Contains(config, "proxies:\n"+probeURL) || strings.Contains(config, "probe-url: \""+proxyRows+"\"") {
		t.Fatalf("probe URL/proxy rows were transposed:\n%s", config)
	}
}

func TestSemanticLoopbackUDPUsesControlledFixtureWithoutDNS(t *testing.T) {
	f := newFixtures(t.TempDir())
	defer f.close()
	if err := udpCheck(f.primary, f.udp, semanticLoopbackTarget); err != nil {
		t.Fatal(err)
	}
	if got := f.hits("primary", "udp", f.udp); got != 1 {
		t.Fatalf("controlled UDP relay hits=%d, want 1", got)
	}
	f.mu.Lock()
	echo := f.udpEcho
	dnsQueries := f.dnsQueries
	f.mu.Unlock()
	if echo != 1 || dnsQueries != 0 {
		t.Fatalf("controlled UDP echo=%d DNS queries=%d, want 1 and 0", echo, dnsQueries)
	}
}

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
