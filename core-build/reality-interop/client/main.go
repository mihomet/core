// A standalone probe built in Mihomo's module with its production Go toolchain.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"time"

	"github.com/metacubex/mihomo/adapter/outbound"
	mihotls "github.com/metacubex/mihomo/component/tls"
	"github.com/metacubex/mihomo/log"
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

func probe(input request, response *result) error {
	response.Stage = "parse"
	host, _, err := net.SplitHostPort(input.Address)
	if err != nil || host != "127.0.0.1" {
		return errors.New("probe requires an IPv4 loopback listener")
	}
	config, err := (outbound.RealityOptions{
		PublicKey: input.PublicKey, ShortID: input.ShortID, Mldsa65Verify: input.VerifyKey,
		SupportX25519MLKEM768: input.Hybrid,
	}).Parse()
	if err != nil {
		return err
	}
	if config == nil {
		return errors.New("missing REALITY options")
	}
	fingerprint, ok := mihotls.GetFingerprint("chrome")
	if !ok {
		return errors.New("missing Chrome fingerprint")
	}
	response.Stage = "dial"
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	raw, err := (&net.Dialer{}).DialContext(ctx, "tcp", input.Address)
	if err != nil {
		return err
	}
	defer raw.Close()
	_ = raw.SetDeadline(time.Now().Add(5 * time.Second))
	response.Stage = "handshake"
	conn, err := mihotls.GetRealityConn(ctx, raw, fingerprint, "reality.test", config)
	if err != nil {
		return err
	}
	defer conn.Close()
	response.HandshakeOK = true
	response.Stage = "app_io"
	if _, err := io.WriteString(conn, "mihomet-probe"); err != nil {
		return err
	}
	payload := make([]byte, len("xray-authenticated"))
	if _, err := io.ReadFull(conn, payload); err != nil {
		return err
	}
	if string(payload) != "xray-authenticated" {
		return fmt.Errorf("unexpected application bytes: %q", payload)
	}
	response.Stage = "success"
	return nil
}

func main() {
	log.SetLevel(log.SILENT)
	var input request
	response := result{Stage: "input"}
	err := json.NewDecoder(io.LimitReader(os.Stdin, 16384)).Decode(&input)
	if err == nil {
		err = probe(input, &response)
	}
	response.Authenticated = err == nil
	if err != nil {
		response.Error = err.Error()
	}
	if err := json.NewEncoder(os.Stdout).Encode(response); err != nil {
		panic(err)
	}
}
