package main

import (
	"bytes"
	"context"
	"os"
	"os/exec"
	"os/signal"
	"reflect"
	"runtime"
	"runtime/debug"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"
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

// Queue both pipe writers in the kernel. They outlive this process, as if a
// descendant had inherited them, without starting an orphan in the test.
func TestCLIOutputHolder(t *testing.T) {
	path := os.Getenv("STAGE9_CLI_SOCKET")
	if path == "" {
		return
	}
	fd, err := syscall.Socket(syscall.AF_UNIX, syscall.SOCK_DGRAM|syscall.SOCK_CLOEXEC, 0)
	if err != nil {
		t.Fatal(err)
	}
	defer syscall.Close(fd)
	if err := syscall.Sendmsg(fd, []byte{1}, syscall.UnixRights(1, 2), &syscall.SockaddrUnix{Name: path}, 0); err != nil {
		t.Fatal(err)
	}
	_, _ = os.Stdout.WriteString(strconv.Itoa(os.Getpid()) + "\n")
	_, _ = os.Stderr.WriteString("stderr ready\n")
	if os.Getenv("STAGE9_CLI_SLEEP") == "1" {
		time.Sleep(40 * time.Second)
	}
}

func TestRunDeadlineJoinsOutputWorkers(t *testing.T) {
	for _, tc := range []struct {
		name, sleep string
		timeout     time.Duration
	}{
		{"kill-at-deadline", "1", time.Second},
		{"exit-with-open-writers", "0", 10 * time.Second},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			fd, err := syscall.Socket(syscall.AF_UNIX, syscall.SOCK_DGRAM|syscall.SOCK_NONBLOCK|syscall.SOCK_CLOEXEC, 0)
			if err != nil {
				t.Fatal(err)
			}
			defer syscall.Close(fd)
			path := dir + "/sock"
			if err := syscall.Bind(fd, &syscall.SockaddrUnix{Name: path}); err != nil {
				t.Fatal(err)
			}
			t.Setenv("STAGE9_CLI_SOCKET", path)
			t.Setenv("STAGE9_CLI_SLEEP", tc.sleep)
			if err := warmupInstalledNetworkPoller(); err != nil {
				t.Fatal(err)
			}
			before, err := processFDTargets()
			if err != nil {
				t.Fatal(err)
			}
			s := suite{root: dir, core: os.Args[0], mode: "installed-native"}
			start := time.Now()
			out, code := s.runWithTimeout(tc.name, tc.timeout, "-test.run=^TestCLIOutputHolder$")
			elapsed := time.Since(start)
			pid, err := strconv.Atoi(strings.SplitN(string(out), "\n", 2)[0])
			if err != nil || pid <= 0 {
				t.Fatalf("child never reported its PID: %q", out)
			}
			stderr, err := os.ReadFile(dir + "/" + tc.name + ".stderr")
			if err != nil || string(stderr) != "stderr ready\n" {
				t.Fatalf("stderr: %q, %v", stderr, err)
			}
			if code != 124 || len(s.records) != 1 || s.records[0]["deadline"] != true || s.records[0]["reaped"] != true || s.records[0]["exitCode"] != 124 {
				t.Fatalf("timeout was not recorded as a reaped failure: %d %+v", code, s.records)
			}
			if elapsed > 6*time.Second || (tc.sleep == "1" && elapsed < tc.timeout) {
				t.Fatalf("unexpected deadline/drain time: %v", elapsed)
			}
			if _, err := syscall.Wait4(pid, nil, syscall.WNOHANG, nil); err != syscall.ECHILD {
				t.Fatalf("child %d not reaped by run: %v", pid, err)
			}
			after, err := processFDTargets()
			if err != nil || !reflect.DeepEqual(before, after) {
				t.Fatalf("leaked descriptors: %v %+v", err, fdTargetDiff(before, after))
			}
			assertPipeReadersClosed(t, fd)
			stack := make([]byte, 128*1024)
			n := runtime.Stack(stack, true)
			if n == len(stack) || bytes.Contains(stack[:n], []byte("os/exec.(*Cmd).Wait(")) || bytes.Contains(stack[:n], []byte("os/exec.(*Cmd).writerDescriptor.func")) {
				t.Fatalf("outstanding Wait or output pump: %s", stack[:n])
			}
			t.Logf("pid=%d elapsed=%v code=%d Wait4=ECHILD stdout/stderr=EPIPE FD delta=0", pid, elapsed, code)
		})
	}
}

func assertPipeReadersClosed(t *testing.T, fd int) {
	t.Helper()
	oob := make([]byte, syscall.CmsgSpace(8))
	_, n, _, _, err := syscall.Recvmsg(fd, make([]byte, 1), oob, 0)
	if err != nil {
		t.Fatal(err)
	}
	msgs, err := syscall.ParseSocketControlMessage(oob[:n])
	if err != nil || len(msgs) != 1 {
		t.Fatalf("expected both output writers: %v, %v", msgs, err)
	}
	writers, err := syscall.ParseUnixRights(&msgs[0])
	for _, writer := range writers {
		defer syscall.Close(writer)
	}
	if err != nil || len(writers) != 2 {
		t.Fatalf("expected stdout and stderr: %v, %v", writers, err)
	}
	for i, writer := range writers {
		if _, err := syscall.Write(writer, []byte{1}); err != syscall.EPIPE {
			t.Errorf("stream %d still has a reader: %v", i+1, err)
		}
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

func TestMappedSubjectEndpointExpansionUsesStrictMapField(t *testing.T) {
	config := mappedSubjectAdmissionConfigWithMapExtra(
		"http://127.0.0.1:43123/check",
		`  - {name: "runtime Ω", type: direct}`,
		`        - {tag: "original/subject", proxy: "runtime Ω"}`,
		"  - name: mapped-group\n    type: load-balance\n",
		"      endpoints: [\"one\", \"two\"]\n",
	)
	if !strings.Contains(config, "      endpoints: [\"one\", \"two\"]\n      entries:\n") {
		t.Fatalf("endpoint expansion marker was not rendered in subject-map: %s", config)
	}
	if strings.Contains(config, "proxy: \"runtime Ω\", endpoints:") {
		t.Fatal("endpoint marker leaked into a valid subject entry")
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

func TestFinalProbeResultOnlyPassesAfterZeroExit(t *testing.T) {
	for _, tc := range []struct {
		status int
		want   string
	}{{0, "PASS"}, {1, "FAIL"}, {124, "FAIL"}} {
		got := finalProbeResult(tc.status, record{"mode": "installed-native"})
		if got["result"] != tc.want || got["exitCode"] != tc.status {
			t.Fatalf("status %d produced %#v", tc.status, got)
		}
	}
}

func TestInstalledNativeIdentityRejectsShellAndNonInstalledImages(t *testing.T) {
	base := "/data/app/~~owned/org.mihomet.corequalification.stage9/lib/x86_64"
	probe := base + "/libstage9probe.so"
	core := base + "/libmihomo-x86_64.so"
	fileMode := os.FileMode(0555)
	rootOwned0755 := os.FileMode(0755)
	dirMode := os.ModeDir | 0755
	tests := []struct {
		name                                     string
		pkg                                      string
		uid, euid                                int
		probe, core                              string
		probeMode, coreMode, dirMode             os.FileMode
		probeWritable, coreWritable, dirWritable bool
		actualSHA, expectedSHA                   string
		wantErr                                  bool
	}{
		{"ordinary-installed-root-owned-0755", stage9FixturePackage, 10123, 10123, probe, core, rootOwned0755, rootOwned0755, dirMode, false, false, false, "abc", "abc", false},
		{"adb-shell-uid", stage9FixturePackage, 2000, 2000, probe, core, fileMode, fileMode, dirMode, false, false, false, "abc", "abc", true},
		{"root-uid", stage9FixturePackage, 0, 0, probe, core, fileMode, fileMode, dirMode, false, false, false, "abc", "abc", true},
		{"effective-uid-mismatch", stage9FixturePackage, 10123, 2000, probe, core, fileMode, fileMode, dirMode, false, false, false, "abc", "abc", true},
		{"wrong-package", "org.mihomet.app", 10123, 10123, probe, core, fileMode, fileMode, dirMode, false, false, false, "abc", "abc", true},
		{"copied-data-image", stage9FixturePackage, 10123, 10123, "/data/user/0/org.mihomet.corequalification.stage9/files/libstage9probe.so", "/data/user/0/org.mihomet.corequalification.stage9/files/libmihomo-x86_64.so", fileMode, fileMode, dirMode, false, false, false, "abc", "abc", true},
		{"wrong-native-directory", stage9FixturePackage, 10123, 10123, probe, "/data/app/~~owned/org.mihomet.corequalification.stage9/lib/arm64-v8a/libmihomo-arm64-v8a.so", fileMode, fileMode, dirMode, false, false, false, "abc", "abc", true},
		{"writable-core", stage9FixturePackage, 10123, 10123, probe, core, fileMode, 0755, dirMode, false, true, false, "abc", "abc", true},
		{"writable-native-directory-by-fixture", stage9FixturePackage, 10123, 10123, probe, core, fileMode, fileMode, dirMode, false, false, true, "abc", "abc", true},
		{"wrong-core-hash", stage9FixturePackage, 10123, 10123, probe, core, fileMode, fileMode, dirMode, false, false, false, "abc", "def", true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			err := validateInstalledNativeIdentity(tc.pkg, tc.uid, tc.euid, tc.probe, tc.core, tc.probeMode, tc.coreMode, tc.dirMode, tc.probeWritable, tc.coreWritable, tc.dirWritable, tc.actualSHA, tc.expectedSHA)
			if (err != nil) != tc.wantErr {
				t.Fatalf("error=%v wantErr=%v", err, tc.wantErr)
			}
		})
	}
}

func TestInstalledNativeWorkRootMustBeFixturePrivateFiles(t *testing.T) {
	valid := "/data/user/0/" + stage9FixturePackage + "/files/stage9-work"
	if err := validateInstalledWorkRoot(stage9FixturePackage, valid); err != nil {
		t.Fatalf("valid work root rejected: %v", err)
	}
	for _, bad := range []string{"/data/local/tmp/stage9-work", "/data/user/0/org.mihomet.app/files/stage9-work", "/data/user/0/" + stage9FixturePackage + "/cache/stage9-work"} {
		if err := validateInstalledWorkRoot(stage9FixturePackage, bad); err == nil {
			t.Fatalf("admitted non-private work root %q", bad)
		}
	}
}

func TestParseProcessStatHandlesRightParenthesisInCommandName(t *testing.T) {
	fields := []string{"S", "17"}
	for i := 2; i < 19; i++ {
		fields = append(fields, "0")
	}
	fields = append(fields, "987654")
	pid, ppid, ticks, err := parseProcessStat("321 (fixture ) probe) " + strings.Join(fields, " "))
	if err != nil {
		t.Fatal(err)
	}
	if pid != 321 || ppid != 17 || ticks != 987654 {
		t.Fatalf("identity=%d/%d/%d", pid, ppid, ticks)
	}
}

func TestFDTargetDiffReportsAddRemoveAndReplacement(t *testing.T) {
	before := []record{{"fd": 3, "target": "/dev/null"}, {"fd": 7, "target": "anon_inode:[eventpoll]"}}
	after := []record{{"fd": 3, "target": "/dev/null"}, {"fd": 7, "target": "socket:[42]"}, {"fd": 9, "target": "anon_inode:[eventfd]"}}
	diff := fdTargetDiff(before, after)
	if got := diff["added"].([]record); len(got) != 1 || got[0]["fd"] != 9 || got[0]["target"] != "anon_inode:[eventfd]" {
		t.Fatalf("added FD diff = %#v", got)
	}
	if got := diff["removed"].([]record); len(got) != 0 {
		t.Fatalf("removed FD diff = %#v", got)
	}
	if got := diff["changed"].([]record); len(got) != 1 || got[0]["fd"] != 7 || got[0]["before"] != "anon_inode:[eventpoll]" || got[0]["after"] != "socket:[42]" {
		t.Fatalf("changed FD diff = %#v", got)
	}
}

func TestSelectAffinityCPUsCapsAllowedSetDeterministically(t *testing.T) {
	got, err := selectAffinityCPUs("0-3,6", 2)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, []int{0, 1}) {
		t.Fatalf("selected CPUs=%v, want [0 1]", got)
	}
	got, err = selectAffinityCPUs("4,7", 2)
	if err != nil || !reflect.DeepEqual(got, []int{4, 7}) {
		t.Fatalf("small allowed set=%v err=%v", got, err)
	}
	if _, err = selectAffinityCPUs("", 2); err == nil {
		t.Fatal("empty CPU list accepted")
	}
	if _, err = selectAffinityCPUs("0-3", 0); err == nil {
		t.Fatal("zero affinity limit accepted")
	}
}

func TestCPUSetMaskUsesLinuxBitOrderingAndRejectsOutOfRange(t *testing.T) {
	mask, err := cpuSetMask([]int{0, 9})
	if err != nil {
		t.Fatal(err)
	}
	if len(mask) != 128 || mask[0] != 1 || mask[1] != 2 {
		t.Fatalf("CPU mask prefix=%v len=%d, want [1 2] and 128 bytes", mask[:2], len(mask))
	}
	if _, err = cpuSetMask(nil); err == nil {
		t.Fatal("empty CPU mask accepted")
	}
	if _, err = cpuSetMask([]int{1024}); err == nil {
		t.Fatal("CPU ID outside cpu_set_t accepted")
	}
}

func TestAffinitySubsetAndTaskSnapshotValidation(t *testing.T) {
	if !affinitySubset([]int{1, 3}, []int{0, 1, 2, 3}) {
		t.Fatal("valid affinity subset rejected")
	}
	if affinitySubset([]int{1, 4}, []int{0, 1, 2, 3}) {
		t.Fatal("out-of-set CPU accepted")
	}
	if !allTaskAffinitiesWithin([]record{{"allowedCpus": []int{0, 1}}, {"allowedCpus": []int{1}}}, []int{0, 1}) {
		t.Fatal("valid task affinity snapshot rejected")
	}
	if allTaskAffinitiesWithin([]record{{"allowedCpus": []int{0, 2}}}, []int{0, 1}) {
		t.Fatal("task outside restricted CPU set accepted")
	}
}

func TestWaitDoesNotInferSuccessWithoutResult(t *testing.T) {
	for _, closed := range []bool{false, true} {
		done := make(chan childResult)
		if closed {
			close(done)
		}
		started := time.Now()
		result, reaped := waitForChild(done, 10*time.Millisecond)
		if reaped || result.exitCode != -1 || result.err == nil || time.Since(started) > time.Second {
			t.Fatalf("missing Wait: %+v, reaped=%t", result, reaped)
		}
	}
}

func TestStopEscalationIsReapedAndNeverPasses(t *testing.T) {
	if os.Getenv("STAGE9_IGNORE_TERM") == "1" {
		signal.Ignore(syscall.SIGTERM)
		if err := os.WriteFile(os.Getenv("STAGE9_READY"), []byte("ready"), 0600); err != nil {
			t.Fatal(err)
		}
		time.Sleep(15 * time.Second)
		return
	}
	dir := t.TempDir()
	log, err := os.Create(dir + "/log")
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestStopEscalationIsReapedAndNeverPasses$")
	cmd.Env = append(os.Environ(), "STAGE9_IGNORE_TERM=1", "STAGE9_READY="+dir+"/ready")
	cmd.Stdout = log
	cmd.Stderr = log
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	c := &child{cmd: cmd, cancel: cancel, ctx: ctx, done: make(chan childResult, 1), log: log, pid: cmd.Process.Pid}
	go c.wait()
	defer func() {
		if !c.stopped {
			cancel()
			waitForChild(c.done, 2*time.Second)
			_ = log.Close()
		}
	}()
	for {
		if _, err := os.Stat(dir + "/ready"); err == nil {
			break
		}
		if ctx.Err() != nil {
			t.Fatal(ctx.Err())
		}
		time.Sleep(time.Millisecond)
	}
	row, ok := c.shutdown(15*time.Millisecond, 3*time.Second)
	if ok || row["shutdownEscalated"] != true || row["reaped"] != true || row["exitCode"] != -1 || row["deadline"] != false {
		t.Fatalf("forced stop: %v", row)
	}
}

func TestProcContextRemovesOnlyOneTerminator(t *testing.T) {
	const label = "u:r:untrusted_app:s0:c18,c256"
	for input, want := range map[string]string{label: label, label + "\x00": label, label + "\x00\x00": label + "\x00", label + "\x00z": label + "\x00z", label + " ": label + " "} {
		if got := procContext([]byte(input)); got != want {
			t.Errorf("%q -> %q, want %q", input, got, want)
		}
	}
}

func TestDiscoveryRestoresOnlyFixtureForExport(t *testing.T) {
	dir := t.TempDir()
	helper := dir + "/check"
	if err := os.WriteFile(helper, []byte("#!/bin/sh\n[ \"$1\" = -capabilities ] && [ ! -r \"$5\" ] || exit 4\n"), 0700); err != nil {
		t.Fatal(err)
	}
	s := suite{root: dir, core: helper}
	_, code := s.discover(dir + "/absent")
	info, err := os.Stat(dir + "/unread-profile.yaml")
	if err != nil || info.Mode().Perm() != 0600 || code != 0 {
		t.Fatalf("profile not protected during lookup or not restored: %v %v %d", info, err, code)
	}
	if _, err := os.ReadFile(dir + "/unread-profile.yaml"); err != nil {
		t.Fatal(err)
	}
}

func TestRelayOwnsNoPipeFDs(t *testing.T) {
	old := debug.SetGCPercent(-1)
	defer debug.SetGCPercent(old)
	if err := warmupInstalledNetworkPoller(); err != nil {
		t.Fatal(err)
	}
	before, err := processFDTargets()
	if err != nil {
		t.Fatal(err)
	}
	f := newFixtures(t.TempDir())
	defer func() {
		f.close()
		after, err := processFDTargets()
		if err != nil {
			t.Fatal(err)
		}
		t.Logf("owned descriptor diff: %+v", fdTargetDiff(before, after))
		if !reflect.DeepEqual(before, after) {
			t.Fatal("relay retained descriptors after close")
		}
	}()
	for range 3 {
		if err := tcpCheck(f.primary, f.tcp, "127.0.0.1"); err != nil {
			t.Fatal(err)
		}
	}
}
