// Standalone Android verification fixture. It launches the actual candidate core;
// its loopback services never provide an external network route.
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"math/big"
	"net"
	"net/http"
	urlparse "net/url"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"runtime"
	"runtime/debug"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

type record map[string]any
type suite struct {
	root, core, version string
	newImage            string
	legacyImage         string
	newHash             string
	legacyHash          string
	expectedCoreHash    string
	mode                string
	fixturePackage      string
	caps                map[string]any
	records             []record
	children            []*child
	fixtures            *fixtures
	affinityControl     record
}

const controllerSecret = "stage8-local-secret"

func must(err error) {
	if err != nil {
		panic(err)
	}
}
func writeJSON(path string, v any) {
	b, e := json.MarshalIndent(v, "", "  ")
	must(e)
	must(os.WriteFile(path, append(b, '\n'), 0600))
}
func (s *suite) note(name string, v record) {
	v["case"] = name
	s.records = append(s.records, v)
	writeJSON(filepath.Join(s.root, "progress.json"), s.records)
}
func (s *suite) require(ok bool, format string, args ...any) {
	if !ok {
		panic(fmt.Sprintf(format, args...))
	}
}

func combinedDiagnostics(stdout, stderr []byte) []byte {
	diagnostics := make([]byte, 0, len(stdout)+len(stderr))
	diagnostics = append(diagnostics, stdout...)
	diagnostics = append(diagnostics, stderr...)
	return diagnostics
}

func matchesExpectedDiagnostic(stdout, stderr []byte, expected string) bool {
	if expected == "" {
		return true
	}
	return bytes.Contains(combinedDiagnostics(stdout, stderr), []byte(expected))
}

func admissionDiagnosticRecord(code int, accepted bool, stdout, stderr []byte, expected string) record {
	diagnostics := combinedDiagnostics(stdout, stderr)
	return record{
		"exitCode":       code,
		"accepted":       accepted,
		"expectedError":  expected,
		"errorMatched":   matchesExpectedDiagnostic(stdout, stderr, expected),
		"diagnostics":    string(diagnostics),
		"stdout":         string(stdout),
		"stderr":         string(stderr),
		"networkStarted": false,
	}
}
func fullJSON(data []byte) (map[string]any, error) {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var parse func() (any, error)
	parse = func() (any, error) {
		token, err := d.Token()
		if err != nil {
			return nil, err
		}
		switch token {
		case json.Delim('{'):
			m := map[string]any{}
			for d.More() {
				key, e := d.Token()
				if e != nil {
					return nil, e
				}
				k, ok := key.(string)
				if !ok {
					return nil, errors.New("nonstring key")
				}
				if _, ok = m[k]; ok {
					return nil, errors.New("duplicate key")
				}
				v, e := parse()
				if e != nil {
					return nil, e
				}
				m[k] = v
			}
			_, err = d.Token()
			return m, err
		case json.Delim('['):
			a := []any{}
			for d.More() {
				v, e := parse()
				if e != nil {
					return nil, e
				}
				a = append(a, v)
			}
			_, err = d.Token()
			return a, err
		default:
			return token, nil
		}
	}
	value, err := parse()
	if err != nil {
		return nil, err
	}
	if _, err = d.Token(); err != io.EOF {
		return nil, errors.New("trailing JSON")
	}
	m, ok := value.(map[string]any)
	if !ok {
		return nil, errors.New("expected object")
	}
	return m, nil
}
func (s *suite) run(name string, args ...string) ([]byte, int) {
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, s.core, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL}
	cmd.Env = append(os.Environ(), "GOMAXPROCS=2", "GOMEMLIMIT=512MiB")
	var out, errout bytes.Buffer
	cmd.Stdout = &out
	cmd.Stderr = &errout
	var fdTargetsBefore []record
	if s.mode == "installed-native" {
		var fdErr error
		fdTargetsBefore, fdErr = processFDTargets()
		must(fdErr)
	}
	start := time.Now()
	var e error
	if s.mode == "installed-native" && s.affinityControl != nil && s.affinityControl["platformAllowsRestriction"] == true {
		e = startWithThreadAffinity(cmd, s.affinityControl["requestedCpuList"].(string))
	} else {
		e = cmd.Start()
	}
	if e == nil {
		wait := make(chan error, 1)
		go func() { wait <- cmd.Wait() }()
		select {
		case e = <-wait:
		case <-ctx.Done():
			// CommandContext normally kills the direct child, but Android's
			// bionic exec/wait path can leave the wait blocked. Kill explicitly
			// and keep a bounded reap so one malformed admission cannot consume
			// the whole installed fixture deadline.
			if cmd.Process != nil {
				_ = cmd.Process.Kill()
			}
			select {
			case e = <-wait:
			case <-time.After(2 * time.Second):
				e = errors.New("child wait did not complete after bounded kill")
			}
		}
	}
	var fdAudit record
	if s.mode == "installed-native" {
		fdTargetsAfter, fdErr := processFDTargets()
		must(fdErr)
		fdAudit = record{
			"beforeCount":   len(fdTargetsBefore),
			"afterCount":    len(fdTargetsAfter),
			"beforeTargets": fdTargetsBefore,
			"afterTargets":  fdTargetsAfter,
			"diff":          fdTargetDiff(fdTargetsBefore, fdTargetsAfter),
		}
	}
	code := 0
	if e != nil {
		code = 1
		var exit *exec.ExitError
		if errors.As(e, &exit) {
			code = exit.ExitCode()
		}
	}
	if ctx.Err() != nil {
		code = 124
	}
	must(os.WriteFile(filepath.Join(s.root, name+".stdout"), out.Bytes(), 0600))
	must(os.WriteFile(filepath.Join(s.root, name+".stderr"), errout.Bytes(), 0600))
	reaped := cmd.ProcessState != nil && cmd.ProcessState.Exited()
	if cmd.Process != nil {
		reaped = reaped && errors.Is(syscall.Kill(cmd.Process.Pid, 0), syscall.ESRCH)
	}
	s.require(reaped, "child not reaped: %s", name)
	runRecord := record{"argv": args, "exitCode": code, "elapsedMs": time.Since(start).Milliseconds(), "reaped": reaped, "deadline": ctx.Err() != nil}
	if fdAudit != nil {
		runRecord["ownedProcessFDDelta"] = fdAudit
	}
	s.note(name, runRecord)
	return out.Bytes(), code
}

const base = "mode: rule\nallow-lan: false\nbind-address: 127.0.0.1\nlog-level: debug\nprofile:\n  store-selected: false\n  store-fake-ip: false\nrules: ['MATCH,DIRECT']\n"

func (s *suite) config(name, text string) string {
	p := filepath.Join(s.root, name+".yaml")
	must(os.WriteFile(p, []byte(text), 0600))
	return p
}
func (s *suite) discover(home string) ([]byte, int) {
	// Android shell SELinux can forbid FIFO creation in /data/local/tmp.
	// A real unreadable regular file still proves discovery does not load it.
	unreadable := filepath.Join(s.root, "unread-profile.yaml")
	must(os.WriteFile(unreadable, []byte("invalid: [profile must never be parsed"), 0600))
	must(os.Chmod(unreadable, 0000))
	// Keep the denial real for the entire lookup, then allow run-as to archive our fixture.
	defer func() { must(os.Chmod(unreadable, 0600)) }()
	_, err := os.ReadFile(unreadable)
	s.require(errors.Is(err, os.ErrPermission), "discovery fixture must actually be unreadable: %v", err)
	s.note("discovery-profile-unreadable", record{"actualEACCES": true, "uid": os.Getuid(), "profile": unreadable})
	return s.run("capabilities", "-capabilities", "-d", home, "-f", unreadable)
}

func (s *suite) cli() {
	out, code := s.run("version", "-v")
	s.require(code == 0 && bytes.Contains(out, []byte(s.version)), "version: %d %s", code, out)
	home := filepath.Join(s.root, "discovery-must-not-exist")
	out, code = s.discover(home)
	s.require(code == 0, "capabilities exit %d", code)
	caps, e := fullJSON(out)
	must(e)
	s.require(caps["meta"] == true && caps["version"] == s.version && caps["implementation"] == "mihomet-core" && caps["schemaVersion"] == json.Number("1"), "capability report: %v", caps)
	expected := map[string]bool{"mihomet.least-load.native-bounded-burst": false, "mihomet.reality.mldsa65-verify": false, "mihomet.least-load.xray-observatory-finite": false, "mihomet.least-load.scoped-subjects": false}
	items, ok := caps["capabilities"].([]any)
	s.require(ok && len(items) == 4, "capability list")
	for _, entry := range items {
		m, ok := entry.(map[string]any)
		s.require(ok, "entry")
		id, ok := m["id"].(string)
		s.require(ok && !expected[id] && m["revision"] == json.Number("1"), "entry: %v", m)
		_, known := expected[id]
		s.require(known, "unknown ID")
		expected[id] = true
	}
	for id, found := range expected {
		s.require(found, "missing exact capability %s", id)
	}
	_, e = os.Stat(home)
	s.require(os.IsNotExist(e), "discovery created home")
	stderr, e := os.ReadFile(filepath.Join(s.root, "capabilities.stderr"))
	must(e)
	s.require(len(stderr) == 0, "discovery stderr")
	s.caps = caps
	writeJSON(filepath.Join(s.root, "capabilities.json"), caps)
	cases := []struct {
		name, text string
		admit      bool
	}{
		{"legacy", base, true},
		{"known-revisions", base + "required-capabilities:\n - {id: mihomet.least-load.native-bounded-burst, revision: 1}\n - {id: mihomet.reality.mldsa65-verify, revision: 1}\n - {id: mihomet.least-load.xray-observatory-finite, revision: 1}\n - {id: mihomet.least-load.scoped-subjects, revision: 1}\n", true},
		{"scoped-only-requirement-no-map", base + "required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 1}]\n", true},
		{"unknown-requirement", base + "required-capabilities: [{id: fixture.unavailable, revision: 1}]\n", false},
		{"future-revision", base + "required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: 2}]\n", false},
		{"future-scoped-revision", base + "required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 2}]\n", false},
		{"malformed-requirement", base + "required-capabilities: {}\n", false},
		{"requirement-schema", base + "required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: 1, schemaVersion: 2}]\n", false},
		{"quoted-revision", base + "required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: '1'}]\n", false},
		{"duplicate-requirement", base + "required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 1}, {id: mihomet.least-load.scoped-subjects, revision: 1}]\n", false},
		{"unsupported-mode", base + "xray-observatories: {unused: {mode: invented, subject-selector: [opaque/]}}\n", false},
		{"unsupported-method", base + "xray-observatories: {unused: {mode: burst, subject-selector: [opaque/], ping-config: {http-method: POST}}}\n", false},
		{"unprotected-connectivity", base + "xray-observatories: {unused: {mode: burst, subject-selector: [opaque/], ping-config: {connectivity: 'http://127.0.0.1:1/'}}}\n", false},
		{"malformed-yaml", "xray-observatories: [", false},
	}
	for _, c := range cases {
		p := s.config(c.name, c.text)
		out, code = s.run(c.name, "-t", "-d", filepath.Join(s.root, c.name+"-home"), "-f", p)
		s.require((code == 0) == c.admit && code != 124, "admission %s: %d %s", c.name, code, out)
		if !c.admit && (strings.Contains(c.name, "requirement") || c.name == "quoted-revision" || c.name == "future-revision") {
			stderr, e := os.ReadFile(filepath.Join(s.root, c.name+".stderr"))
			must(e)
			combined := append(append([]byte(nil), out...), stderr...)
			s.require(bytes.Contains(combined, []byte("required-capabilities")), "missing typed requirement error: %s", combined)
		}
	}
}

func fileSHA256(path string) string {
	b, err := os.ReadFile(path)
	must(err)
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

func installSelectedImage(source, selected string) {
	input, err := os.Open(source)
	must(err)
	defer input.Close()
	temp, err := os.CreateTemp(filepath.Dir(selected), ".selected-core-*")
	must(err)
	name := temp.Name()
	defer os.Remove(name)
	_, copyErr := io.Copy(temp, input)
	if copyErr == nil {
		copyErr = temp.Chmod(0700)
	}
	if copyErr == nil {
		copyErr = temp.Sync()
	}
	closeErr := temp.Close()
	must(copyErr)
	must(closeErr)
	must(os.Rename(name, selected))
}

func semanticSubjectMap(scope, tags, runtimeNames string) string {
	return fmt.Sprintf(`mode: rule
allow-lan: false
bind-address: 127.0.0.1
log-level: debug
profile: {store-selected: false, store-fake-ip: false}
dns: {enable: false}
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
  - {id: mihomet.least-load.scoped-subjects, revision: 1}
proxies:
  - {name: "display primary Ω (2)", type: direct}
  - {name: "display equal Ω", type: direct}
  - {name: "display cost x9", type: direct}
  - {name: "observer only 東京", type: direct}
xray-observatories:
  semantic:
    mode: basic
    probe-url: "http://127.0.0.1:1/check"
    probe-interval: 1h
    enable-concurrency: true
    subject-selector: ["original/", "observer/"]
    max-nodes: 4
    subject-map:
      scope: %q
      entries:
%s
proxy-groups:
  - name: semantic-group
    type: load-balance
    strategy: least-load
    fallback: DIRECT
    least-load:
      observatory: semantic
      selector: ["original/"]
      costs:
%s
      expected: 1
      baselines: [1ms, 10s]
rules: ['MATCH,semantic-group']
`, scope, tags, runtimeNames)
}

func (s *suite) mappingAdmissionConfig(scope, capabilitySet string) string {
	marker := ""
	switch capabilitySet {
	case "both":
		marker = "  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}\n  - {id: mihomet.least-load.scoped-subjects, revision: 1}\n"
	case "finite-only":
		marker = "  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}\n"
	case "scoped-only":
		marker = "  - {id: mihomet.least-load.scoped-subjects, revision: 1}\n"
	}
	requirement := ""
	if capabilitySet != "none" {
		requirement = "required-capabilities:\n" + marker
	}
	return fmt.Sprintf(`mode: rule
profile: {store-selected: false, store-fake-ip: false}
dns: {enable: false}
%sproxies:
  - {name: "display Ω", type: direct}
xray-observatories:
  mapped:
    mode: basic
    probe-url: "http://127.0.0.1:1/check"
    probe-interval: 1h
    subject-selector: ["original/"]
    max-nodes: 1
    subject-map:
      scope: %q
      entries: [{tag: "original/subject x0", proxy: "display Ω"}]
proxy-groups:
  - name: mapped-group
    type: load-balance
    strategy: least-load
    fallback: DIRECT
    least-load: {observatory: mapped, selector: ["original/"], expected: 1}
rules: ['MATCH,mapped-group']
`, requirement, scope)
}

func mappedSubjectAdmissionConfigWithMapExtra(probeURL, proxyRows, subjectRows, extraGroups, subjectMapExtra string) string {
	return fmt.Sprintf(`mode: rule
profile: {store-selected: false, store-fake-ip: false}
dns: {enable: false}
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
  - {id: mihomet.least-load.scoped-subjects, revision: 1}
proxies:
%s
xray-observatories:
  mapped:
    mode: basic
    probe-url: %q
    probe-interval: 1h
    subject-selector: ["original/"]
    max-nodes: 4
    subject-map:
      scope: "stage8 admission/東京"
%s      entries:
%s
proxy-groups:
%s
rules: ['MATCH,DIRECT']
`, proxyRows, probeURL, subjectMapExtra, subjectRows, extraGroups)
}

func mappedSubjectAdmissionConfig(probeURL, proxyRows, subjectRows, extraGroups string) string {
	return mappedSubjectAdmissionConfigWithMapExtra(probeURL, proxyRows, subjectRows, extraGroups, "")
}

func (s *suite) scopedSubjectAdmissionCases() {
	baseGroup := `  - name: mapped-group
    type: load-balance
    strategy: least-load
    fallback: DIRECT
    least-load: {observatory: mapped, selector: ["original/"]}
`
	fixtures := newFixtures(s.root)
	defer fixtures.close()
	probeURL := fmt.Sprintf("http://127.0.0.1:%d/check", fixtures.http)
	cases := []struct {
		name, config, expectedError string
		accept                      bool
	}{
		{
			name: "scoped-direct-reject-positive",
			config: mappedSubjectAdmissionConfig(
				probeURL,
				`  - {name: "named direct A", type: direct}
  - {name: "named direct B", type: direct}
  - {name: "named reject", type: reject}`,
				`        - {tag: "original/direct-A", proxy: "named direct A"}
        - {tag: "original/direct-B", proxy: "named direct B"}
        - {tag: "original/reject", proxy: "named reject"}`,
				baseGroup),
			accept: true,
		},
		{
			name: "scoped-ambiguous-runtime-alias-rejected",
			config: mappedSubjectAdmissionConfig(
				probeURL,
				`  - {name: "one endpoint", type: direct}`,
				`        - {tag: "original/A", proxy: "one endpoint"}
        - {tag: "original/B", proxy: "one endpoint"}`,
				baseGroup),
			expectedError: "each runtime adapter must represent exactly one original tag",
		},
		{
			name: "scoped-duplicate-original-tag-rejected",
			config: mappedSubjectAdmissionConfig(
				probeURL,
				`  - {name: "runtime A", type: direct}
  - {name: "runtime B", type: direct}`,
				`        - {tag: "original/A", proxy: "runtime A"}
        - {tag: "original/A", proxy: "runtime B"}`,
				baseGroup),
			expectedError: "invalid or duplicate original tag/runtime name",
		},
		{
			name: "scoped-expanded-group-target-rejected",
			config: mappedSubjectAdmissionConfig(
				probeURL,
				`  - {name: "endpoint A", type: direct}
  - {name: "endpoint B", type: direct}`,
				`        - {tag: "original/expanded", proxy: "expanded pool"}`,
				`  - name: expanded pool
    type: select
    proxies: ["endpoint A", "endpoint B"]
`+baseGroup),
			expectedError: "unresolved runtime adapter in initial membership",
		},
		{
			name: "scoped-multiuser-expansion-rejected",
			config: mappedSubjectAdmissionConfig(
				probeURL,
				`  - {name: "runtime A", type: direct}`,
				`        - {tag: "original/A", proxy: "runtime A", users: ["one", "two"]}`,
				baseGroup),
			expectedError: `unknown field \"users\"`,
		},
		{
			name: "scoped-endpoint-expansion-rejected",
			config: mappedSubjectAdmissionConfigWithMapExtra(
				probeURL,
				`  - {name: "runtime A", type: direct}`,
				`        - {tag: "original/A", proxy: "runtime A"}`,
				baseGroup,
				`      endpoints: ["one", "two"]
`),
			expectedError: `unknown field \"endpoints\"`,
		},
	}
	for _, tc := range cases {
		path := s.config(tc.name, tc.config)
		home := filepath.Join(s.root, tc.name+"-home")
		must(os.Mkdir(home, 0700))
		beforeRequests := fixtures.requestCount()
		_, code := s.run(tc.name, "-t", "-d", home, "-f", path)
		requestDelta := fixtures.requestCount() - beforeRequests
		stderr, err := os.ReadFile(filepath.Join(s.root, tc.name+".stderr"))
		must(err)
		stdout, err := os.ReadFile(filepath.Join(s.root, tc.name+".stdout"))
		must(err)
		diagnostics := combinedDiagnostics(stdout, stderr)
		errorMatched := matchesExpectedDiagnostic(stdout, stderr, tc.expectedError)
		record := admissionDiagnosticRecord(code, tc.accept, stdout, stderr, tc.expectedError)
		record["networkRequestDelta"] = requestDelta
		record["networkStarted"] = requestDelta != 0
		s.note(tc.name, record)
		s.require(code != 124 && (code == 0) == tc.accept, "%s admission=%d expected=%v: %s", tc.name, code, tc.accept, diagnostics)
		s.require(errorMatched, "%s refusal did not identify expected contract error %q: %s", tc.name, tc.expectedError, diagnostics)
		s.require(requestDelta == 0, "%s started observer HTTP requests during parse-only admission: delta=%d", tc.name, requestDelta)
	}
}

func (s *suite) selectedCapabilities(name, source string, wantScoped bool) {
	s.require(fileSHA256(s.core) == fileSHA256(source), "selected image hash does not match source %s", source)
	version, code := s.run(name+"-version", "-v")
	s.require(code == 0 && bytes.Contains(version, []byte(s.version)), "same-version selected control failed: %s", version)
	output, code := s.run(name+"-capabilities", "-capabilities")
	s.require(code == 0, "selected capabilities failed: %d", code)
	report, err := fullJSON(output)
	must(err)
	s.require(report["version"] == s.version && report["schemaVersion"] == json.Number("1"), "selected image version/schema mismatch: %v", report)
	known := map[string]bool{
		"mihomet.least-load.native-bounded-burst":    false,
		"mihomet.reality.mldsa65-verify":             false,
		"mihomet.least-load.xray-observatory-finite": false,
		"mihomet.least-load.scoped-subjects":         false,
	}
	entries, ok := report["capabilities"].([]any)
	expectedCount := 3
	if wantScoped {
		expectedCount = 4
	}
	s.require(ok && len(entries) == expectedCount, "selected capability count: %v", report)
	for _, entry := range entries {
		row, ok := entry.(map[string]any)
		s.require(ok, "capability must be an object")
		id, ok := row["id"].(string)
		s.require(ok && known[id] == false && row["revision"] == json.Number("1"), "unknown/duplicate capability row: %v", row)
		known[id] = true
	}
	for id, present := range known {
		if id == "mihomet.least-load.scoped-subjects" && !wantScoped {
			s.require(!present, "legacy control unexpectedly advertises scoped subjects")
		} else {
			s.require(present, "selected capability missing %s", id)
		}
	}
	s.note(name+"-selected-image", record{"sha256": fileSHA256(s.core), "version": s.version, "scopedSubjectsRevision1": wantScoped})
}

func (s *suite) selectedAdmission(name, config string, expectAccept bool) {
	path := s.config(name, config)
	home := filepath.Join(s.root, name+"-home")
	must(os.Mkdir(home, 0700))
	_, code := s.run(name+"-admission", "-t", "-d", home, "-f", path)
	s.require(code != 124 && (code == 0) == expectAccept, "selected parser %s admission=%d expected=%v", name, code, expectAccept)
}

func finalProbeResult(status int, values record) record {
	result := "FAIL"
	if status == 0 {
		result = "PASS"
	}
	values["result"] = result
	values["exitCode"] = status
	return values
}

const stage9FixturePackage = "org.mihomet.corequalification.stage9"

func validateInstalledNativeIdentity(packageName string, uid, euid int, probePath, corePath string, probeMode, coreMode, nativeDirMode os.FileMode, probeWritable, coreWritable, nativeDirWritable bool, actualSHA, expectedSHA string) error {
	if packageName != stage9FixturePackage {
		return fmt.Errorf("unexpected installed-native fixture package %q", packageName)
	}
	if uid < 10000 || euid < 10000 || uid != euid {
		return fmt.Errorf("installed-native requires ordinary uid/euid, got %d/%d", uid, euid)
	}
	probePath, corePath = filepath.Clean(probePath), filepath.Clean(corePath)
	nativeDir := filepath.Dir(corePath)
	if filepath.Dir(probePath) != nativeDir || filepath.Base(probePath) != "libstage9probe.so" {
		return fmt.Errorf("probe/core are not co-located in one native library directory")
	}
	if !strings.HasPrefix(nativeDir, "/data/app/") || !strings.Contains(nativeDir, "/lib/") {
		return fmt.Errorf("native image is outside package-manager installed library path: %s", nativeDir)
	}
	if !probeMode.IsRegular() || !coreMode.IsRegular() || !nativeDirMode.IsDir() {
		return fmt.Errorf("installed probe/core/library directory have unexpected file types")
	}
	if probeMode.Perm()&0111 == 0 || coreMode.Perm()&0111 == 0 {
		return fmt.Errorf("installed probe/core are not executable")
	}
	if probeWritable || coreWritable || nativeDirWritable {
		return fmt.Errorf("installed probe/core/library directory are writable by the fixture uid")
	}
	if actualSHA == "" || expectedSHA == "" || actualSHA != expectedSHA {
		return fmt.Errorf("installed core SHA-256 mismatch")
	}
	return nil
}

func fdTargetDiff(before, after []record) record {
	index := func(rows []record) map[int]string {
		out := make(map[int]string, len(rows))
		for _, row := range rows {
			fd, ok := row["fd"].(int)
			if !ok {
				continue
			}
			target, _ := row["target"].(string)
			out[fd] = target
		}
		return out
	}
	old, current := index(before), index(after)
	var added, removed, changed []record
	for fd, target := range current {
		prior, exists := old[fd]
		if !exists {
			added = append(added, record{"fd": fd, "target": target})
		} else if prior != target {
			changed = append(changed, record{"fd": fd, "before": prior, "after": target})
		}
	}
	for fd, target := range old {
		if _, exists := current[fd]; !exists {
			removed = append(removed, record{"fd": fd, "target": target})
		}
	}
	sort.Slice(added, func(i, j int) bool { return added[i]["fd"].(int) < added[j]["fd"].(int) })
	sort.Slice(removed, func(i, j int) bool { return removed[i]["fd"].(int) < removed[j]["fd"].(int) })
	sort.Slice(changed, func(i, j int) bool { return changed[i]["fd"].(int) < changed[j]["fd"].(int) })
	return record{"added": added, "removed": removed, "changed": changed}
}

// Android attr/current may terminate its label with one NUL. Other bytes are identity.
func procContext(raw []byte) string { return strings.TrimSuffix(string(raw), "\x00") }

func (s *suite) installedNativeGate() {
	s.require(s.mode == "installed-native", "unexpected installed fixture mode: %s", s.mode)
	affinityControl, err := limitOwnTaskAffinity(2)
	must(err)
	s.affinityControl = affinityControl
	probePath, err := os.Executable()
	must(err)
	probePath, err = filepath.EvalSymlinks(probePath)
	must(err)
	corePath, err := filepath.EvalSymlinks(s.core)
	must(err)
	probeInfo, err := os.Stat(probePath)
	must(err)
	coreInfo, err := os.Stat(corePath)
	must(err)
	nativeDirInfo, err := os.Stat(filepath.Dir(corePath))
	must(err)
	coreSHA := fileSHA256(corePath)
	probeWritable, err := pathWritable(probePath)
	must(err)
	coreWritable, err := pathWritable(corePath)
	must(err)
	nativeDirWritable, err := pathWritable(filepath.Dir(corePath))
	must(err)
	if err := validateInstalledNativeIdentity(s.fixturePackage, os.Getuid(), os.Geteuid(), probePath, corePath, probeInfo.Mode(), coreInfo.Mode(), nativeDirInfo.Mode(), probeWritable, coreWritable, nativeDirWritable, coreSHA, s.newHash); err != nil {
		panic(err)
	}
	if filepath.Base(corePath) != "libmihomo-arm64-v8a.so" && filepath.Base(corePath) != "libmihomo-x86_64.so" {
		panic("installed core has unsupported Android ABI filename")
	}
	if err := validateInstalledWorkRoot(s.fixturePackage, s.root); err != nil {
		panic(err)
	}
	s.require(runtime.GOMAXPROCS(0) == 2, "installed probe GOMAXPROCS=%d, want 2", runtime.GOMAXPROCS(0))
	platformAllowsAffinity, ok := affinityControl["platformAllowsRestriction"].(bool)
	s.require(ok, "installed CPU affinity capability result is missing")
	if platformAllowsAffinity {
		s.require(len(cpuIDs(currentAffinity())) <= 2, "installed probe CPU affinity exceeds two CPUs after restriction: %s", currentAffinity())
	}
	if err := warmupInstalledNetworkPoller(); err != nil {
		panic(err)
	}
	resourcesBefore, err := installedProcessEvidence()
	must(err)
	fdPhaseBaseline := resourcesBefore["fdTargets"].([]record)
	s.cli()
	s.mappingAdmissions()
	s.noteInstalledPhaseFD("installed-native-cli-resource-audit", &fdPhaseBaseline)
	s.runtime()
	s.noteInstalledPhaseFD("installed-native-basic-burst-resource-audit", &fdPhaseBaseline)
	s.semanticRuntime()
	s.noteInstalledPhaseFD("installed-native-semantic-resource-audit", &fdPhaseBaseline)
	http.DefaultTransport.(*http.Transport).CloseIdleConnections()
	if platformAllowsAffinity {
		finalAffinityControl, affinityErr := limitOwnTaskAffinity(2)
		must(affinityErr)
		finalAllowed, ok := finalAffinityControl["platformAllowsRestriction"].(bool)
		s.require(ok && finalAllowed, "CPU affinity restriction stopped being available during the fixture")
		s.affinityControl["finalVerification"] = finalAffinityControl
	}
	resourcesAfter, err := installedProcessEvidence()
	must(err)
	fdDiff := fdTargetDiff(resourcesBefore["fdTargets"].([]record), resourcesAfter["fdTargets"].([]record))
	s.note("installed-native-resource-audit", record{"resourcesBefore": resourcesBefore, "resourcesAfter": resourcesAfter, "fdTargetDiff": fdDiff})
	s.require(resourcesAfter["childPids"] == "", "owned child processes remain after fixture: %v", resourcesAfter["childPids"])
	s.require(resourcesAfter["pid"] == resourcesBefore["pid"] && resourcesAfter["startTicks"] == resourcesBefore["startTicks"], "probe PID/startticks changed during fixture")
	s.require(reflect.DeepEqual(resourcesBefore["fdTargets"], resourcesAfter["fdTargets"]), "fixture changed owned FD target set after network poller warmup")
	if platformAllowsAffinity {
		s.require(len(cpuIDs(resourcesAfter["cpuAffinityAllowedList"].(string))) <= 2, "installed probe CPU affinity exceeds two CPUs after fixture: %s", resourcesAfter["cpuAffinityAllowedList"])
		s.require(allTaskAffinitiesWithin(resourcesBefore["taskAffinities"].([]record), cpuIDs(affinityControl["requestedCpuList"].(string))), "an installed probe task escaped the two-CPU affinity before the fixture: %v", resourcesBefore["taskAffinities"])
		s.require(allTaskAffinitiesWithin(resourcesAfter["taskAffinities"].([]record), cpuIDs(affinityControl["requestedCpuList"].(string))), "an installed probe task escaped the two-CPU affinity: %v", resourcesAfter["taskAffinities"])
	}
	s.require(resourcesAfter["cpuAffinityAllowedList"] != "unavailable" && resourcesAfter["gomaxprocs"] == 2, "process CPU resource evidence unavailable or GOMAXPROCS was not capped: %v", resourcesAfter)
	if err := validateInstalledNativeIdentity(s.fixturePackage, os.Getuid(), os.Geteuid(), probePath, corePath, probeInfo.Mode(), coreInfo.Mode(), nativeDirInfo.Mode(), probeWritable, coreWritable, nativeDirWritable, fileSHA256(corePath), s.newHash); err != nil {
		panic(err)
	}
	s.note("installed-native-synthetic-pass", record{"mode": s.mode, "fixturePackage": s.fixturePackage, "uid": os.Getuid(), "effectiveUID": os.Geteuid(), "probePath": probePath, "probeMode": probeInfo.Mode().String(), "probeWritable": probeWritable, "nativeLibraryDir": filepath.Dir(corePath), "nativeLibraryDirMode": nativeDirInfo.Mode().String(), "nativeLibraryDirWritable": nativeDirWritable, "coreMode": coreInfo.Mode().String(), "coreWritable": coreWritable, "coreSha256": fileSHA256(corePath), "scopedCostFallbackTCPUDP": true, "boundedCleanup": true, "affinityControl": s.affinityControl, "resourcesBefore": resourcesBefore, "resourcesAfter": resourcesAfter, "standaloneOnly": true})
}

func (s *suite) noteInstalledPhaseFD(name string, previous *[]record) {
	current, err := processFDTargets()
	must(err)
	s.note(name, record{"openFDCount": len(current), "fdTargets": current, "fdTargetDiff": fdTargetDiff(*previous, current)})
	*previous = current
}

func validateInstalledWorkRoot(packageName, workRoot string) error {
	if packageName != stage9FixturePackage {
		return fmt.Errorf("unexpected fixture package for work directory")
	}
	clean := filepath.Clean(workRoot)
	if !strings.HasSuffix(clean, filepath.Join(packageName, "files", "stage9-work")) || (!strings.HasPrefix(clean, "/data/user/") && !strings.HasPrefix(clean, "/data/user_de/")) {
		return fmt.Errorf("synthetic evidence root is outside fixture-owned private files: %s", clean)
	}
	return nil
}

func currentAffinity() string {
	status, err := os.ReadFile("/proc/self/status")
	if err != nil {
		panic(fmt.Errorf("read current CPU affinity: %w", err))
	}
	for _, line := range strings.Split(string(status), "\n") {
		if strings.HasPrefix(line, "Cpus_allowed_list:") {
			return strings.TrimSpace(strings.TrimPrefix(line, "Cpus_allowed_list:"))
		}
	}
	panic("current CPU affinity is unavailable")
}

func warmupInstalledNetworkPoller() error {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return fmt.Errorf("warm up installed TCP poller: %w", err)
	}
	conn, err := net.DialTimeout("tcp", listener.Addr().String(), 2*time.Second)
	if err != nil {
		listener.Close()
		return fmt.Errorf("warm up installed TCP dialer: %w", err)
	}
	accepted, err := listener.Accept()
	if err != nil {
		conn.Close()
		listener.Close()
		return fmt.Errorf("warm up installed TCP acceptor: %w", err)
	}
	_ = conn.Close()
	_ = accepted.Close()
	_ = listener.Close()
	packet, err := net.ListenUDP("udp", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		return fmt.Errorf("warm up installed UDP poller: %w", err)
	}
	defer packet.Close()
	if _, err = packet.WriteToUDP([]byte("stage9-poller-warmup"), packet.LocalAddr().(*net.UDPAddr)); err != nil {
		return fmt.Errorf("warm up installed UDP writer: %w", err)
	}
	_ = packet.SetReadDeadline(time.Now().Add(2 * time.Second))
	buf := make([]byte, 64)
	if _, _, err = packet.ReadFromUDP(buf); err != nil {
		return fmt.Errorf("warm up installed UDP reader: %w", err)
	}
	return nil
}

func pathWritable(path string) (bool, error) {
	err := syscall.Access(path, 0x2) // POSIX W_OK; access() uses this app's real UID.
	if err == nil {
		return true, nil
	}
	if errors.Is(err, syscall.EACCES) || errors.Is(err, syscall.EPERM) || errors.Is(err, syscall.EROFS) {
		return false, nil
	}
	return false, fmt.Errorf("check effective write access for %s: %w", path, err)
}

func processFDTargets() ([]record, error) {
	fdEntries, err := os.ReadDir("/proc/self/fd")
	if err != nil {
		return nil, fmt.Errorf("read own fd table: %w", err)
	}
	fdTargets := make([]record, 0, len(fdEntries))
	for _, entry := range fdEntries {
		fd, parseErr := strconv.Atoi(entry.Name())
		if parseErr != nil {
			continue
		}
		target, readErr := os.Readlink(filepath.Join("/proc/self/fd", entry.Name()))
		if errors.Is(readErr, os.ErrNotExist) {
			continue
		} // the directory descriptor used by ReadDir has already closed.
		if readErr != nil {
			return nil, fmt.Errorf("read own fd target %s: %w", entry.Name(), readErr)
		}
		fdTargets = append(fdTargets, record{"fd": fd, "target": target})
	}
	sort.Slice(fdTargets, func(i, j int) bool { return fdTargets[i]["fd"].(int) < fdTargets[j]["fd"].(int) })
	return fdTargets, nil
}

func installedProcessEvidence() (record, error) {
	fdTargets, err := processFDTargets()
	if err != nil {
		return nil, err
	}
	taskEntries, err := os.ReadDir("/proc/self/task")
	if err != nil {
		return nil, fmt.Errorf("read own task table: %w", err)
	}
	childSet := map[string]bool{}
	taskCount := 0
	taskAffinities := make([]record, 0, len(taskEntries))
	for _, task := range taskEntries {
		if !task.IsDir() {
			continue
		}
		taskCount++
		tid, parseErr := strconv.Atoi(task.Name())
		if parseErr == nil && tid > 0 {
			spec, affinityErr := taskAffinityList(tid)
			if errors.Is(affinityErr, os.ErrNotExist) {
				affinityErr = nil
			} else if affinityErr == nil {
				taskAffinities = append(taskAffinities, record{"tid": tid, "allowedList": spec, "allowedCpus": cpuIDs(spec)})
			}
			if affinityErr != nil {
				return nil, fmt.Errorf("read CPU affinity for own task %d: %w", tid, affinityErr)
			}
		}
		childrenPath := filepath.Join("/proc/self/task", task.Name(), "children")
		children, readErr := os.ReadFile(childrenPath)
		if errors.Is(readErr, os.ErrNotExist) {
			continue
		}
		if readErr != nil {
			return nil, fmt.Errorf("read own task child table %s: %w", task.Name(), readErr)
		}
		for _, childPID := range strings.Fields(string(children)) {
			childSet[childPID] = true
		}
	}
	childPIDs := make([]string, 0, len(childSet))
	for childPID := range childSet {
		childPIDs = append(childPIDs, childPID)
	}
	sort.Strings(childPIDs)
	affinity := "unavailable"
	status, statusErr := os.ReadFile("/proc/self/status")
	if statusErr == nil {
		for _, line := range strings.Split(string(status), "\n") {
			if strings.HasPrefix(line, "Cpus_allowed_list:") {
				affinity = strings.TrimSpace(strings.TrimPrefix(line, "Cpus_allowed_list:"))
				break
			}
		}
	}
	contextBytes, contextErr := os.ReadFile("/proc/self/attr/current")
	if contextErr != nil {
		return nil, fmt.Errorf("read own SELinux context: %w", contextErr)
	}
	statBytes, statErr := os.ReadFile("/proc/self/stat")
	if statErr != nil {
		return nil, fmt.Errorf("read own process start ticks: %w", statErr)
	}
	_, _, startTicks, statErr := parseProcessStat(string(statBytes))
	if statErr != nil {
		return nil, fmt.Errorf("parse own process start ticks: %w", statErr)
	}
	const expectedMemoryLimit = int64(512 * 1024 * 1024)
	actualMemoryLimit := debug.SetMemoryLimit(expectedMemoryLimit)
	debug.SetMemoryLimit(actualMemoryLimit)
	if actualMemoryLimit != expectedMemoryLimit {
		return nil, fmt.Errorf("actual Go memory limit %d, expected %d", actualMemoryLimit, expectedMemoryLimit)
	}
	return record{"pid": os.Getpid(), "parentPID": os.Getppid(), "startTicks": startTicks, "uid": os.Getuid(), "effectiveUID": os.Geteuid(), "selinuxContext": procContext(contextBytes), "openFDCount": len(fdTargets), "fdTargets": fdTargets, "childPids": strings.Join(childPIDs, " "), "taskCount": taskCount, "taskAffinities": taskAffinities, "cpuAffinityAllowedList": affinity, "gomaxprocs": runtime.GOMAXPROCS(0), "gomemlimitBytes": actualMemoryLimit, "numCPUVisible": runtime.NumCPU(), "statusReadError": errorString(statusErr)}, nil
}

func parseProcessStat(text string) (pid, ppid int, startTicks uint64, err error) {
	open := strings.IndexByte(text, '(')
	close := strings.LastIndexByte(text, ')')
	if open <= 0 || close <= open {
		return 0, 0, 0, fmt.Errorf("malformed /proc stat")
	}
	pid64, parseErr := strconv.Atoi(strings.TrimSpace(text[:open]))
	if parseErr != nil {
		return 0, 0, 0, parseErr
	}
	fields := strings.Fields(text[close+1:])
	if len(fields) <= 19 {
		return 0, 0, 0, fmt.Errorf("short /proc stat")
	}
	ppid64, parseErr := strconv.Atoi(fields[1])
	if parseErr != nil {
		return 0, 0, 0, parseErr
	}
	ticks, parseErr := strconv.ParseUint(fields[19], 10, 64)
	if parseErr != nil {
		return 0, 0, 0, parseErr
	}
	return pid64, ppid64, ticks, nil
}

func processStatusIdentity(text string) (uid, euid int, affinity string, err error) {
	for _, line := range strings.Split(text, "\n") {
		if strings.HasPrefix(line, "Uid:") {
			fields := strings.Fields(strings.TrimPrefix(line, "Uid:"))
			if len(fields) < 2 {
				return 0, 0, "", fmt.Errorf("short process Uid status")
			}
			uidValue, parseErr := strconv.Atoi(fields[0])
			if parseErr != nil {
				return 0, 0, "", parseErr
			}
			euidValue, parseErr := strconv.Atoi(fields[1])
			if parseErr != nil {
				return 0, 0, "", parseErr
			}
			uid, euid = uidValue, euidValue
		}
		if strings.HasPrefix(line, "Cpus_allowed_list:") {
			affinity = strings.TrimSpace(strings.TrimPrefix(line, "Cpus_allowed_list:"))
		}
	}
	if uid == 0 && euid == 0 {
		return 0, 0, "", fmt.Errorf("process UID status missing")
	}
	if affinity == "" {
		return 0, 0, "", fmt.Errorf("process CPU affinity missing")
	}
	return uid, euid, affinity, nil
}

func cpuIDs(spec string) []int {
	ids := []int{}
	for _, group := range strings.Split(spec, ",") {
		parts := strings.SplitN(group, "-", 2)
		low, err := strconv.Atoi(parts[0])
		if err != nil || low < 0 {
			return []int{}
		}
		high := low
		if len(parts) == 2 {
			high, err = strconv.Atoi(parts[1])
			if err != nil || high < low || high-low > 4096 {
				return []int{}
			}
		}
		for id := low; id <= high; id++ {
			ids = append(ids, id)
		}
	}
	sort.Ints(ids)
	return ids
}

func selectAffinityCPUs(spec string, limit int) ([]int, error) {
	if limit <= 0 {
		return nil, fmt.Errorf("CPU affinity limit must be positive")
	}
	ids := cpuIDs(spec)
	if len(ids) == 0 {
		return nil, fmt.Errorf("allowed CPU list is empty or malformed: %q", spec)
	}
	if len(ids) > limit {
		ids = ids[:limit]
	}
	return ids, nil
}

func cpuSetMask(ids []int) ([]byte, error) {
	// Android arm64/x86_64 expose far fewer than 1024 logical CPUs. Match the
	// fixed cpu_set_t size used by bionic and reject values outside that ABI.
	const maskSize = 128
	mask := make([]byte, maskSize)
	if len(ids) == 0 {
		return nil, fmt.Errorf("CPU affinity mask cannot be empty")
	}
	for _, id := range ids {
		if id < 0 || id >= maskSize*8 {
			return nil, fmt.Errorf("CPU id %d is outside cpu_set_t", id)
		}
		mask[id/8] |= byte(1 << uint(id%8))
	}
	return mask, nil
}

func setThreadAffinity(tid int, ids []int) error {
	if tid <= 0 {
		return fmt.Errorf("invalid owned task id %d", tid)
	}
	mask, err := cpuSetMask(ids)
	if err != nil {
		return err
	}
	_, _, errno := syscall.RawSyscall6(syscall.SYS_SCHED_SETAFFINITY, uintptr(tid), uintptr(len(mask)), uintptr(unsafe.Pointer(&mask[0])), 0, 0, 0)
	runtime.KeepAlive(mask)
	if errno != 0 {
		return errno
	}
	return nil
}

func startWithThreadAffinity(cmd *exec.Cmd, cpuList string) error {
	ids, err := selectAffinityCPUs(cpuList, 2)
	if err != nil {
		return err
	}
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if err := setThreadAffinity(syscall.Gettid(), ids); err != nil {
		return fmt.Errorf("restrict command-launch thread to %s: %w", cpuList, err)
	}
	return cmd.Start()
}

func ownTaskIDs() ([]int, error) {
	entries, err := os.ReadDir("/proc/self/task")
	if err != nil {
		return nil, fmt.Errorf("read own task IDs: %w", err)
	}
	ids := make([]int, 0, len(entries))
	for _, entry := range entries {
		if !entry.IsDir() {
			continue
		}
		id, parseErr := strconv.Atoi(entry.Name())
		if parseErr != nil || id <= 0 {
			continue
		}
		ids = append(ids, id)
	}
	sort.Ints(ids)
	return ids, nil
}

func taskAffinityList(tid int) (string, error) {
	status, err := os.ReadFile(filepath.Join("/proc/self/task", strconv.Itoa(tid), "status"))
	if err != nil {
		return "", err
	}
	for _, line := range strings.Split(string(status), "\n") {
		if strings.HasPrefix(line, "Cpus_allowed_list:") {
			value := strings.TrimSpace(strings.TrimPrefix(line, "Cpus_allowed_list:"))
			if value == "" || len(cpuIDs(value)) == 0 {
				return "", fmt.Errorf("task %d has invalid CPU affinity %q", tid, value)
			}
			return value, nil
		}
	}
	return "", fmt.Errorf("task %d has no Cpus_allowed_list", tid)
}

func affinitySubset(actual, allowed []int) bool {
	if len(actual) == 0 || len(allowed) == 0 {
		return false
	}
	set := make(map[int]bool, len(allowed))
	for _, id := range allowed {
		set[id] = true
	}
	for _, id := range actual {
		if !set[id] {
			return false
		}
	}
	return true
}

func taskAffinitySnapshot() ([]record, error) {
	return processTaskAffinitySnapshot(os.Getpid())
}

func processTaskAffinitySnapshot(pid int) ([]record, error) {
	if pid <= 0 {
		return nil, fmt.Errorf("invalid process id %d", pid)
	}
	root := filepath.Join("/proc", strconv.Itoa(pid), "task")
	entries, err := os.ReadDir(root)
	if err != nil {
		return nil, fmt.Errorf("read task IDs for process %d: %w", pid, err)
	}
	rows := make([]record, 0, len(entries))
	for _, entry := range entries {
		if !entry.IsDir() {
			continue
		}
		tid, parseErr := strconv.Atoi(entry.Name())
		if parseErr != nil || tid <= 0 {
			continue
		}
		status, readErr := os.ReadFile(filepath.Join(root, entry.Name(), "status"))
		if errors.Is(readErr, os.ErrNotExist) {
			continue
		}
		if readErr != nil {
			return nil, fmt.Errorf("read CPU affinity for process %d task %d: %w", pid, tid, readErr)
		}
		var spec string
		for _, line := range strings.Split(string(status), "\n") {
			if strings.HasPrefix(line, "Cpus_allowed_list:") {
				spec = strings.TrimSpace(strings.TrimPrefix(line, "Cpus_allowed_list:"))
				break
			}
		}
		if spec == "" || len(cpuIDs(spec)) == 0 {
			return nil, fmt.Errorf("process %d task %d has invalid CPU affinity %q", pid, tid, spec)
		}
		rows = append(rows, record{"tid": tid, "allowedList": spec, "allowedCpus": cpuIDs(spec)})
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i]["tid"].(int) < rows[j]["tid"].(int) })
	return rows, nil
}

func allTaskAffinitiesWithin(rows []record, allowed []int) bool {
	if len(rows) == 0 {
		return false
	}
	for _, row := range rows {
		actual, ok := row["allowedCpus"].([]int)
		if !ok || !affinitySubset(actual, allowed) {
			return false
		}
	}
	return true
}

func limitOwnTaskAffinity(limit int) (record, error) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	original := currentAffinity()
	requested, err := selectAffinityCPUs(original, limit)
	if err != nil {
		return nil, err
	}
	requestedList := make([]string, len(requested))
	for i, id := range requested {
		requestedList[i] = strconv.Itoa(id)
	}
	requestedSpec := strings.Join(requestedList, ",")
	initial, err := taskAffinitySnapshot()
	if err != nil {
		return nil, err
	}
	needsRestriction := false
	for _, row := range initial {
		if !affinitySubset(row["allowedCpus"].([]int), requested) {
			needsRestriction = true
			break
		}
	}
	applied := false
	if needsRestriction {
		first := syscall.Gettid()
		found := false
		for _, row := range initial {
			if row["tid"] == first && !affinitySubset(row["allowedCpus"].([]int), requested) {
				found = true
				break
			}
		}
		if !found {
			first = 0
			for _, row := range initial {
				if !affinitySubset(row["allowedCpus"].([]int), requested) {
					first = row["tid"].(int)
					break
				}
			}
		}
		if first <= 0 {
			return nil, fmt.Errorf("no own task selected for CPU affinity restriction")
		}
		if setErr := setThreadAffinity(first, requested); setErr != nil {
			if errors.Is(setErr, syscall.EPERM) || errors.Is(setErr, syscall.EACCES) {
				return record{"platformAllowsRestriction": false, "applied": false, "originalAllowedList": original, "requestedCpuList": requestedSpec, "observedTaskAffinities": initial, "restrictionError": setErr.Error()}, nil
			}
			return nil, fmt.Errorf("restrict first owned task %d to %s: %w", first, requestedSpec, setErr)
		}
		applied = true
	}
	for pass := 0; pass < 4; pass++ {
		tids, readErr := ownTaskIDs()
		if readErr != nil {
			return nil, readErr
		}
		for _, tid := range tids {
			spec, affinityErr := taskAffinityList(tid)
			if errors.Is(affinityErr, os.ErrNotExist) {
				continue
			}
			if affinityErr != nil {
				return nil, affinityErr
			}
			if affinitySubset(cpuIDs(spec), requested) {
				continue
			}
			if setErr := setThreadAffinity(tid, requested); setErr != nil {
				if errors.Is(setErr, syscall.ESRCH) {
					continue
				}
				return nil, fmt.Errorf("restrict owned task %d to %s: %w", tid, requestedSpec, setErr)
			}
			applied = true
		}
		rows, snapshotErr := taskAffinitySnapshot()
		if snapshotErr != nil {
			return nil, snapshotErr
		}
		if allTaskAffinitiesWithin(rows, requested) {
			return record{"platformAllowsRestriction": true, "applied": applied, "originalAllowedList": original, "requestedCpuList": requestedSpec, "observedTaskAffinities": rows}, nil
		}
	}
	return nil, fmt.Errorf("own task CPU affinities did not stabilize within %d passes", 4)
}

func errorString(err error) string {
	if err == nil {
		return ""
	}
	return err.Error()
}

func (s *suite) selectedGate() {
	s.require(fileSHA256(s.newImage) == s.newHash, "new stage8 image hash mismatch")
	s.require(fileSHA256(s.legacyImage) == s.legacyHash, "legacy control image hash mismatch")
	s.require(fileSHA256(s.core) == s.newHash, "selected path must begin with new image")
	newImage, err := os.Stat(s.newImage)
	must(err)
	selected, err := os.Stat(s.core)
	must(err)
	s.require(newImage.Size() > 0 && selected.Mode().IsRegular(), "bad selected/new image type")

	sequences := []struct {
		name   string
		images []struct {
			path       string
			newImage   bool
			mappingOK  bool
			legacyOkay bool
		}
	}{
		{name: "old-new-old", images: []struct {
			path       string
			newImage   bool
			mappingOK  bool
			legacyOkay bool
		}{{s.legacyImage, false, false, true}, {s.newImage, true, true, true}, {s.legacyImage, false, false, true}}},
		{name: "new-old-new", images: []struct {
			path       string
			newImage   bool
			mappingOK  bool
			legacyOkay bool
		}{{s.newImage, true, true, true}, {s.legacyImage, false, false, true}, {s.newImage, true, true, true}}},
	}
	for _, sequence := range sequences {
		for index, image := range sequence.images {
			installSelectedImage(image.path, s.core)
			rowName := fmt.Sprintf("selected-%s-%d", sequence.name, index)
			s.selectedCapabilities(rowName, image.path, image.newImage)
			s.selectedAdmission(rowName+"-mapped", s.mappingAdmissionConfig("scope/東京", "both"), image.mappingOK)
			s.selectedAdmission(rowName+"-legacy", base+"required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: 1}]\n", true)
		}
	}
	// The latest selected image in the new→old→new control is new. Refuse any
	// cache keyed only by the path/version and explicitly exercise strict shape
	// and revision refusals on that exact selected path.
	s.require(fileSHA256(s.core) == s.newHash, "selected path did not finish on new stage8 bytes")
	negative := []struct {
		name string
		text string
	}{
		{"new-unknown-requirement", base + "required-capabilities: [{id: fixture.unavailable, revision: 1}]\n"},
		{"new-future-scoped-revision", base + "required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 2}]\n"},
		{"new-duplicate-requirement", base + "required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 1}, {id: mihomet.least-load.scoped-subjects, revision: 1}]\n"},
		{"new-requirement-schema", base + "required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 1, schemaVersion: 2}]\n"},
	}
	for _, row := range negative {
		path := s.config(row.name, row.text)
		home := filepath.Join(s.root, row.name+"-home")
		must(os.Mkdir(home, 0700))
		_, code := s.run(row.name, "-t", "-d", home, "-f", path)
		s.require(code != 0 && code != 124, "new strict parser accepted %s", row.name)
	}
	s.mappingAdmissions()
	s.note("selected-capability-admission", record{"samePath": true, "sameVersion": s.version, "oldNewOld": []bool{false, true, false}, "newOldNew": []bool{true, false, true}, "mappedRequiresFiniteAndScoped": true})
}

func (s *suite) mappingAdmissions() {
	// subject-map must opt in to both exact capabilities; either one alone is
	// insufficient. Standalone scoped capability without a mapping is positive.
	s.selectedAdmission("mapping-missing-scoped", s.mappingAdmissionConfig("scope/東京", "finite-only"), false)
	s.selectedAdmission("mapping-missing-finite", s.mappingAdmissionConfig("scope/東京", "scoped-only"), false)
	s.selectedAdmission("mapping-requires-optin", s.mappingAdmissionConfig("scope/東京", "none"), false)
	s.selectedAdmission("scoped-only-no-mapping", base+"required-capabilities: [{id: mihomet.least-load.scoped-subjects, revision: 1}]\n", true)
	s.scopedSubjectAdmissionCases()

}

func (s *suite) semanticConfig(f *fixtures, socks, controller int, route, probeURL string) string {
	return fmt.Sprintf(`mode: rule
allow-lan: false
bind-address: 127.0.0.1
log-level: debug
socks-port: %d
external-controller: 127.0.0.1:%d
secret: %s
profile: {store-selected: false, store-fake-ip: false}
dns: {enable: false}
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
  - {id: mihomet.least-load.scoped-subjects, revision: 1}
proxies:
  - {name: "display primary Ω (2)", type: socks5, server: 127.0.0.1, port: %d, udp: true}
  - {name: "display equal Ω", type: socks5, server: 127.0.0.1, port: %d, udp: true}
  - {name: "display cost x9", type: socks5, server: 127.0.0.1, port: %d, udp: true}
  - {name: "observer only 東京", type: socks5, server: 127.0.0.1, port: %d, udp: true}
  - {name: "scope β runtime", type: socks5, server: 127.0.0.1, port: %d, udp: true}
  - {name: "explicit fallback Ω", type: socks5, server: 127.0.0.1, port: %d, udp: true}
xray-observatories:
  scope-a:
    mode: basic
    probe-url: %q
    probe-interval: 1s
    enable-concurrency: true
    subject-selector: ["original/", "observer/"]
    max-nodes: 4
    subject-map:
      scope: "explicit/source α"
      entries:
        - {tag: "original/cheap x0,東京", proxy: "display primary Ω (2)"}
        - {tag: "original/equal x0,東京", proxy: "display equal Ω"}
        - {tag: "original/cost x9", proxy: "display cost x9"}
        - {tag: "observer/only", proxy: "observer only 東京"}
  scope-b:
    mode: basic
    probe-url: %q
    probe-interval: 1s
    enable-concurrency: true
    subject-selector: ["original/"]
    max-nodes: 1
    subject-map:
      scope: "explicit/source β"
      entries:
        - {tag: "original/cheap x0,東京", proxy: "scope β runtime"}
proxy-groups:
  - name: semantic-scope-a
    type: load-balance
    strategy: least-load
    fallback: "explicit fallback Ω"
    least-load:
      observatory: scope-a
      selector: ["original/"]
      costs:
        - {match: "x0", regexp: true, value: 0}
        - {match: "x[0-9]+", regexp: true, value: 99}
      baselines: [1ns]
      expected: 2
  - name: semantic-scope-b
    type: load-balance
    strategy: least-load
    fallback: "explicit fallback Ω"
    least-load:
      observatory: scope-b
      selector: ["original/"]
      costs: [{match: "x0", regexp: true, value: 0}]
      baselines: [1ns]
      expected: 1
rules: ['MATCH,%s']
`, socks, controller, controllerSecret, f.primary, f.primary, f.alternate,
		f.observerOnly, f.alternate, f.backup, probeURL, probeURL, route)
}

func (s *suite) semanticReplacementConfig(f *fixtures, socks, controller, targetPort int, tag string) string {
	return fmt.Sprintf(`mode: rule
allow-lan: false
bind-address: 127.0.0.1
log-level: debug
socks-port: %d
external-controller: 127.0.0.1:%d
secret: %s
profile: {store-selected: false, store-fake-ip: false}
dns: {enable: false}
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
  - {id: mihomet.least-load.scoped-subjects, revision: 1}
proxies:
  - {name: "stable runtime Ω", type: socks5, server: 127.0.0.1, port: %d, udp: true}
  - {name: "explicit fallback", type: socks5, server: 127.0.0.1, port: %d, udp: true}
xray-observatories:
  mapped:
    mode: basic
    probe-url: "http://127.0.0.1:%d/body"
    probe-interval: 1s
    enable-concurrency: true
    subject-selector: ["original/"]
    max-nodes: 1
    subject-map:
      scope: "refresh scope/東京"
      entries: [{tag: %q, proxy: "stable runtime Ω"}]
proxy-groups:
  - name: refresh-group
    type: load-balance
    strategy: least-load
    fallback: "explicit fallback"
    least-load: {observatory: mapped, selector: ["original/"]}
rules: ['MATCH,refresh-group']
`, socks, controller, controllerSecret, targetPort, f.backup, f.http, tag)
}

func (s *suite) semanticReplacementRuntime(f *fixtures) {
	socks, controller := freePort(), freePort()
	oldText := s.semanticReplacementConfig(f, socks, controller, f.primary, "original/selected")
	parsePath := s.config("semantic-replacement-initial-parse", oldText)
	_, code := s.run("semantic-replacement-initial-parse", "-t", "-d", filepath.Join(s.root, "semantic-replacement-parse-home"), "-f", parsePath)
	s.require(code == 0, "initial same-name replacement config rejected")

	primaryMeasurementBefore := f.hits("primary", "tcp", f.http)
	c := s.start("semantic-same-name-replacement", oldText, nil)
	defer func() {
		if !c.stopped {
			s.stop("semantic-same-name-replacement", c)
			c.cancel()
		}
	}()
	s.ready(controller)
	s.auth(controller)
	s.waitRelayIncrease("primary", f.http, primaryMeasurementBefore, 12*time.Second, "semantic-old-identity-measurement")
	s.semanticTraffic("semantic-old-identity", f, socks, "primary", nil)

	// A rejected capability update must leave the old mapped adapter live.
	badText := strings.Replace(oldText, "id: mihomet.least-load.scoped-subjects, revision: 1", "id: mihomet.least-load.scoped-subjects, revision: 2", 1)
	badPath := s.config(filepath.Join("semantic-same-name-replacement-home", "bad-capability-update"), badText)
	body, err := json.Marshal(map[string]string{"path": badPath})
	must(err)
	status, rejected, err := httpRequest(controller, "PUT", "/configs", "Bearer "+controllerSecret, body)
	must(err)
	var rejection map[string]any
	if status == 400 {
		rejection, err = fullJSON(rejected)
		must(err)
	}
	s.require(status == 400 && strings.Contains(fmt.Sprint(rejection["message"]), "unsupported contract revision"), "semantic capability refusal: status=%d body=%s", status, rejected)
	s.semanticTraffic("semantic-old-route-survives-refusal", f, socks, "primary", nil)
	s.note("semantic-same-name-rejected-update", record{"status": status, "response": rejection, "oldRouteStillCarriesTCPUDP": true})

	// Keep the runtime name while replacing its outbound endpoint and its
	// original semantic tag. The new stream must probe/use the new endpoint;
	// after valid reload, the old stream must stop producing HTTP probes.
	newText := s.semanticReplacementConfig(f, socks, controller, f.replacement, "original/replacement")
	newPath := s.config(filepath.Join("semantic-same-name-replacement-home", "valid-replacement-update"), newText)
	body, err = json.Marshal(map[string]string{"path": newPath})
	must(err)
	oldProbeAtReload := f.hits("primary", "tcp", f.http)
	status, accepted, err := httpRequest(controller, "PUT", "/configs", "Bearer "+controllerSecret, body)
	must(err)
	s.require(status == 204, "semantic valid replacement reload: %d %s", status, accepted)
	replacementProbeBefore := f.hits("replacement", "tcp", f.http)
	s.waitRelayIncrease("replacement", f.http, replacementProbeBefore, 12*time.Second, "semantic-new-identity-measurement")
	s.semanticTraffic("semantic-new-identity", f, socks, "replacement", nil)
	primaryAfterReload := f.hits("primary", "tcp", f.http)
	time.Sleep(1200 * time.Millisecond)
	s.require(f.hits("primary", "tcp", f.http) == primaryAfterReload, "retired semantic identity continued probing old endpoint after valid reload")
	s.require(primaryAfterReload >= oldProbeAtReload, "old endpoint counter regressed")
	s.note("semantic-same-name-replacement", record{"reloadStatus": status, "runtimeNamePreserved": "stable runtime Ω", "oldTargetPort": f.primary, "newTargetPort": f.replacement, "oldSemanticTag": "original/selected", "newSemanticTag": "original/replacement", "newEndpointProbeObserved": true, "applicationTCPUDPOnReplacement": true, "retiredOldEndpointProbeDeltaAfterReload": 0})

	// Removing the observer through a valid reload must retire the last lease.
	// A legacy replacement removes the observer and its group together.
	xrayStart := strings.Index(newText, "xray-observatories:\n")
	rulesStart := strings.Index(newText, "rules: ['MATCH,refresh-group']")
	s.require(xrayStart >= 0 && rulesStart > xrayStart, "could not locate semantic observer/group config sections")
	noObserver := newText[:xrayStart] + newText[rulesStart:]
	noObserver = strings.Replace(noObserver, "rules: ['MATCH,refresh-group']", "rules: ['MATCH,DIRECT']", 1)
	removePath := s.config(filepath.Join("semantic-same-name-replacement-home", "remove-observer-update"), noObserver)
	body, err = json.Marshal(map[string]string{"path": removePath})
	must(err)
	status, accepted, err = httpRequest(controller, "PUT", "/configs", "Bearer "+controllerSecret, body)
	must(err)
	s.require(status == 204, "semantic observer removal reload: %d %s", status, accepted)
	replacementAtRemoval := f.hits("replacement", "tcp", f.http)
	time.Sleep(1200 * time.Millisecond)
	s.require(f.hits("replacement", "tcp", f.http) == replacementAtRemoval, "semantic observer probed after last lease removal")
	s.note("semantic-observer-removed", record{"reloadStatus": status, "replacementProbeDeltaAfterRemoval": 0, "lastLeaseRetired": true})
}

func (s *suite) semanticDirectRejectRuntime(f *fixtures) {
	socks, controller := freePort(), freePort()
	text := fmt.Sprintf(`mode: rule
allow-lan: false
bind-address: 127.0.0.1
log-level: debug
socks-port: %d
external-controller: 127.0.0.1:%d
secret: %s
profile: {store-selected: false, store-fake-ip: false}
dns: {enable: false}
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
  - {id: mihomet.least-load.scoped-subjects, revision: 1}
proxies:
  - {name: "named direct A", type: direct}
  - {name: "named direct B", type: direct}
  - {name: "named reject", type: reject}
  - {name: "controlled fallback", type: socks5, server: 127.0.0.1, port: %d, udp: true}
xray-observatories:
  named:
    mode: basic
    probe-url: "http://127.0.0.1:%d/body"
    probe-interval: 1h
    enable-concurrency: true
    subject-selector: ["original/"]
    max-nodes: 3
    subject-map:
      scope: "named/targets"
      entries:
        - {tag: "original/direct-A", proxy: "named direct A"}
        - {tag: "original/direct-B", proxy: "named direct B"}
        - {tag: "original/reject", proxy: "named reject"}
proxy-groups:
  - name: direct-reject-group
    type: load-balance
    strategy: least-load
    fallback: "controlled fallback"
    least-load: {observatory: named, selector: ["original/"], expected: 1}
rules: ['MATCH,direct-reject-group']
`, socks, controller, controllerSecret, f.backup, f.http)
	parse := s.config("semantic-direct-reject-parse", text)
	_, code := s.run("semantic-direct-reject-parse", "-t", "-d", filepath.Join(s.root, "semantic-direct-reject-parse-home"), "-f", parse)
	s.require(code == 0, "actual DIRECT/REJECT subject-map config rejected")
	beforeRequests := f.requestCount()
	c := s.start("semantic-direct-reject-runtime", text, nil)
	defer func() {
		if !c.stopped {
			s.stop("semantic-direct-reject-runtime", c)
			c.cancel()
		}
	}()
	s.ready(controller)
	s.auth(controller)
	deadline := time.Now().Add(12 * time.Second)
	for f.requestCount() < beforeRequests+2 && time.Now().Before(deadline) {
		time.Sleep(30 * time.Millisecond)
	}
	s.require(f.requestCount() >= beforeRequests+2, "both distinct DIRECT subjects were not measured")
	status, body, err := httpRequest(controller, "GET", "/proxies/direct-reject-group", "Bearer "+controllerSecret, nil)
	must(err)
	group, err := fullJSON(body)
	must(err)
	all, ok := group["all"].([]any)
	s.require(status == 200 && ok, "DIRECT/REJECT runtime group response: %d %s", status, body)
	members := map[string]bool{}
	for _, item := range all {
		if name, ok := item.(string); ok {
			members[name] = true
		}
	}
	s.require(len(members) == 3 && members["named direct A"] && members["named direct B"] && members["named reject"], "DIRECT/REJECT logical membership: %v", all)
	f.mu.Lock()
	tcpBefore, udpBefore := f.tcpEcho, f.udpEcho
	f.mu.Unlock()
	fallbackTCP, fallbackUDP := f.hits("fallback", "tcp", f.tcp), f.hits("fallback", "udp", f.udp)
	for range 2 {
		must(tcpCheck(socks, f.tcp, "127.0.0.1"))
		must(udpCheck(socks, f.udp, "127.0.0.1"))
	}
	f.mu.Lock()
	tcpDelta, udpDelta := f.tcpEcho-tcpBefore, f.udpEcho-udpBefore
	f.mu.Unlock()
	s.require(tcpDelta == 2 && udpDelta == 2, "DIRECT subject did not carry controlled TCP/UDP: %d/%d", tcpDelta, udpDelta)
	s.require(f.hits("fallback", "tcp", f.tcp) == fallbackTCP && f.hits("fallback", "udp", f.udp) == fallbackUDP, "healthy DIRECT subject unexpectedly used controlled fallback")
	s.stop("semantic-direct-reject-runtime", c)
	requestsAtStop := f.requestCount()
	time.Sleep(1200 * time.Millisecond)
	s.require(f.requestCount() == requestsAtStop, "DIRECT/REJECT observer probed after owner teardown")
	s.note("semantic-direct-reject-runtime", record{"runtimeMembers": all, "directHTTPMeasurements": f.requestCount() - beforeRequests, "controlledEchoTCPDelta": tcpDelta, "controlledEchoUDPDelta": udpDelta, "fallbackTCPDelta": 0, "fallbackUDPDelta": 0, "directSubjectsRemainDistinct": true, "rejectSubjectDoesNotReceiveApplicationTraffic": true})
}

func (s *suite) waitRelayIncrease(label string, port, previous int, timeout time.Duration, name string) int {
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		current := s.fixturesHit(label, "tcp", port)
		if current > previous {
			return current
		}
		time.Sleep(30 * time.Millisecond)
	}
	panic(fmt.Sprintf("%s: relay %s did not receive new TCP request on %d", name, label, port))
}

func (s *suite) fixturesHit(label, kind string, port int) int {
	return s.fixtures.hits(label, kind, port)
}

const semanticLoopbackTarget = "127.0.0.1"

func (s *suite) semanticTraffic(name string, f *fixtures, socks int, expectedLabel string, otherLabels []string) record {
	before := map[string][2]int{}
	for _, label := range append([]string{"primary", "alternate", "observer-only", "fallback", "replacement"}, otherLabels...) {
		before[label] = [2]int{f.hits(label, "tcp", f.tcp), f.hits(label, "udp", f.udp)}
	}
	f.mu.Lock()
	tcpEchoBefore, udpEchoBefore := f.tcpEcho, f.udpEcho
	f.mu.Unlock()
	for range 2 {
		must(tcpCheck(socks, f.tcp, semanticLoopbackTarget))
		must(udpCheck(socks, f.udp, semanticLoopbackTarget))
	}
	after := map[string][2]int{}
	for _, label := range append([]string{"primary", "alternate", "observer-only", "fallback", "replacement"}, otherLabels...) {
		current := [2]int{f.hits(label, "tcp", f.tcp), f.hits(label, "udp", f.udp)}
		delta := [2]int{current[0] - before[label][0], current[1] - before[label][1]}
		after[label] = delta
		if label == expectedLabel {
			s.require(delta[0] > 0 && delta[1] > 0, "%s actual selected adapter %s TCP/UDP delta=%v", name, label, delta)
		} else {
			s.require(delta[0] == 0 && delta[1] == 0, "%s unexpected adapter %s TCP/UDP delta=%v", name, label, delta)
		}
	}
	f.mu.Lock()
	tcpEcho, udpEcho := f.tcpEcho-tcpEchoBefore, f.udpEcho-udpEchoBefore
	f.mu.Unlock()
	s.require(tcpEcho == 2 && udpEcho == 2, "%s echo endpoint counts %d/%d", name, tcpEcho, udpEcho)
	row := record{"expectedAdapter": expectedLabel, "perAdapterTCPUDPDelta": after, "tcpEchoDelta": tcpEcho, "udpEchoDelta": udpEcho, "actualReturnedAdapterProvedByDistinctOwnedRelay": true}
	s.note(name+"-tcp-udp", row)
	return row
}

func semanticMembershipMatches(route string, members map[string]bool) bool {
	switch route {
	case "semantic-scope-a":
		return len(members) == 3 && members["display primary Ω (2)"] && members["display equal Ω"] && members["display cost x9"] && !members["observer only 東京"]
	case "semantic-scope-b":
		return len(members) == 1 && members["scope β runtime"]
	default:
		return false
	}
}

func (s *suite) semanticRuntime() {
	f := newFixtures(s.root)
	s.fixtures = f
	defer func() {
		f.close()
		f.writeEvidence(s.root, "loopback-semantic-evidence.json")
		s.fixtures = nil
	}()
	probeURL := fmt.Sprintf("http://127.0.0.1:%d/body", f.http)
	for _, item := range []struct {
		name, route, expected string
	}{
		{"semantic-scope-a", "semantic-scope-a", "primary"},
		{"semantic-scope-b", "semantic-scope-b", "alternate"},
	} {
		socks, controller := freePort(), freePort()
		text := s.semanticConfig(f, socks, controller, item.route, probeURL)
		parsedPath := s.config(item.name+"-parse", text)
		_, code := s.run(item.name+"-parse", "-t", "-d", filepath.Join(s.root, item.name+"-parse-home"), "-f", parsedPath)
		s.require(code == 0, "%s actual scoped parser rejected", item.name)
		measurementBefore := [3]int{f.hits("primary", "tcp", f.http), f.hits("alternate", "tcp", f.http), f.hits("observer-only", "tcp", f.http)}
		c := s.start(item.name, text, nil)
		func() {
			defer func() {
				if !c.stopped {
					s.stop(item.name, c)
					c.cancel()
				}
			}()
			s.ready(controller)
			s.auth(controller)
			for _, measurement := range []struct {
				label          string
				port, previous int
			}{
				{"primary", f.http, measurementBefore[0]},
				{"alternate", f.http, measurementBefore[1]},
				{"observer-only", f.http, measurementBefore[2]},
			} {
				s.waitRelayIncrease(measurement.label, measurement.port, measurement.previous, 12*time.Second, item.name+"-measurement")
			}
			groupPath := "/proxies/" + item.route
			status, body, err := httpRequest(controller, "GET", groupPath, "Bearer "+controllerSecret, nil)
			must(err)
			group, err := fullJSON(body)
			must(err)
			all, ok := group["all"].([]any)
			s.require(status == 200 && ok, "%s group JSON: %d %s", item.name, status, body)
			memberSet := map[string]bool{}
			for _, member := range all {
				if name, ok := member.(string); ok {
					memberSet[name] = true
				}
			}
			s.require(semanticMembershipMatches(item.route, memberSet), "%s scoped runtime membership mismatch: %v", item.name, all)
			primaryBefore := f.hits("primary", "tcp", f.tcp)
			alternateBefore := f.hits("alternate", "tcp", f.tcp)
			observerBefore := f.hits("observer-only", "tcp", f.tcp)
			fallbackBefore := f.hits("fallback", "tcp", f.tcp)
			s.semanticTraffic(item.name, f, socks, item.expected, nil)
			s.require(f.hits("primary", "tcp", f.tcp)-primaryBefore == 2 || item.expected != "primary", "scope A actual primary TCP count not per call")
			s.require(f.hits("alternate", "tcp", f.tcp)-alternateBefore == 2 || item.expected != "alternate", "scope B actual alternate TCP count not per call")
			s.require(f.hits("observer-only", "tcp", f.tcp) == observerBefore, "observer-only runtime adapter carried application TCP")
			s.require(f.hits("fallback", "tcp", f.tcp) == fallbackBefore, "explicit fallback carried successful semantic route")
			status, body, err = httpRequest(controller, "GET", "/version", "Bearer "+controllerSecret, nil)
			must(err)
			version, err := fullJSON(body)
			must(err)
			s.require(status == 200 && reflect.DeepEqual(s.caps, version), "semantic route version changed: %s", body)
			s.note(item.name+"-membership", record{"runtimeMembers": all, "observerOnlyMeasuredButExcludedFromSplitBalancer": item.route == "semantic-scope-a", "scope": map[string]string{"semantic-scope-a": "explicit/source α", "semantic-scope-b": "explicit/source β"}[item.route], "originalTagReusedAcrossScopes": "original/cheap x0,東京"})
		}()
	}
	s.semanticReplacementRuntime(f)
	s.semanticDirectRejectRuntime(f)
	// Real failed observations use the configured explicit fallback for both
	// protocols; there is no automatic first-candidate/DIRECT approximation.
	socks, controller := freePort(), freePort()
	deadURL := "http://127.0.0.1:1/unreachable"
	text := s.semanticConfig(f, socks, controller, "semantic-scope-a", deadURL)
	c := s.start("semantic-explicit-fallback", text, nil)
	defer func() {
		if !c.stopped {
			s.stop("semantic-explicit-fallback", c)
			c.cancel()
		}
	}()
	s.ready(controller)
	s.auth(controller)
	time.Sleep(2 * time.Second)
	primaryTCP := f.hits("primary", "tcp", f.tcp)
	primaryUDP := f.hits("primary", "udp", f.udp)
	alternateTCP := f.hits("alternate", "tcp", f.tcp)
	alternateUDP := f.hits("alternate", "udp", f.udp)
	observerTCP := f.hits("observer-only", "tcp", f.tcp)
	observerUDP := f.hits("observer-only", "udp", f.udp)
	fallbackTCP := f.hits("fallback", "tcp", f.tcp)
	fallbackUDP := f.hits("fallback", "udp", f.udp)
	f.mu.Lock()
	tcpEcho, udpEcho := f.tcpEcho, f.udpEcho
	f.mu.Unlock()
	for range 2 {
		must(tcpCheck(socks, f.tcp, semanticLoopbackTarget))
		must(udpCheck(socks, f.udp, semanticLoopbackTarget))
	}
	s.require(f.hits("primary", "tcp", f.tcp) == primaryTCP && f.hits("primary", "udp", f.udp) == primaryUDP, "failed semantic subject bypassed explicit fallback via primary")
	s.require(f.hits("alternate", "tcp", f.tcp) == alternateTCP && f.hits("alternate", "udp", f.udp) == alternateUDP, "failed semantic subject bypassed explicit fallback via alternate")
	s.require(f.hits("observer-only", "tcp", f.tcp) == observerTCP && f.hits("observer-only", "udp", f.udp) == observerUDP, "observer-only subject carried fallback traffic")
	s.require(f.hits("fallback", "tcp", f.tcp)-fallbackTCP == 2 && f.hits("fallback", "udp", f.udp)-fallbackUDP == 2, "explicit fallback TCP/UDP not used")
	f.mu.Lock()
	actualTCPEcho, actualUDPEcho := f.tcpEcho-tcpEcho, f.udpEcho-udpEcho
	f.mu.Unlock()
	s.require(actualTCPEcho == 2 && actualUDPEcho == 2, "fallback echo counts %d/%d", actualTCPEcho, actualUDPEcho)
	s.note("semantic-explicit-fallback", record{"primaryTCPDelta": 0, "primaryUDPDelta": 0, "alternateTCPDelta": 0, "alternateUDPDelta": 0, "fallbackTCPDelta": 2, "fallbackUDPDelta": 2, "controlledEchoTCPDelta": actualTCPEcho, "controlledEchoUDPDelta": actualUDPEcho, "unavailableObserverHasNoFallbackApproximation": true})
}

type childResult struct {
	err      error
	exitCode int
}

func (c *child) wait() {
	err := c.cmd.Wait()
	c.done <- childResult{err, c.cmd.ProcessState.ExitCode()}
}

func waitForChild(done <-chan childResult, timeout time.Duration) (childResult, bool) {
	timer := time.NewTimer(timeout)
	defer timer.Stop()
	select {
	case result, ok := <-done:
		if ok {
			return result, true
		}
	case <-timer.C:
	}
	return childResult{errors.New("no Wait result"), -1}, false
}

type child struct {
	cmd        *exec.Cmd
	cancel     context.CancelFunc
	ctx        context.Context
	done       chan childResult
	log        *os.File
	pid        int
	ppid       int
	startTicks uint64
	uid        int
	euid       int
	selinux    string
	affinity   string
	stopped    bool
}

func (s *suite) start(name, text string, env []string) *child {
	return s.startWithHome(name, text, env, false)
}

func (s *suite) startWithHome(name, text string, env []string, prepared bool) *child {
	p := s.config(name, text)
	home := filepath.Join(s.root, name+"-home")
	if !prepared {
		must(os.Mkdir(home, 0700))
	} else {
		info, err := os.Stat(home)
		must(err)
		s.require(info.IsDir(), "prepared home is not a directory: %s", home)
	}
	log, e := os.Create(filepath.Join(s.root, name+".log"))
	must(e)
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	cmd := exec.CommandContext(ctx, s.core, "-d", home, "-f", p)
	cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL}
	cmd.Env = append(append(os.Environ(), "GOMAXPROCS=2", "GOMEMLIMIT=512MiB"), env...)
	cmd.Stdout = log
	cmd.Stderr = log
	if s.mode == "installed-native" && s.affinityControl != nil && s.affinityControl["platformAllowsRestriction"] == true {
		e = startWithThreadAffinity(cmd, s.affinityControl["requestedCpuList"].(string))
	} else {
		e = cmd.Start()
	}
	if e != nil {
		cancel()
		_ = log.Close()
		panic(e)
	}
	c := &child{cmd: cmd, cancel: cancel, ctx: ctx, done: make(chan childResult, 1), log: log, pid: cmd.Process.Pid, ppid: os.Getpid()}
	s.children = append(s.children, c)
	go c.wait()
	stat, e := os.ReadFile(fmt.Sprintf("/proc/%d/stat", c.pid))
	must(e)
	statPID, statPPID, startTicks, e := parseProcessStat(string(stat))
	must(e)
	s.require(statPID == c.pid && statPPID == os.Getpid(), "core child process ancestry changed: pid=%d ppid=%d", statPID, statPPID)
	c.startTicks, c.ppid = startTicks, statPPID
	status, e := os.ReadFile(fmt.Sprintf("/proc/%d/status", c.pid))
	must(e)
	c.uid, c.euid, c.affinity, e = processStatusIdentity(string(status))
	must(e)
	if s.mode == "installed-native" && s.affinityControl != nil {
		if permitted, ok := s.affinityControl["platformAllowsRestriction"].(bool); ok && permitted {
			requested := cpuIDs(s.affinityControl["requestedCpuList"].(string))
			s.require(affinitySubset(cpuIDs(c.affinity), requested), "core child affinity escaped the owned CPU set: %s", c.affinity)
		}
	}
	contextBytes, e := os.ReadFile(fmt.Sprintf("/proc/%d/attr/current", c.pid))
	must(e)
	c.selinux = procContext(contextBytes)
	image, err := os.ReadFile(fmt.Sprintf("/proc/%d/exe", c.pid))
	must(err)
	actualImage := sha256.Sum256(image)
	inputImage, err := os.ReadFile(s.core)
	must(err)
	inputDigest := sha256.Sum256(inputImage)
	s.require(actualImage == inputDigest, "mapped executable identity mismatch")
	mappedHash := hex.EncodeToString(actualImage[:])
	if s.expectedCoreHash != "" {
		s.require(mappedHash == s.expectedCoreHash, "mapped executable differs from selected image: %s", mappedHash)
	}
	taskAffinities, taskAffinityErr := processTaskAffinitySnapshot(c.pid)
	if errors.Is(taskAffinityErr, os.ErrNotExist) {
		taskAffinityErr = nil
	}
	must(taskAffinityErr)
	s.note(name+"-start", record{"pid": c.pid, "ppid": c.ppid, "startTicks": c.startTicks, "uid": c.uid, "effectiveUid": c.euid, "selinuxContext": c.selinux, "processStat": string(stat), "exe": s.core, "mappedExecutableSha256": mappedHash, "expectedExecutableSha256": s.expectedCoreHash, "deadlineSeconds": 90, "resources": record{"GOMAXPROCS": 2, "GOMEMLIMIT": "512MiB", "affinity": cpuIDs(c.affinity), "affinitySupported": c.affinity != "", "taskAffinities": taskAffinities}})
	return c
}
func (c *child) shutdown(grace, forced time.Duration) (record, bool) {
	signalErr := c.cmd.Process.Signal(syscall.SIGTERM)
	result, reaped := waitForChild(c.done, grace)
	escalated := !reaped
	if escalated {
		c.cancel()
		result, reaped = waitForChild(c.done, forced)
	}
	deadline := errors.Is(c.ctx.Err(), context.DeadlineExceeded)
	c.cancel()
	logErr := c.log.Close()
	c.stopped = true
	reaped = reaped && errors.Is(syscall.Kill(c.pid, 0), syscall.ESRCH)
	ok := reaped && !escalated && !deadline && signalErr == nil && logErr == nil && result.err == nil && result.exitCode == 0
	return record{"pid": c.pid, "ppid": c.ppid, "startTicks": c.startTicks, "uid": c.uid, "effectiveUid": c.euid, "selinuxContext": c.selinux, "deadline": deadline, "shutdownEscalated": escalated, "signalError": errorString(signalErr), "reaped": reaped, "exitCode": result.exitCode, "waitError": fmt.Sprint(result.err), "logCloseError": errorString(logErr)}, ok
}

func (s *suite) stop(name string, c *child) {
	if c.stopped {
		return
	}
	row, ok := c.shutdown(8*time.Second, 5*time.Second)
	s.note(name+"-stop", row)
	s.require(ok, "core shutdown failed: %s %v", name, row)
}

func httpRequest(port int, method, path, secret string, body []byte) (int, []byte, error) {
	req, e := http.NewRequest(method, fmt.Sprintf("http://127.0.0.1:%d%s", port, path), bytes.NewReader(body))
	if e != nil {
		return 0, nil, e
	}
	if secret != "" {
		req.Header.Set("Authorization", secret)
	}
	client := &http.Client{Timeout: time.Second}
	resp, e := client.Do(req)
	if e != nil {
		return 0, nil, e
	}
	defer resp.Body.Close()
	b, e := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	return resp.StatusCode, b, e
}
func freePort() int {
	l, e := net.Listen("tcp", "127.0.0.1:0")
	must(e)
	p := l.Addr().(*net.TCPAddr).Port
	must(l.Close())
	return p
}
func (s *suite) ready(port int) {
	deadline := time.Now().Add(12 * time.Second)
	for time.Now().Before(deadline) {
		code, _, e := httpRequest(port, "GET", "/version", "Bearer "+controllerSecret, nil)
		if e == nil && code == 200 {
			return
		}
		time.Sleep(25 * time.Millisecond)
	}
	panic("controller not ready")
}
func (s *suite) auth(port int) {
	for _, auth := range []string{"", "Bearer wrong", "Basic " + controllerSecret} {
		code, _, e := httpRequest(port, "GET", "/version", auth, nil)
		must(e)
		s.require(code == 401, "auth accepted: %q", auth)
	}
	code, b, e := httpRequest(port, "GET", "/version", "Bearer "+controllerSecret, nil)
	must(e)
	actual, e := fullJSON(b)
	must(e)
	s.require(code == 200 && reflect.DeepEqual(s.caps, actual), "CLI != REST: %s", b)
	s.note("authenticated-version", record{"port": port, "CLIequalsREST": true, "missingWrongBasic": 401, "correctBearer": 200})
}

type fixtures struct {
	mu                                       sync.Mutex
	ctx                                      context.Context
	cancel                                   context.CancelFunc
	wg                                       sync.WaitGroup
	closers                                  []io.Closer
	requests                                 []record
	primary, alternate, observerOnly, backup int
	replacement                              int
	tcp, udp, http, https, stall, dns        int
	rootCert                                 string
	relayHits                                map[string]int
	dnsQueries                               int
	bodyCancelled                            int
	tlsErrors                                []string
	stallLifetimes                           []time.Duration
	tcpEcho, udpEcho                         int
	active                                   map[net.Conn]bool
}

func newFixtures(root string) *fixtures {
	ctx, cancel := context.WithCancel(context.Background())
	f := &fixtures{ctx: ctx, cancel: cancel, relayHits: map[string]int{}, active: map[net.Conn]bool{}}
	f.echo()
	f.web(root)
	f.dnsServer()
	f.primary = f.socks("primary")
	f.alternate = f.socks("alternate")
	f.observerOnly = f.socks("observer-only")
	f.backup = f.socks("fallback")
	f.replacement = f.socks("replacement")
	return f
}
func (f *fixtures) listen() net.Listener {
	l, e := net.Listen("tcp", "127.0.0.1:0")
	must(e)
	f.closers = append(f.closers, l)
	return l
}
func (f *fixtures) serve(l net.Listener, fn func(net.Conn)) {
	f.wg.Add(1)
	go func() {
		defer f.wg.Done()
		for {
			c, e := l.Accept()
			if e != nil {
				return
			}
			f.mu.Lock()
			f.active[c] = true
			f.mu.Unlock()
			f.wg.Add(1)
			go func() {
				defer f.wg.Done()
				defer c.Close()
				defer func() { f.mu.Lock(); delete(f.active, c); f.mu.Unlock() }()
				fn(c)
			}()
		}
	}()
}
func (f *fixtures) close() {
	f.cancel()
	for _, c := range f.closers {
		_ = c.Close()
	}
	f.mu.Lock()
	for c := range f.active {
		_ = c.Close()
	}
	f.mu.Unlock()
	f.wg.Wait()
}
func (f *fixtures) echo() {
	l := f.listen()
	f.tcp = l.Addr().(*net.TCPAddr).Port
	f.serve(l, func(c net.Conn) {
		_ = c.SetDeadline(time.Now().Add(4 * time.Second))
		b := make([]byte, 64)
		n, e := c.Read(b)
		if e == nil {
			f.mu.Lock()
			f.tcpEcho++
			f.mu.Unlock()
			_, _ = c.Write(b[:n])
		}
	})
	u, e := net.ListenUDP("udp", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	must(e)
	f.udp = u.LocalAddr().(*net.UDPAddr).Port
	f.closers = append(f.closers, u)
	f.wg.Add(1)
	go func() {
		defer f.wg.Done()
		b := make([]byte, 2048)
		for {
			n, a, e := u.ReadFromUDP(b)
			if e != nil {
				return
			}
			f.mu.Lock()
			f.udpEcho++
			f.mu.Unlock()
			_, _ = u.WriteToUDP(b[:n], a)
		}
	}()
}
func (f *fixtures) web(root string) {
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		f.requests = append(f.requests, record{"method": r.Method, "path": r.URL.Path, "headers": r.Header.Clone(), "tls": r.TLS != nil})
		f.mu.Unlock()
		if r.URL.Path == "/slow" {
			select {
			case <-time.After(600 * time.Millisecond):
			case <-r.Context().Done():
				return
			}
		}
		if r.URL.Path == "/body" {
			w.WriteHeader(200)
			if flush, ok := w.(http.Flusher); ok {
				flush.Flush()
			}
			if r.Method != "HEAD" {
				select {
				case <-time.After(600 * time.Millisecond):
				case <-r.Context().Done():
					f.mu.Lock()
					f.bodyCancelled++
					f.mu.Unlock()
					return
				}
			}
			_, _ = w.Write([]byte("body-finished"))
			return
		}
		if r.URL.Path == "/redirect" {
			w.Header().Set("Location", "http://unreachable.external.invalid/")
			w.WriteHeader(302)
			return
		}
		w.WriteHeader(503)
		_, _ = w.Write([]byte("controlled response"))
	})
	l := f.listen()
	f.http = l.Addr().(*net.TCPAddr).Port
	s := &http.Server{Handler: handler, ReadHeaderTimeout: time.Second}
	f.closers = append(f.closers, s)
	f.wg.Add(1)
	go func() { defer f.wg.Done(); _ = s.Serve(l) }()
	pub, key, e := ed25519.GenerateKey(rand.Reader)
	must(e)
	template := &x509.Certificate{SerialNumber: big.NewInt(6), Subject: pkix.Name{CommonName: "Mihomet stage8 fixture"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(24 * time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign | x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)}}
	der, e := x509.CreateCertificate(rand.Reader, template, template, pub, key)
	must(e)
	certPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
	keyDER, e := x509.MarshalPKCS8PrivateKey(key)
	must(e)
	cert, e := tls.X509KeyPair(certPEM, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: keyDER}))
	must(e)
	f.rootCert = filepath.Join(root, "fixture-root.crt")
	must(os.WriteFile(f.rootCert, certPEM, 0600))
	tlsListener := tls.NewListener(f.listen(), &tls.Config{Certificates: []tls.Certificate{cert}, MinVersion: tls.VersionTLS12})
	f.https = tlsListener.Addr().(*net.TCPAddr).Port
	ts := &http.Server{Handler: handler, ReadHeaderTimeout: time.Second, ErrorLog: log.New(tlsErrorsWriter{f}, "", 0)}
	f.closers = append(f.closers, ts)
	f.wg.Add(1)
	go func() { defer f.wg.Done(); _ = ts.Serve(tlsListener) }()
	stall := f.listen()
	f.stall = stall.Addr().(*net.TCPAddr).Port
	f.serve(stall, func(c net.Conn) {
		start := time.Now()
		_ = c.SetReadDeadline(time.Now().Add(7 * time.Second))
		_, _ = io.Copy(io.Discard, c)
		f.mu.Lock()
		f.stallLifetimes = append(f.stallLifetimes, time.Since(start))
		f.mu.Unlock()
	})
}

type tlsErrorsWriter struct{ f *fixtures }

func (w tlsErrorsWriter) Write(b []byte) (int, error) {
	w.f.mu.Lock()
	w.f.tlsErrors = append(w.f.tlsErrors, string(b))
	w.f.mu.Unlock()
	return len(b), nil
}
func (f *fixtures) dnsServer() {
	u, e := net.ListenUDP("udp", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	must(e)
	f.dns = u.LocalAddr().(*net.UDPAddr).Port
	f.closers = append(f.closers, u)
	f.wg.Add(1)
	go func() {
		defer f.wg.Done()
		b := make([]byte, 2048)
		for {
			n, a, e := u.ReadFromUDP(b)
			if e != nil {
				return
			}
			if n < 17 {
				continue
			}
			end := 12
			for end < n && b[end] != 0 {
				end += int(b[end]) + 1
			}
			if end+5 > n {
				continue
			}
			end += 5
			reply := append([]byte(nil), b[:end]...)
			reply[2] = 0x81
			reply[3] = 0x80
			reply[6] = 0
			reply[7] = 1
			reply[8] = 0
			reply[9] = 0
			reply[10] = 0
			reply[11] = 0
			reply = append(reply, 0xc0, 0x0c, 0, 1, 0, 1, 0, 0, 0, 1, 0, 4, 127, 0, 0, 1)
			f.mu.Lock()
			f.dnsQueries++
			f.mu.Unlock()
			_, _ = u.WriteToUDP(reply, a)
		}
	}()
}
func address(r io.Reader) (string, int, error) {
	var t [1]byte
	if _, e := io.ReadFull(r, t[:]); e != nil {
		return "", 0, e
	}
	var host string
	switch t[0] {
	case 1:
		b := make([]byte, 4)
		if _, e := io.ReadFull(r, b); e != nil {
			return "", 0, e
		}
		host = net.IP(b).String()
	case 3:
		var n [1]byte
		if _, e := io.ReadFull(r, n[:]); e != nil {
			return "", 0, e
		}
		b := make([]byte, int(n[0]))
		if _, e := io.ReadFull(r, b); e != nil {
			return "", 0, e
		}
		host = string(b)
	case 4:
		b := make([]byte, 16)
		if _, e := io.ReadFull(r, b); e != nil {
			return "", 0, e
		}
		host = net.IP(b).String()
	default:
		return "", 0, errors.New("address type")
	}
	var p [2]byte
	_, e := io.ReadFull(r, p[:])
	return host, int(binary.BigEndian.Uint16(p[:])), e
}
func dest(host string, port int) []byte {
	// SOCKS UDP replies identify the actual remote IP. In particular, the core
	// outbound adapter requires a numeric reply address, as net.PacketConn does.
	ip := net.ParseIP(host)
	var b []byte
	if v4 := ip.To4(); v4 != nil {
		b = append([]byte{1}, v4...)
	} else if ip != nil {
		b = append([]byte{4}, ip.To16()...)
	} else {
		b = append([]byte{3, byte(len(host))}, host...)
	}
	return append(b, byte(port>>8), byte(port))
}
func (f *fixtures) allowed(host string, port int) bool {
	return (host == "127.0.0.1" || host == "dns.example.invalid") && (port == f.tcp || port == f.udp || port == f.http || port == f.https || port == f.stall)
}

// TCPConn's splice fast path keeps pipe pairs in sync.Pool beyond relay close.
// Hide both optional interfaces so the FD audit is independent of GC timing.
func copyRelay(dst io.Writer, src io.Reader) {
	_, _ = io.CopyBuffer(struct{ io.Writer }{dst}, struct{ io.Reader }{src}, make([]byte, 32*1024))
}

func (f *fixtures) socks(label string) int {
	l := f.listen()
	f.serve(l, func(c net.Conn) {
		_ = c.SetDeadline(time.Now().Add(12 * time.Second))
		var h [2]byte
		if _, e := io.ReadFull(c, h[:]); e != nil || h[0] != 5 {
			return
		}
		methods := make([]byte, int(h[1]))
		if _, e := io.ReadFull(c, methods); e != nil {
			return
		}
		_, _ = c.Write([]byte{5, 0})
		var req [3]byte
		if _, e := io.ReadFull(c, req[:]); e != nil {
			return
		}
		host, port, e := address(c)
		if e != nil {
			return
		}
		if req[1] == 1 {
			if !f.allowed(host, port) {
				_, _ = c.Write([]byte{5, 2, 0, 1, 0, 0, 0, 0, 0, 0})
				return
			}
			f.mu.Lock()
			f.relayHits[label+"/tcp/"+strconv.Itoa(port)]++
			f.mu.Unlock()
			remote, e := net.DialTimeout("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)), time.Second)
			if e != nil {
				return
			}
			defer remote.Close()
			_, _ = c.Write([]byte{5, 0, 0, 1, 127, 0, 0, 1, 0, 0})
			done := make(chan struct{})
			go func() { copyRelay(remote, c); _ = remote.Close(); close(done) }()
			copyRelay(c, remote)
			_ = c.Close()
			<-done
		} else if req[1] == 3 {
			u, e := net.ListenUDP("udp", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
			if e != nil {
				return
			}
			defer u.Close()
			p := u.LocalAddr().(*net.UDPAddr).Port
			_, _ = c.Write(append([]byte{5, 0, 0, 1, 127, 0, 0, 1}, byte(p>>8), byte(p)))
			done := make(chan struct{})
			go func() { _, _ = io.Copy(io.Discard, c); _ = u.Close(); close(done) }()
			b := make([]byte, 2048)
			for {
				n, from, e := u.ReadFromUDP(b)
				if e != nil {
					break
				}
				if n < 4 {
					continue
				}
				r := bytes.NewReader(b[3:n])
				host, port, e := address(r)
				if e != nil || !f.allowed(host, port) {
					continue
				}
				payload, _ := io.ReadAll(r)
				f.mu.Lock()
				f.relayHits[label+"/udp/"+strconv.Itoa(port)]++
				f.mu.Unlock()
				remote, e := net.DialTimeout("udp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)), time.Second)
				if e != nil {
					continue
				}
				_ = remote.SetDeadline(time.Now().Add(time.Second))
				_, _ = remote.Write(payload)
				n, e = remote.Read(b)
				_ = remote.Close()
				if e == nil {
					// The fixture forwards only to the actual loopback endpoint;
					// report that numeric source, not the request's domain name.
					reply := append([]byte{0, 0, 0}, dest("127.0.0.1", port)...)
					reply = append(reply, b[:n]...)
					_, _ = u.WriteToUDP(reply, from)
				}
			}
			_ = c.Close()
			<-done
		}
	})
	return l.Addr().(*net.TCPAddr).Port
}
func socksDial(port, command int, host string, target int) (net.Conn, string, int, error) {
	c, e := net.DialTimeout("tcp", fmt.Sprintf("127.0.0.1:%d", port), time.Second)
	if e != nil {
		return nil, "", 0, e
	}
	_ = c.SetDeadline(time.Now().Add(3 * time.Second))
	_, e = c.Write([]byte{5, 1, 0})
	if e != nil {
		c.Close()
		return nil, "", 0, e
	}
	var h [2]byte
	_, e = io.ReadFull(c, h[:])
	if e != nil || h[1] != 0 {
		c.Close()
		return nil, "", 0, fmt.Errorf("socks auth: %v %v", h, e)
	}
	_, e = c.Write(append([]byte{5, byte(command), 0}, dest(host, target)...))
	if e != nil {
		c.Close()
		return nil, "", 0, e
	}
	var resp [3]byte
	_, e = io.ReadFull(c, resp[:])
	if e != nil || resp[1] != 0 {
		c.Close()
		return nil, "", 0, fmt.Errorf("socks command: %v %v", resp, e)
	}
	rh, rp, e := address(c)
	return c, rh, rp, e
}
func tcpCheck(port, target int, host string) error {
	c, _, _, e := socksDial(port, 1, host, target)
	if e != nil {
		return e
	}
	defer c.Close()
	payload := []byte("stage8-actual-core-TCP")
	_, e = c.Write(payload)
	if e != nil {
		return e
	}
	b := make([]byte, len(payload))
	_, e = io.ReadFull(c, b)
	if e == nil && !bytes.Equal(b, payload) {
		e = errors.New("TCP echo mismatch")
	}
	return e
}
func udpCheck(port, target int, host string) error {
	c, rh, rp, e := socksDial(port, 3, "0.0.0.0", 0)
	if e != nil {
		return e
	}
	defer c.Close()
	if rh == "0.0.0.0" || rh == "::" {
		rh = "127.0.0.1"
	}
	u, e := net.DialTimeout("udp", net.JoinHostPort(rh, strconv.Itoa(rp)), time.Second)
	if e != nil {
		return e
	}
	defer u.Close()
	_ = u.SetDeadline(time.Now().Add(3 * time.Second))
	payload := []byte("stage8-actual-core-UDP")
	b := append([]byte{0, 0, 0}, dest(host, target)...)
	b = append(b, payload...)
	_, e = u.Write(b)
	if e != nil {
		return e
	}
	b = make([]byte, 2048)
	n, e := u.Read(b)
	if e != nil {
		return e
	}
	if n < 3 {
		return errors.New("UDP short header")
	}
	r := bytes.NewReader(b[3:n])
	replyHost, replyPort, e := address(r)
	if e != nil {
		return e
	}
	if net.ParseIP(replyHost) == nil || replyPort != target {
		return fmt.Errorf("UDP reply must identify numeric endpoint, got %s:%d", replyHost, replyPort)
	}
	actual, _ := io.ReadAll(r)
	if !bytes.Equal(actual, payload) {
		return errors.New("UDP echo mismatch")
	}
	return nil
}
func (f *fixtures) hits(label, kind string, port int) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.relayHits[label+"/"+kind+"/"+strconv.Itoa(port)]
}
func (f *fixtures) requestCount() int { f.mu.Lock(); defer f.mu.Unlock(); return len(f.requests) }
func (s *suite) nativeConfig(f *fixtures, mode, method, url string, socks, controller int, mixed bool) string {
	measurement := fmt.Sprintf("    mode: %s\n    subject-selector: [opaque/]\n    max-nodes: 2\n", mode)
	if mode == "basic" {
		measurement += fmt.Sprintf("    probe-url: %q\n    probe-interval: 1s\n    enable-concurrency: true\n", url)
	} else {
		methodField := ""
		if method != "" {
			methodField = ", http-method: " + method
		}
		measurement += fmt.Sprintf("    ping-config: {destination: %q, interval: 10s, sampling: 1, timeout: 250ms%s}\n", url, methodField)
	}
	second := ""
	if mixed {
		second = "  - {name: 'opaque/本地', type: direct}\n"
	}
	return fmt.Sprintf(`mode: rule
allow-lan: false
bind-address: 127.0.0.1
log-level: debug
socks-port: %d
external-controller: 127.0.0.1:%d
secret: %s
profile: {store-selected: false, store-fake-ip: false}
dns:
  enable: true
  ipv6: false
  nameserver: ['udp://127.0.0.1:%d']
  default-nameserver: ['127.0.0.1']
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
xray-observatories:
  shared:
%sproxies:
  - {name: 'opaque/東京9', type: socks5, server: 127.0.0.1, port: %d, udp: true}
%s  - {name: 'explicit/备用', type: socks5, server: 127.0.0.1, port: %d, udp: true}
proxy-groups:
  - name: arbitrary-balancer
    type: load-balance
    strategy: least-load
    fallback: 'explicit/备用'
    least-load:
      observatory: shared
      selector: [opaque/]
      costs: [{match: 東京, value: 0.01}]
      expected: 3
      baselines: [100ms]
  - name: overlapping-balancer
    type: load-balance
    strategy: least-load
    fallback: 'explicit/备用'
    least-load: {observatory: shared, selector: [opaque/], expected: 3}
rules: ['MATCH,arbitrary-balancer']
`, socks, controller, controllerSecret, f.dns, measurement, f.primary, second, f.backup)
}
func (s *suite) runtimeCase(f *fixtures, name, mode, method, url string, good, mixed bool, env []string) {
	socks, controller := freePort(), freePort()
	text := s.nativeConfig(f, mode, method, url, socks, controller, mixed)
	p := s.config(name+"-parse", text)
	out, code := s.run(name+"-parse", "-t", "-d", filepath.Join(s.root, name+"-parse-home"), "-f", p)
	s.require(code == 0, "native parse: %s", out)
	parsedURL, err := urlparse.Parse(url)
	must(err)
	measurePort, err := strconv.Atoi(parsedURL.Port())
	must(err)
	measurementBefore := f.hits("primary", "tcp", measurePort)
	f.mu.Lock()
	bodyBefore, tlsBefore, stallBefore := f.bodyCancelled, len(f.tlsErrors), len(f.stallLifetimes)
	requestBefore := len(f.requests)
	f.mu.Unlock()
	c := s.start(name, text, env)
	defer func() {
		if c.cancel != nil {
			s.stop(name, c)
			c.cancel = nil
		}
	}()
	s.ready(controller)
	s.auth(controller)
	before := f.hits("primary", "tcp", f.tcp)
	fallbackBefore := f.hits("fallback", "tcp", f.tcp)
	primaryUDPBefore, fallbackUDPBefore := f.hits("primary", "udp", f.udp), f.hits("fallback", "udp", f.udp)
	f.mu.Lock()
	tcpEchoBefore, udpEchoBefore := f.tcpEcho, f.udpEcho
	f.mu.Unlock()
	// A real socket operation must eventually use a sampled primary, not just
	// parse a configuration or observe a request which has not completed yet.
	if good {
		deadline := time.Now().Add(8 * time.Second)
		for {
			must(tcpCheck(socks, f.tcp, "dns.example.invalid"))
			if f.hits("primary", "tcp", f.tcp) > before {
				break
			}
			s.require(time.Now().Before(deadline), "primary not admitted: %s", name)
			time.Sleep(30 * time.Millisecond)
		}
		if mixed {
			for i := 0; i < 32; i++ {
				must(tcpCheck(socks, f.tcp, "dns.example.invalid"))
				must(udpCheck(socks, f.udp, "dns.example.invalid"))
			}
			s.require(f.hits("primary", "tcp", f.tcp) > before, "mixed never used L7 primary")
		}
		must(udpCheck(socks, f.udp, "dns.example.invalid"))
		s.require(f.hits("primary", "udp", f.udp) > primaryUDPBefore, "no new primary UDP in this case")
	} else {
		// Give the actual probe its configured deadline before asserting fallback.
		if mode == "basic" {
			time.Sleep(5500 * time.Millisecond)
		} else {
			time.Sleep(700 * time.Millisecond)
		}
		for i := 0; i < 3; i++ {
			must(tcpCheck(socks, f.tcp, "dns.example.invalid"))
			must(udpCheck(socks, f.udp, "dns.example.invalid"))
		}
		s.require(f.hits("primary", "tcp", f.tcp) == before, "failed observation selected primary: %s", name)
		s.require(f.hits("fallback", "tcp", f.tcp) > fallbackBefore, "explicit TCP fallback absent")
		s.require(f.hits("primary", "udp", f.udp) == primaryUDPBefore, "failed observation selected primary UDP")
		s.require(f.hits("fallback", "udp", f.udp) > fallbackUDPBefore, "explicit UDP fallback absent")
	}
	primaryTCP, fallbackTCP := f.hits("primary", "tcp", f.tcp)-before, f.hits("fallback", "tcp", f.tcp)-fallbackBefore
	primaryUDP, fallbackUDP := f.hits("primary", "udp", f.udp)-primaryUDPBefore, f.hits("fallback", "udp", f.udp)-fallbackUDPBefore
	f.mu.Lock()
	tcpEchoDelta, udpEchoDelta := f.tcpEcho-tcpEchoBefore, f.udpEcho-udpEchoBefore
	f.mu.Unlock()
	directTCP, directUDP := tcpEchoDelta-primaryTCP-fallbackTCP, udpEchoDelta-primaryUDP-fallbackUDP
	s.require(directTCP >= 0 && directUDP >= 0, "echo/relay accounting disagrees")
	if mixed {
		s.require(directTCP > 0 && directUDP > 0 && primaryTCP > 0 && primaryUDP > 0, "mixed L3/L7 legs not executed in both protocols: direct %d/%d relay %d/%d", directTCP, directUDP, primaryTCP, primaryUDP)
	}
	measurementDelta := f.hits("primary", "tcp", measurePort) - measurementBefore
	s.require(measurementDelta > 0, "no actual measurement connection in this case: %s", name)
	f.mu.Lock()
	bodyDelta, tlsDelta := f.bodyCancelled-bodyBefore, len(f.tlsErrors)-tlsBefore
	stallDurations := append([]time.Duration(nil), f.stallLifetimes[stallBefore:]...)
	requests := append([]record(nil), f.requests[requestBefore:]...)
	f.mu.Unlock()
	if name == "burst-get-body-timeout" {
		s.require(bodyDelta > 0, "GET timeout did not cancel an actual body read")
	}
	if name == "default-ca-rejects-fixture" {
		s.require(tlsDelta > 0, "default CA failure not observed by actual TLS server")
	}
	if name == "basic-tls-timeout" {
		s.require(len(stallDurations) > 0, "TLS stall connection did not close on client timeout")
		s.require(stallDurations[0] >= 4*time.Second && stallDurations[0] < 6500*time.Millisecond, "unexpected TLS timeout duration: %v", stallDurations)
	}
	expectedMethod := method
	if expectedMethod == "" {
		expectedMethod = "HEAD"
	}
	if good {
		found := false
		for _, r := range requests {
			if r["method"] == expectedMethod {
				found = true
			}
		}
		s.require(found, "actual measurement method absent: %s", expectedMethod)
	}
	s.note(name+"-measurements", record{"measurementTCPDelta": measurementDelta, "bodyCancelledDelta": bodyDelta, "serverTLSErrorsDelta": tlsDelta, "stallLifetimes": stallDurations, "actualHTTPRequests": requests})
	s.note(name+"-routes", record{"actualCoreTCP": true, "actualCoreUDP": true, "expectedPrimary": good, "mixedL3L7": mixed, "primaryTCPDelta": primaryTCP, "fallbackTCPDelta": fallbackTCP, "primaryUDPDelta": primaryUDP, "fallbackUDPDelta": fallbackUDP, "tcpEchoDelta": tcpEchoDelta, "udpEchoDelta": udpEchoDelta, "directTCPDelta": directTCP, "directUDPDelta": directUDP})
	// Unknown requirement must fail without replacing the live controller.
	// REST reload deliberately enforces SAFE_PATHS. Both files must be in the
	// actual child home so the negative case reaches capability admission.
	bad := s.config(filepath.Join(name+"-home", "bad-update"), base+"required-capabilities: [{id: fixture.unavailable, revision: 1}]\n")
	body, _ := json.Marshal(map[string]string{"path": bad})
	status, rejectedBody, e := httpRequest(controller, "PUT", "/configs", "Bearer stage8-local-secret", body)
	must(e)
	s.require(status == 400, "bad reload accepted: %d %s", status, rejectedBody)
	rejection, e := fullJSON(rejectedBody)
	must(e)
	message, ok := rejection["message"].(string)
	s.require(ok && message == "required-capabilities[0]: unsupported capability", "reload did not reach typed capability admission: %s", rejectedBody)
	s.auth(controller)
	must(tcpCheck(socks, f.tcp, "dns.example.invalid"))
	must(udpCheck(socks, f.udp, "dns.example.invalid"))
	s.note(name+"-rejected-update", record{"path": bad, "status": status, "response": rejection, "liveTCP": true, "liveUDP": true})
	// Removing both groups/observer through the actual controller retires leases.
	replacement := strings.Replace(base, "rules: [MATCH,DIRECT]", "rules: ['MATCH,DIRECT']", 1) + fmt.Sprintf("external-controller: 127.0.0.1:%d\nsecret: stage8-local-secret\nsocks-port: %d\n", controller, socks)
	p = s.config(filepath.Join(name+"-home", "reload"), replacement)
	body, _ = json.Marshal(map[string]string{"path": p})
	status, b, e := httpRequest(controller, "PUT", "/configs", "Bearer stage8-local-secret", body)
	must(e)
	s.require(status == 204, "reload: %d %s", status, b)
	s.auth(controller)
	must(tcpCheck(socks, f.tcp, "127.0.0.1"))
	must(udpCheck(socks, f.udp, "127.0.0.1"))
	s.note(name+"-legacy-after-reload", record{"actualLegacyTCP": true, "actualLegacyUDP": true})
	time.Sleep(100 * time.Millisecond)
	n := f.requestCount()
	time.Sleep(1100 * time.Millisecond)
	s.require(f.requestCount() == n, "observation after reload teardown")
	s.note(name+"-reload", record{"rejectedRequirement": 400, "removedObserver": 204, "noRequestsAfterRemoval": true})
	s.stop(name, c)
	c.cancel = nil
	conn, e := net.DialTimeout("tcp", fmt.Sprintf("127.0.0.1:%d", controller), 100*time.Millisecond)
	if conn != nil {
		conn.Close()
	}
	s.require(e != nil, "controller survived child exit")
}
func (s *suite) tunPermission() {
	permission, e := os.ReadFile("/data/system/packages.xml")
	s.require(e != nil, "shell can read packages.xml; missing nonroot permission condition (%d bytes)", len(permission))
	for _, filters := range []bool{false, true} {
		name := "tun-no-package-filters"
		extra := ""
		if filters {
			name = "tun-package-filter-required"
			extra = "  include-package: [org.mihomet.stage8.nonexistent]\n"
		}
		controller := freePort()
		text := "mode: rule\nlog-level: debug\nrules: ['MATCH,DIRECT']\n" + fmt.Sprintf("external-controller: 127.0.0.1:%d\nsecret: %s\ntun:\n  enable: true\n  device: MihometStage8\n  stack: gvisor\n  auto-route: false\n  auto-detect-interface: false\n", controller, controllerSecret) + extra
		c := s.start(name, text, nil)
		s.ready(controller)
		s.auth(controller)
		s.stop(name, c)
		b, e := os.ReadFile(filepath.Join(s.root, name+".log"))
		must(e)
		log := string(b)
		if filters {
			s.require(strings.Contains(log, "build android rules") && !strings.Contains(log, "skip android package rules"), "package filter did not preserve fatal rule error: %s", log)
		} else {
			s.require(strings.Contains(log, "skip android package rules"), "production permission fallback was not executed: %s", log)
			s.require(strings.Contains(log, "permission denied") || strings.Contains(log, "operation not permitted"), "missing controlled nonroot TUN rejection: %s", log)
		}
		s.require(!strings.Contains(log, "panic:"), "TUN permission panic")
		s.note(name, record{"uid": os.Getuid(), "packagesXMLReadDenied": true, "productionPatchExecuted": !filters, "packageFiltersRemainError": filters, "standaloneDoesNotProveVpnServiceDatapath": true})
	}
}
func (s *suite) runtime() {
	f := newFixtures(s.root)
	defer func() {
		f.close()
		f.writeEvidence(s.root, "loopback-runtime-evidence.json")
	}()
	httpURL := fmt.Sprintf("http://127.0.0.1:%d/redirect", f.http)
	s.runtimeCase(f, "basic-mixed-dns", "basic", "GET", httpURL, true, true, nil)
	s.runtimeCase(f, "basic-get-no-drain", "basic", "GET", fmt.Sprintf("http://127.0.0.1:%d/body", f.http), true, false, nil)
	s.runtimeCase(f, "burst-default-head", "burst", "", fmt.Sprintf("http://127.0.0.1:%d/body", f.http), true, false, nil)
	s.runtimeCase(f, "burst-get", "burst", "GET", fmt.Sprintf("http://127.0.0.1:%d/redirect", f.http), true, false, nil)
	s.runtimeCase(f, "burst-get-body-timeout", "burst", "GET", fmt.Sprintf("http://127.0.0.1:%d/body", f.http), false, false, nil)
	tlsURL := fmt.Sprintf("https://127.0.0.1:%d/", f.https)
	s.runtimeCase(f, "default-ca-rejects-fixture", "basic", "GET", tlsURL, false, false, nil)
	must(os.Mkdir(filepath.Join(s.root, "empty-cert-dir"), 0700))
	s.runtimeCase(f, "explicit-test-ca-verifies-fixture", "basic", "GET", tlsURL, true, false, []string{"SSL_CERT_FILE=" + f.rootCert, "SSL_CERT_DIR=" + filepath.Join(s.root, "empty-cert-dir")})
	s.runtimeCase(f, "basic-tls-timeout", "basic", "GET", fmt.Sprintf("https://127.0.0.1:%d/", f.stall), false, false, nil)
	f.mu.Lock()
	defer f.mu.Unlock()
	s.require(f.dnsQueries > 0, "actual core DNS not exercised")
	s.require(len(f.requests) > 0, "no actual measurement requests")
	for _, r := range f.requests {
		headers := r["headers"].(http.Header)
		s.require(headers.Get("User-Agent") != "" && headers.Get("Sec-Fetch-Mode") == "navigate", "missing navigation headers: %v", headers)
	}
}
func (f *fixtures) writeEvidence(root, name string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	writeJSON(filepath.Join(root, name), record{"requests": f.requests, "relayHits": f.relayHits, "dnsQueries": f.dnsQueries, "defaultTLSVerificationNeverDisabled": true, "testRootIsExplicitProcessEnv": true, "serverTLSErrors": f.tlsErrors, "stallLifetimes": f.stallLifetimes, "bodyCancelled": f.bodyCancelled})
}
func main() {
	selected := flag.String("selected", "", "single selected path for old/new replacement tests and actual execution")
	mode := flag.String("mode", "stage8", "stage8 or installed-native")
	fixturePackage := flag.String("fixture-package", "", "test-only Android package owning the installed-native fixture")
	newImage := flag.String("new-image", "", "actual stage8 Android core executable")
	newHash := flag.String("new-sha256", "", "expected stage8 core ELF hash")
	legacyImage := flag.String("legacy-image", "", "same-version old-semantics Android control")
	legacyHash := flag.String("legacy-sha256", "", "expected old-semantics control hash")
	root := flag.String("work", "", "owned guest directory")
	version := flag.String("version", "", "local candidate version")
	flag.Parse()
	s := &suite{root: *root, core: *selected, version: *version, newImage: *newImage,
		legacyImage: *legacyImage, newHash: *newHash, legacyHash: *legacyHash,
		expectedCoreHash: *newHash, mode: *mode, fixturePackage: *fixturePackage}
	status := 1
	defer func() {
		if e := recover(); e != nil {
			s.note("FAIL", record{"error": fmt.Sprint(e)})
		}
		for _, c := range s.children {
			if !c.stopped {
				status = 1
				row, _ := c.shutdown(8*time.Second, 5*time.Second)
				s.note("emergency-child-reap", row)
			}
		}
		result := finalProbeResult(status, record{"records": s.records, "coreSha256": *newHash, "legacyControlSha256": *legacyHash, "capabilities": s.caps, "selectedPath": s.core, "mode": *mode, "fixturePackage": *fixturePackage, "uid": os.Getuid(), "effectiveUID": os.Geteuid(), "goOS": runtime.GOOS, "goArch": runtime.GOARCH, "probeGoVersion": runtime.Version(), "version": *version})
		writeJSON(filepath.Join(s.root, "result.json"), result)
		os.Exit(status)
	}()
	s.require(*root != "" && *selected != "" && *newHash != "", "work/selected/new image paths are required")
	s.require(os.Getuid() != 0, "must exercise unprivileged shell")
	if *mode == "installed-native" {
		s.require(*fixturePackage == stage9FixturePackage, "installed-native fixture package must be %s", stage9FixturePackage)
		s.require(os.Getuid() >= 10000 && os.Geteuid() >= 10000 && os.Getuid() == os.Geteuid(), "installed-native requires ordinary app uid/euid: %d/%d", os.Getuid(), os.Geteuid())
		s.installedNativeGate()
	} else {
		s.require(*newImage != "" && *legacyImage != "" && *legacyHash != "" && *newHash != *legacyHash, "distinct new and legacy image identities are required")
		s.selectedGate()
		s.cli()
		s.runtime()
		s.semanticRuntime()
		s.tunPermission()
	}
	http.DefaultTransport.(*http.Transport).CloseIdleConnections()
	s.note("PASS", record{"allOwnedCoreProcessesReaped": true, "standaloneOnly": true})
	status = 0
}
