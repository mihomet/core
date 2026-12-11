#!/usr/bin/env python3
"""Inject only deterministic clock/RNG/probe seams into a clean pinned archive."""
from pathlib import Path
import sys

root = Path(sys.argv[1]) / "app/observatory/burst"
replacements = {
    "healthping.go": [
        ('"github.com/xtls/xray-core/common/dice"', '', 1),
        ('*time.Ticker', 'mihometReferenceTicker', 1),
        ('time.NewTicker(interval)', 'mihometReferenceNewTicker(interval)', 1),
        ('<-ticker.C:', '<-ticker.C():', 1),
        ('make([]*time.Timer, 0, count)', 'make([]mihometReferenceTimer, 0, count)', 1),
        ('time.AfterFunc(delay,', 'mihometReferenceAfterFunc(delay,', 1),
        ('dice.RollInt63n(int64(duration))', 'mihometReferenceRoll(int64(duration))', 1),
        ('client := newPingClient(', 'client := mihometReferencePing(', 1),
    ],
    "healthping_result.go": [
        ('time.Now()', 'mihometReferenceNow()', 2),
        ('time.Since(rtt.time)', 'mihometReferenceNow().Sub(rtt.time)', 1),
    ],
}
for name, edits in replacements.items():
    path = root / name
    text = path.read_text()
    for old, new, count in edits:
        if text.count(old) != count:
            raise SystemExit(f"pinned clock seam mismatch: {name}: {old!r}")
        text = text.replace(old, new)
    path.write_text(text)
