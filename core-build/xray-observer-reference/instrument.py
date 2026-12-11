#!/usr/bin/env python3
"""Add scheduling seams only; HTTP probe/ping methods remain unchanged."""
from pathlib import Path
import sys
import hashlib
import json

root=Path(sys.argv[1])
p=root/'app/observatory/observer.go'
s=p.read_text()
for old,new,count in [('time.Sleep(sleepTime)','mihometReferenceBasicSleep(sleepTime)',3),('o.probe(v)','mihometReferenceBasicProbe(o, v)',2)]:
 if s.count(old)!=count:raise SystemExit('pinned basic scheduling source mismatch: '+old)
 s=s.replace(old,new)
p.write_text(s)

p=root/'app/observatory/burst/healthping.go'
s=p.read_text()
old='func (h *HealthPing) doCheck(ctx context.Context, tags []string, duration time.Duration, rounds int) {'
if s.count(old)!=1:raise SystemExit('pinned burst round seam mismatch')
s=s.replace(old,old+'\n defer mihometReferenceRoundDone(ctx,duration)')
p.write_text(s)
