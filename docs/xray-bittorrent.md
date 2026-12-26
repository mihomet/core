# Experimental Xray BitTorrent routing

Revision 1 of `mihomet.routing.xray-bittorrent` adds the predicate
`XRAY-PROTOCOL,bittorrent` in inline rules, logical combinations and sub-rules.
Include the revision in `required-capabilities`. Clients that reject unknown
capability IDs must be updated before distributing this core.

The predicate follows the [Xray handshake checks](https://github.com/XTLS/Xray-core/blob/a4a3dff5b20c2faae567b742c172c7b95e75c083/common/protocol/bittorrent/bittorrent.go).
On TCP, wait at most 200 ms for the 20-byte BitTorrent prefix without consuming
it. A different first byte returns immediately. On UDP, check the initial
datagram of the association for a complete uTP v1 SYN including extensions.
Late or encrypted handshakes, trackers and arbitrary DHT messages may not match.
A peer can send a matching header. Do not use this as an identity check.
Inspection is activated by inline predicates during rule updates. Standalone
rule providers cannot activate it. No destination override is performed.

From the patched upstream tree, run the Go tests and build a host binary.
Then run the loopback check from this repository.

```sh
go test ./tunnel ./rules/... ./constant
go build -o /tmp/mihomo-protocol .
```

```sh
python3 core-build/verify-bittorrent-routing.py /tmp/mihomo-protocol
```

The check uses HTTP CONNECT and SOCKS UDP on loopback. Matching data must
reach the sink unchanged. Near misses must follow the fallback rule.
Android VPN and root TProxy validation remain release prerequisites.
