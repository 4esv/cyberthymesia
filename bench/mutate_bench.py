#!/usr/bin/env python3
"""Mutation check for test_bench.py. Copies the bench sources to a temp dir, applies ONE textual mutant to the copy,
runs the tests there. killed = tests fail on the mutant; survived = tests still pass. The real sources are never touched.
Run: uv run --no-project --with pytest --with numpy python mutate_bench.py"""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = ["cyth_bench.py", "gf.py", "data.py", "llm.py", "test_bench.py"]

# (id, guard, file, old, new)   old must occur exactly once
M = [
 ("M1a", "1 F==E empty", "gf.py", "    if not sc:\n", "    if False:\n"),
 ("M1b", "1 F==E empty", "gf.py", "if s > 0 and i < len(items)", "if s >= 0 and i < len(items)"),
 ("M1c", "1 F==E empty", "gf.py", "b, n = cb.header_block(items, budget, pinned)    # empty", "b, n = cb.header_block(items, budget - 1, pinned)    # empty"),
 ("M1d", "1 F==E empty", "cyth_bench.py", 'E_CONTRACT = """## Memory\nThis conversation', 'E_CONTRACT = """## Memory\nThe conversation'),   # E's own contract drifts; F's path reuses E so F==E still holds -> expected to survive
 ("M1e", "1 F==E empty", "gf.py", "if e < j) for i, es", "if e <= j) for i, es"),
 ("M2a", "2 store==history", "cyth_bench.py", "assert got == items,", "assert sorted(got) == sorted(items),"),
 ("M2b", "2 store==history", "cyth_bench.py", "assert got == items,", "assert len(got) == len(items),"),
 ("M2c", "2 store==history", "cyth_bench.py", "assert got == items,", "assert got[:1] == items[:1],"),
 ("M2d", "2 store==history", "cyth_bench.py", 'ORDER BY seq")]', 'ORDER BY text")]'),
 ("M3a", "3 store path", "cyth_bench.py", "startswith(os.path.realpath(ROOT) + os.sep)", "startswith(os.path.realpath(ROOT))"),
 ("M3b", "3 store path", "cyth_bench.py", "assert os.path.realpath(db).startswith", "assert db.startswith"),
 ("M3c", "3 store path", "cyth_bench.py", '        assert ".cyberthymesia" not in db\n', ""),
 ("M3d", "3 store path", "cyth_bench.py", "assert os.path.realpath(db).startswith(os.path.realpath(ROOT) + os.sep), f\"store outside bench/data: {db}\"\n", ""),
 ("M4a", "4 RRF", "gf.py", "RRF_K, TOPN, DEPTH = 60, 20, 100", "RRF_K, TOPN, DEPTH = 1, 20, 100"),
 ("M4b", "4 RRF", "gf.py", "RRF_K, TOPN, DEPTH = 60, 20, 100", "RRF_K, TOPN, DEPTH = 60, 10, 100"),
 ("M4c", "4 RRF", "gf.py", "RRF_K, TOPN, DEPTH = 60, 20, 100", "RRF_K, TOPN, DEPTH = 60, 20, 50"),
 ("M4d", "4 RRF", "gf.py", "enumerate(idx, 1)", "enumerate(idx, 0)"),
 ("M4e", "4 RRF", "gf.py", "(bm, bm > 0), (dn,", "(bm, bm >= 0), (dn,"),
 ("M4f", "4 RRF", "gf.py", "key=lambda i: (-fused[i], -i))", "key=lambda i: (-fused[i], i))"),
 ("M4g", "4 RRF", "gf.py", "np.lexsort((-np.arange(len(sc)), -sc))", "np.lexsort((np.arange(len(sc)), -sc))"),
 ("M4h", "4 RRF", "gf.py", "(bm, bm > 0), (dn, np.ones(len(dn), bool))", "(bm, bm > 0),"),   # dense list dropped (BM25 only)
 ("M4i", "4 RRF", "gf.py", "fused.get(int(i), 0.0) + 1.0 / (RRF_K + r)", "fused.get(int(i), 0.0) + max(1.0 / (RRF_K + r), fused.get(int(i), 0.0))"),   # max instead of sum
 ("M5a", "5 F score", "gf.py", "math.exp(-(j - e) / TAU)", "math.exp((j - e) / TAU)"),
 ("M5b", "5 F score", "gf.py", "TAU = 10.0", "TAU = 1000.0"),
 ("M5c", "5 F score", "gf.py", "TAU = 10.0", "TAU = 2.0"),
 ("M5d", "5 F score", "gf.py", "sum(math.exp(-(j - e) / TAU) for e in es if e < j)", "max([math.exp(-(j - e) / TAU) for e in es if e < j] or [0.0])"),
 ("M5e", "5 F score", "gf.py", "sorted(sc, key=lambda i: (-sc[i], -i))", "sorted(sc, key=lambda i: (sc[i], -i))"),
 ("M5f", "5 F score", "gf.py", "if n in hot: continue", "pass"),
 ("M5g", "5 F score", "gf.py", 'tail = "</recent>\\n" + pinned\n    room', 'tail = "</recent>\\n"\n    room'),
 ("M5h", "5 F score", "gf.py", "room = budget - len((head + mid).encode()) - len(tail.encode())", "room = budget - len((head + mid).encode())"),
 ("M5i", "5 F score", "gf.py", "        if b <= room: hot[i] = ln; room -= b\n        elif room < 200: break", "        if b <= room: hot[i] = ln\n        elif room < 200: break"),
 ("M5j", "5 F score", "gf.py", "    assert len(block.encode()) <= budget, (len(block.encode()), budget)\n    return block, len(rec), len(hot)", "    return block, len(rec), len(hot)"),
 ("M5k", "5 F score", "gf.py", "        if room >= 200: rec[n] = cb._clip(ln[:-1], room - 1) + \"\\n\"\n        break", "        break"),
 ("M5l", "5 F score", "gf.py", "if n in hot: continue\n        ln = f\"#{n}|{cb._one(items[n])}\\n\"; b = len(ln.encode())\n        if b <= room: rec[n] = ln; room -= b; continue", "if n in hot: continue\n        ln = f\"#{n}|{cb._one(items[n])}\\n\"; b = len(ln.encode())\n        if b <= room: rec[n] = ln; continue"),
]

def main():
    only = set(sys.argv[1:])
    rows = []
    for mid, guard, f, old, new in M:
        if only and mid not in only:
            continue
        with tempfile.TemporaryDirectory() as td:
            for s in SRC:
                shutil.copy(os.path.join(HERE, s), td)
            p = os.path.join(td, f)
            t = open(p).read()
            if t.count(old) != 1:
                rows.append((mid, guard, f"BAD MUTANT ({t.count(old)} matches)", "")); continue
            open(p, "w").write(t.replace(old, new))
            r = subprocess.run([sys.executable, "-m", "pytest", "test_bench.py", "-q", "-x", "-p", "no:cacheprovider"],
                               cwd=td, capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            failed = [l.split("::")[1].split(" ")[0] for l in r.stdout.splitlines() if l.startswith("FAILED")]
            rows.append((mid, guard, "killed" if r.returncode != 0 else "SURVIVED", ",".join(failed)))
        print(*rows[-1], sep=" | ", flush=True)
    k = sum(1 for r in rows if r[2] == "killed")
    print(f"\n{k}/{len(rows)} killed; survived: {[r[0] for r in rows if r[2] != 'killed']}")

if __name__ == "__main__":
    main()
