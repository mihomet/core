// These tests are compiled separately in the pinned Xray module with Go 1.27.
// The client executable retains Mihomo's Go 1.26 and its original dependency graph.
package interop_test

import (
	"bytes"
	"context"
	"crypto/ecdh"
	"crypto/mldsa"
	"crypto/rand"
	"crypto/rsa"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/asn1"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"io"
	"math/big"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	reality "github.com/xtls/reality"
	xreality "github.com/xtls/xray-core/transport/internet/reality"
)

type request struct {
	Address, PublicKey, ShortID, VerifyKey string
	Hybrid                                 bool
}

type result struct {
	Authenticated bool
	HandshakeOK   bool
	Stage         string
	Error         string
}

func runProbe(t *testing.T, input request, certFile string) result {
	t.Helper()
	binary := os.Getenv("REALITY_CLIENT_BINARY")
	if binary == "" {
		t.Fatal("REALITY_CLIENT_BINARY is required; do not skip the interop gate")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	defer cancel()
	command := exec.CommandContext(ctx, binary)
	command.WaitDelay = time.Second
	command.Env = append(os.Environ(), "SSL_CERT_FILE="+certFile, "SSL_CERT_DIR="+t.TempDir())
	data, err := json.Marshal(input)
	if err != nil {
		t.Fatal(err)
	}
	command.Stdin = bytes.NewReader(data)
	var stderr bytes.Buffer
	command.Stderr = &stderr
	output, err := command.Output()
	if err != nil {
		t.Fatalf("probe process failed: %v; %s", err, stderr.String())
	}
	var response result
	if err := json.Unmarshal(output, &response); err != nil {
		t.Fatalf("invalid probe result: %s: %v", output, err)
	}
	if !response.Authenticated && response.Error == "" {
		t.Fatal("rejection requires an error")
	}
	return response
}

func startTarget(t *testing.T, x25519Only bool) (net.Listener, string) {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{
		SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "reality.test"}, DNSNames: []string{"reality.test"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour),
		KeyUsage:    x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, IsCA: true, BasicConstraintsValid: true,
		// REALITY pads its ML-DSA certificate to the target certificate length.
		ExtraExtensions: []pkix.Extension{{Id: asn1.ObjectIdentifier{1, 3, 6, 1, 4, 1, 57264, 1}, Value: make([]byte, 4096)}},
	}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	certFile := filepath.Join(t.TempDir(), "local-target.pem")
	if err := os.WriteFile(certFile, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0600); err != nil {
		t.Fatal(err)
	}
	curves := []tls.CurveID{tls.X25519MLKEM768, tls.X25519}
	if x25519Only {
		curves = []tls.CurveID{tls.X25519}
	}
	listener, err := tls.Listen("tcp", "127.0.0.1:0", &tls.Config{
		Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}},
		MinVersion:   tls.VersionTLS13, MaxVersion: tls.VersionTLS13,
		NextProtos: []string{"h2", "http/1.1"}, CurvePreferences: curves,
	})
	if err != nil {
		t.Fatal(err)
	}
	var workers sync.WaitGroup
	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			conn, err := listener.Accept()
			if err != nil {
				return
			}
			workers.Add(1)
			go func() {
				defer workers.Done()
				defer conn.Close()
				_ = conn.SetDeadline(time.Now().Add(5 * time.Second))
				_ = conn.(*tls.Conn).Handshake()
			}()
		}
	}()
	t.Cleanup(func() { listener.Close(); <-done; workers.Wait() })
	for _, alpn := range []string{"0", "1", "2"} {
		name := listener.Addr().String() + " reality.test " + alpn
		// Local fixture has no post-handshake records; avoid remote discovery workers.
		reality.GlobalPostHandshakeRecordsLens.Store(name, []int{})
		t.Cleanup(func() { reality.GlobalPostHandshakeRecordsLens.Delete(name) })
	}
	return listener, certFile
}

func TestXrayREALITYMLDSAInterop(t *testing.T) {
	serverKey, err := ecdh.X25519().GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	seed, wrongSeed := make([]byte, 32), make([]byte, 32)
	if _, err := rand.Read(seed); err != nil {
		t.Fatal(err)
	}
	if _, err := rand.Read(wrongSeed); err != nil {
		t.Fatal(err)
	}
	key, err := mldsa.NewPrivateKey(mldsa.MLDSA65(), seed)
	if err != nil {
		t.Fatal(err)
	}
	wrongKey, err := mldsa.NewPrivateKey(mldsa.MLDSA65(), wrongSeed)
	if err != nil {
		t.Fatal(err)
	}
	shortID := []byte{1, 2, 3, 4, 5, 6, 7, 8}
	tests := []struct {
		name                                       string
		serverSeed, verifyKey                      []byte
		hybrid, want, targetX25519Only, badShortID bool
		errorContains                              string
	}{
		{"valid ML-DSA", seed, key.PublicKey().Bytes(), true, true, false, false, ""},
		{"valid ML-DSA X25519 target", seed, key.PublicKey().Bytes(), true, true, true, false, ""},
		{"legacy client signed server", seed, nil, true, true, false, false, ""},
		{"legacy client unsigned server", nil, nil, true, true, false, false, ""},
		{"wrong ML-DSA key", seed, wrongKey.PublicKey().Bytes(), true, false, false, false, "x509:"},
		{"missing ML-DSA signature", nil, key.PublicKey().Bytes(), true, false, false, false, "x509:"},
		{"ML-DSA enables modern hybrid share by default", seed, key.PublicKey().Bytes(), false, true, false, false, ""},
		{"ML-DSA default hybrid with X25519 target", seed, key.PublicKey().Bytes(), false, true, true, false, ""},
		{"legacy client without hybrid uses fallback", seed, nil, false, false, false, false, "REALITY authentication failed"},
		{"wrong short ID uses server fallback", seed, key.PublicKey().Bytes(), true, false, false, true, "REALITY authentication failed"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			target, certFile := startTarget(t, tt.targetX25519Only)
			listener, err := net.Listen("tcp", "127.0.0.1:0")
			if err != nil {
				t.Fatal(err)
			}
			config := (&xreality.Config{
				Type: "tcp", Dest: target.Addr().String(), ServerNames: []string{"reality.test"},
				PrivateKey: serverKey.Bytes(), ShortIds: [][]byte{shortID}, Mldsa65Seed: tt.serverSeed,
			}).GetREALITYConfig()
			serverResult := make(chan result, 1)
			done := make(chan struct{})
			go func() {
				defer close(done)
				status := result{Stage: "accept"}
				defer func() { serverResult <- status }()
				conn, err := listener.Accept()
				if err != nil {
					return
				}
				defer conn.Close()
				_ = conn.SetDeadline(time.Now().Add(5 * time.Second))
				status.Stage = "handshake"
				wrapped, err := xreality.Server(conn, config)
				if err != nil {
					status.Error = err.Error()
					return
				}
				status.HandshakeOK = true
				defer wrapped.Close()
				request := make([]byte, len("mihomet-probe"))
				if _, err := io.ReadFull(wrapped, request); err == nil && string(request) == "mihomet-probe" {
					_, err = io.WriteString(wrapped, "xray-authenticated")
					status.Authenticated = err == nil
				}
			}()
			t.Cleanup(func() { listener.Close(); <-done })
			clientShortID := append([]byte(nil), shortID...)
			if tt.badShortID {
				clientShortID[0] ^= 1
			}
			response := runProbe(t, request{
				Address: listener.Addr().String(), PublicKey: base64.RawURLEncoding.EncodeToString(serverKey.PublicKey().Bytes()),
				ShortID: hex.EncodeToString(clientShortID), VerifyKey: base64.RawURLEncoding.EncodeToString(tt.verifyKey), Hybrid: tt.hybrid,
			}, certFile)
			if response.Authenticated != tt.want || response.HandshakeOK != tt.want {
				t.Fatalf("wrong client authentication outcome: %+v; want=%v", response, tt.want)
			}
			if !tt.want && (response.Stage != "handshake" || !strings.Contains(response.Error, tt.errorContains)) {
				t.Fatalf("rejection at wrong stage or cause: %+v; want handshake/%s", response, tt.errorContains)
			}
			select {
			case server := <-serverResult:
				if server.Authenticated != tt.want || server.HandshakeOK != tt.want {
					t.Fatalf("wrong Xray server authentication outcome: %+v; want=%v", server, tt.want)
				}
				if !tt.want && (server.Stage != "handshake" || !strings.Contains(server.Error, "processed invalid connection")) {
					t.Fatalf("server did not reach REALITY handshake: %+v", server)
				}
			case <-time.After(6 * time.Second):
				t.Fatal("Xray server did not terminate after the probe")
			}
		})
	}
	t.Run("trusted ordinary TLS is never a REALITY proxy", func(t *testing.T) {
		target, certFile := startTarget(t, false)
		response := runProbe(t, request{
			Address: target.Addr().String(), PublicKey: base64.RawURLEncoding.EncodeToString(serverKey.PublicKey().Bytes()),
			ShortID: hex.EncodeToString(shortID), VerifyKey: base64.RawURLEncoding.EncodeToString(key.PublicKey().Bytes()), Hybrid: true,
		}, certFile)
		if response.Authenticated || response.HandshakeOK || response.Stage != "handshake" || !strings.Contains(response.Error, "REALITY authentication failed") {
			t.Fatalf("ordinary trusted TLS escaped REALITY authentication: %+v", response)
		}
	})
}
