#!/usr/bin/env python3
"""Engine only, text report (uses the network and the lookup cache):
    python3 tests/batch_lookup.py refs.bib [0,5,17]"""
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from bibclean import bibparse as P, config, merge as M  # noqa: E402

house = config.house()
text = open(sys.argv[1], encoding="utf-8").read()
ents = [c for c in P.parse(text) if isinstance(c, P.Entry)]
sel = [int(x) for x in sys.argv[2].split(",")] if len(sys.argv) > 2 else range(len(ents))
for i in sel:
    e = ents[i]
    t = time.time()
    r = M.analyze(e, house, idx=i)
    print(f"\n### [{i}] {e.key} -> {r['proposal']['key']}  status={r['status']}  target={r['target']}  ({time.time()-t:.1f}s)")
    print("   type:", r["type_row"])
    for row in r["rows"]:
        if row["kind"] != "same":
            g = " | ".join(f"{gg['share']:.2f}:" + ",".join(s['source'] for s in gg['sources']) for gg in row["groups"])
            print(f"   {row['kind']:9s} {row['out']:10s} {str(row['orig'])[:55]!s:55s} -> {str(row['prop'])[:60]}   [{g}] {row['reason']}")
    for n in r["notes"]:
        print("   note:", n)
    for q in r["questions"]:
        print("   Q:", q["text"], [o["label"] for o in q["options"]])
