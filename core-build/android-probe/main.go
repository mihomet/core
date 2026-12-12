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
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

type record map[string]any
type suite struct {
	root, core, version string
	caps                map[string]any
	records             []record
	children            []*child
}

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
	cmd.Env = append(os.Environ(), "GOMAXPROCS=2", "GOMEMLIMIT=512MiB")
	var out, errout bytes.Buffer
	cmd.Stdout = &out
	cmd.Stderr = &errout
	start := time.Now()
	e := cmd.Run()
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
	s.note(name, record{"argv": args, "exitCode": code, "elapsedMs": time.Since(start).Milliseconds(), "reaped": reaped, "deadline": ctx.Err() != nil})
	return out.Bytes(), code
}

const base = "mode: rule\nallow-lan: false\nbind-address: 127.0.0.1\nlog-level: debug\nprofile:\n  store-selected: false\n  store-fake-ip: false\nrules: ['MATCH,DIRECT']\n"

func (s *suite) config(name, text string) string {
	p := filepath.Join(s.root, name+".yaml")
	must(os.WriteFile(p, []byte(text), 0600))
	return p
}
func (s *suite) cli() {
	out, code := s.run("version", "-v")
	s.require(code == 0 && bytes.Contains(out, []byte(s.version)), "version: %d %s", code, out)
	home := filepath.Join(s.root, "discovery-must-not-exist")
	// Android shell SELinux can forbid FIFO creation in /data/local/tmp.
	// A real unreadable regular file still proves discovery does not load it.
	unreadable := filepath.Join(s.root, "unread-profile.yaml")
	must(os.WriteFile(unreadable, []byte("invalid: [profile must never be parsed"), 0600))
	must(os.Chmod(unreadable, 0000))
	_, err := os.ReadFile(unreadable)
	s.require(errors.Is(err, os.ErrPermission), "discovery fixture must actually be unreadable: %v", err)
	s.note("discovery-profile-unreadable", record{"actualEACCES": true, "uid": os.Getuid(), "profile": unreadable})
	out, code = s.run("capabilities", "-capabilities", "-d", home, "-f", unreadable)
	s.require(code == 0, "capabilities exit %d", code)
	caps, e := fullJSON(out)
	must(e)
	s.require(caps["meta"] == true && caps["version"] == s.version && caps["implementation"] == "mihomet-core" && caps["schemaVersion"] == json.Number("1"), "capability report: %v", caps)
	expected := map[string]bool{"mihomet.least-load.native-bounded-burst": false, "mihomet.reality.mldsa65-verify": false, "mihomet.least-load.xray-observatory-finite": false}
	items, ok := caps["capabilities"].([]any)
	s.require(ok && len(items) == 3, "capability list")
	for _, entry := range items {
		m, ok := entry.(map[string]any)
		s.require(ok, "entry")
		id, ok := m["id"].(string)
		s.require(ok && !expected[id] && m["revision"] == json.Number("1"), "entry: %v", m)
		_, known := expected[id]
		s.require(known, "unknown ID")
		expected[id] = true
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
		{"known-revisions", base + "required-capabilities:\n - {id: mihomet.least-load.native-bounded-burst, revision: 1}\n - {id: mihomet.reality.mldsa65-verify, revision: 1}\n - {id: mihomet.least-load.xray-observatory-finite, revision: 1}\n", true},
		{"unknown-requirement", base + "required-capabilities: [{id: fixture.unavailable, revision: 1}]\n", false},
		{"future-revision", base + "required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: 2}]\n", false},
		{"malformed-requirement", base + "required-capabilities: {}\n", false},
		{"requirement-schema", base + "required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: 1, schemaVersion: 2}]\n", false},
		{"quoted-revision", base + "required-capabilities: [{id: mihomet.least-load.xray-observatory-finite, revision: '1'}]\n", false},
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

type child struct {
	cmd     *exec.Cmd
	cancel  context.CancelFunc
	done    chan error
	log     *os.File
	pid     int
	stopped bool
}

func (s *suite) start(name, text string, env []string) *child {
	p := s.config(name, text)
	home := filepath.Join(s.root, name+"-home")
	must(os.Mkdir(home, 0700))
	log, e := os.Create(filepath.Join(s.root, name+".log"))
	must(e)
	ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
	cmd := exec.CommandContext(ctx, s.core, "-d", home, "-f", p)
	cmd.Env = append(append(os.Environ(), "GOMAXPROCS=2", "GOMEMLIMIT=512MiB"), env...)
	cmd.Stdout = log
	cmd.Stderr = log
	must(cmd.Start())
	c := &child{cmd: cmd, cancel: cancel, done: make(chan error, 1), log: log, pid: cmd.Process.Pid}
	s.children = append(s.children, c)
	go func() { c.done <- cmd.Wait() }()
	stat, e := os.ReadFile(fmt.Sprintf("/proc/%d/stat", c.pid))
	must(e)
	image, err := os.ReadFile(fmt.Sprintf("/proc/%d/exe", c.pid))
	must(err)
	actualImage := sha256.Sum256(image)
	inputImage, err := os.ReadFile(s.core)
	must(err)
	inputDigest := sha256.Sum256(inputImage)
	s.require(actualImage == inputDigest, "mapped executable identity mismatch")
	s.note(name+"-start", record{"pid": c.pid, "processStat": string(stat), "exe": s.core, "mappedExecutableSha256": hex.EncodeToString(actualImage[:]), "deadlineSeconds": 90})
	return c
}
func (s *suite) stop(name string, c *child) {
	if c.stopped {
		return
	}
	must(c.cmd.Process.Signal(syscall.SIGTERM))
	var waitErr error
	select {
	case waitErr = <-c.done:
	case <-time.After(8 * time.Second):
		c.cancel()
		<-c.done
		panic("core did not stop on SIGTERM")
	}
	c.cancel()
	must(c.log.Close())
	s.require(errors.Is(syscall.Kill(c.pid, 0), syscall.ESRCH), "core remains after reap")
	c.stopped = true
	s.note(name+"-stop", record{"pid": c.pid, "reaped": true, "exitCode": c.cmd.ProcessState.ExitCode(), "waitError": fmt.Sprint(waitErr)})
	s.require(waitErr == nil && c.cmd.ProcessState.ExitCode() == 0, "nonzero core shutdown: %s %v", name, waitErr)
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
		code, _, e := httpRequest(port, "GET", "/version", "Bearer stage6-local-secret", nil)
		if e == nil && code == 200 {
			return
		}
		time.Sleep(25 * time.Millisecond)
	}
	panic("controller not ready")
}
func (s *suite) auth(port int) {
	for _, auth := range []string{"", "Bearer wrong", "Basic stage6-local-secret"} {
		code, _, e := httpRequest(port, "GET", "/version", auth, nil)
		must(e)
		s.require(code == 401, "auth accepted: %q", auth)
	}
	code, b, e := httpRequest(port, "GET", "/version", "Bearer stage6-local-secret", nil)
	must(e)
	actual, e := fullJSON(b)
	must(e)
	s.require(code == 200 && reflect.DeepEqual(s.caps, actual), "CLI != REST: %s", b)
	s.note("authenticated-version", record{"port": port, "CLIequalsREST": true, "missingWrongBasic": 401, "correctBearer": 200})
}

type fixtures struct {
	mu                                sync.Mutex
	ctx                               context.Context
	cancel                            context.CancelFunc
	wg                                sync.WaitGroup
	closers                           []io.Closer
	requests                          []record
	primary, backup                   int
	tcp, udp, http, https, stall, dns int
	rootCert                          string
	relayHits                         map[string]int
	dnsQueries                        int
	bodyCancelled                     int
	tlsErrors                         []string
	stallLifetimes                    []time.Duration
	tcpEcho, udpEcho                  int
	active                            map[net.Conn]bool
}

func newFixtures(root string) *fixtures {
	ctx, cancel := context.WithCancel(context.Background())
	f := &fixtures{ctx: ctx, cancel: cancel, relayHits: map[string]int{}, active: map[net.Conn]bool{}}
	f.echo()
	f.web(root)
	f.dnsServer()
	f.primary = f.socks("primary")
	f.backup = f.socks("fallback")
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
	template := &x509.Certificate{SerialNumber: big.NewInt(6), Subject: pkix.Name{CommonName: "Mihomet stage6 fixture"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(24 * time.Hour), IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign | x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)}}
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
			go func() { _, _ = io.Copy(remote, c); _ = remote.Close(); close(done) }()
			_, _ = io.Copy(c, remote)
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
	payload := []byte("stage6-actual-core-TCP")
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
	payload := []byte("stage6-actual-core-UDP")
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
secret: stage6-local-secret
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
`, socks, controller, f.dns, measurement, f.primary, second, f.backup)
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
	status, rejectedBody, e := httpRequest(controller, "PUT", "/configs", "Bearer stage6-local-secret", body)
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
	replacement := strings.Replace(base, "rules: [MATCH,DIRECT]", "rules: ['MATCH,DIRECT']", 1) + fmt.Sprintf("external-controller: 127.0.0.1:%d\nsecret: stage6-local-secret\nsocks-port: %d\n", controller, socks)
	p = s.config(filepath.Join(name+"-home", "reload"), replacement)
	body, _ = json.Marshal(map[string]string{"path": p})
	status, b, e := httpRequest(controller, "PUT", "/configs", "Bearer stage6-local-secret", body)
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
			extra = "  include-package: [org.mihomet.stage6.nonexistent]\n"
		}
		controller := freePort()
		text := "mode: rule\nlog-level: debug\nrules: ['MATCH,DIRECT']\n" + fmt.Sprintf("external-controller: 127.0.0.1:%d\nsecret: stage6-local-secret\ntun:\n  enable: true\n  device: MihometStage6\n  stack: gvisor\n  auto-route: false\n  auto-detect-interface: false\n", controller) + extra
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
		f.writeEvidence(s.root)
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
func (f *fixtures) writeEvidence(root string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	writeJSON(filepath.Join(root, "loopback-fixture-evidence.json"), record{"requests": f.requests, "relayHits": f.relayHits, "dnsQueries": f.dnsQueries, "defaultTLSVerificationNeverDisabled": true, "testRootIsExplicitProcessEnv": true, "serverTLSErrors": f.tlsErrors, "stallLifetimes": f.stallLifetimes, "bodyCancelled": f.bodyCancelled})
}
func main() {
	core := flag.String("core", "", "actual core executable")
	hash := flag.String("sha256", "", "expected actual ELF hash")
	root := flag.String("work", "", "owned guest directory")
	version := flag.String("version", "", "local candidate version")
	flag.Parse()
	s := &suite{root: *root, core: *core, version: *version}
	status := 1
	defer func() {
		if e := recover(); e != nil {
			s.note("FAIL", record{"error": fmt.Sprint(e)})
		}
		for _, c := range s.children {
			if !c.stopped {
				_ = c.cmd.Process.Signal(syscall.SIGTERM)
				select {
				case <-c.done:
				case <-time.After(8 * time.Second):
					c.cancel()
					<-c.done
				}
				c.cancel()
				_ = c.log.Close()
				c.stopped = true
				s.note("emergency-child-reap", record{"pid": c.pid, "exitCode": c.cmd.ProcessState.ExitCode(), "reaped": errors.Is(syscall.Kill(c.pid, 0), syscall.ESRCH)})
			}
		}
		writeJSON(filepath.Join(s.root, "result.json"), record{"exitCode": status, "records": s.records, "coreSha256": *hash, "uid": os.Getuid(), "goOS": runtime.GOOS, "goArch": runtime.GOARCH, "probeGoVersion": runtime.Version(), "version": *version})
		os.Exit(status)
	}()
	b, e := os.ReadFile(s.core)
	must(e)
	sum := sha256.Sum256(b)
	s.require(hex.EncodeToString(sum[:]) == *hash, "ELF identity mismatch")
	s.require(os.Getuid() != 0, "must exercise unprivileged shell")
	s.cli()
	s.runtime()
	s.tunPermission()
	http.DefaultTransport.(*http.Transport).CloseIdleConnections()
	status = 0
	s.note("PASS", record{"allOwnedCoreProcessesReaped": true, "standaloneOnly": true})
}
