#!/usr/bin/env python3
"""Summarise results/*-n50-s*.jsonl: per run, pooled per condition, and paired vs C and vs E.
Scored rows only (warm-up rows, flagged warmup:true, are counted and costed but never scored).
ctx first-call = prompt tokens of the first model call (rows without ctx_first: known only if the question made one call).
ctx all-call mean = call-weighted mean over every model call; all-call p95 = p95 of the per-question max (upper bound on p95 over calls).
Stats: McNemar exact (two-sided) on (qid, seed) pairs, pooled over seeds (replicates of one question are not independent: nominal);
paired bootstrap = 10k cluster resamples of qids (all seeds of a qid move together), 95% percentile CI of the accuracy difference."""
import glob, json, math, os, re, sys, statistics as st
import numpy as np
import llm
HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = ["B0", "B1", "C", "D", "E", "G", "F", "FG"]

def p95(x):
    x = sorted(x); return x[min(len(x) - 1, int(0.95 * len(x)))] if x else float("nan")
def usage(rows, key):
    return {k: sum(r[key][k] for r in rows) for k in ("prompt", "cached", "completion")}
def first(r):
    return r["ctx_first"] if r.get("ctx_first") is not None else (r["ctx_tokens_mean"] if r["model_calls"] == 1 else None)
def mcnemar(b, c):
    n = b + c
    if n == 0: return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(b, c) + 1)) / 2 ** n)

def load_all():
    R = {}
    for f in sorted(glob.glob(os.path.join(HERE, "results/*-n50-s*.jsonl"))):
        ds, cond, _, s = os.path.basename(f)[:-6].split("-")
        R[(ds, cond, int(s[1:]))] = [json.loads(l) for l in open(f) if l.strip()]
    return R

def line(name, rows, nseeds=1):
    sc = [r for r in rows if not r.get("warmup")]; wu = len(rows) - len(sc)
    ok = [r for r in sc if r["judge"]]
    acc = sum(r["judge"] == "yes" for r in ok) / max(1, len(ok))
    f1 = [first(r) for r in sc if first(r) is not None]
    allc = sum(r["ctx_tokens_mean"] * r["model_calls"] for r in sc) / max(1, sum(r["model_calls"] for r in sc))
    tc = [r["tool_calls"] for r in sc]
    u = usage(rows, "usage"); j = usage(rows, "judge_usage"); tot = {k: u[k] + j[k] for k in u}
    usc = {k: sum(r["usage"][k] + r["judge_usage"][k] for r in sc) for k in u}
    return (f"{name:14s} n={len(sc):4d}/{len(ok):4d} err={len(sc)-len(ok):2d} wu={wu:5d} acc={acc:.3f} "
            f"ctx1 {st.mean(f1) if f1 else float('nan'):6.0f}/{p95(f1):6.0f} (k={len(f1)}) ctxAll {allc:6.0f}/{p95([r['ctx_tokens_max'] for r in sc]):6.0f} "
            f"tools/q={st.mean(tc):.2f} zero%={100*sum(t == 0 for t in tc)/len(tc):4.1f} "
            f"$run={llm.cost(tot)/nseeds:.3f} $/scored-q={llm.cost(usc)/max(1,len(sc)):.5f}")

def pairs(R, ds, a, ref):
    """{(qid, seed): (a_correct, ref_correct)} over scored rows with a verdict in both."""
    out = {}
    for (d, c, s), rows in R.items():
        if d != ds or c != a: continue
        other = {r["qid"]: r for r in R.get((ds, ref, s), []) if not r.get("warmup")}
        for r in rows:
            if r.get("warmup") or not r["judge"]: continue
            o = other.get(r["qid"])
            if o and o["judge"]: out[(r["qid"], s)] = (r["judge"] == "yes", o["judge"] == "yes")
    return out

def compare(R, ds, a, ref, B=10000):
    P = pairs(R, ds, a, ref)
    if not P: return None
    b = sum(x and not y for x, y in P.values()); c = sum(y and not x for x, y in P.values())
    byq = {}
    for (q, s), (x, y) in P.items(): byq.setdefault(q, []).append(int(x) - int(y))
    sums = np.array([sum(v) for v in byq.values()], float); cnt = np.array([len(v) for v in byq.values()], float)
    rng = np.random.default_rng(20261024)
    idx = rng.integers(0, len(sums), (B, len(sums)))
    d = sums[idx].sum(1) / cnt[idx].sum(1)
    lo, hi = np.percentile(d, [2.5, 97.5])
    diff = sums.sum() / cnt.sum()
    return f"{a:>2s} vs {ref}: pairs={len(P):3d} diff={100*diff:+5.1f}pt CI95[{100*lo:+5.1f},{100*hi:+5.1f}] {a}-only-right={b:3d} {ref}-only-right={c:3d} McNemar p={mcnemar(b, c):.3f}"

def main():
    R = load_all(); show_runs = "--runs" in sys.argv
    for ds in ("lme", "locomo"):
        conds = [c for c in ORDER if any(k[:2] == (ds, c) for k in R)]
        if not conds: continue
        print(f"\n=== {ds} (ctx tokens: mean/p95; $ = peak price, answer+judge+warm-up) ===")
        if show_runs:
            for c in conds:
                for s in sorted(k[2] for k in R if k[:2] == (ds, c)): print(line(f"{c}-s{s}", R[(ds, c, s)]))
        for c in conds:
            seeds = sorted(k[2] for k in R if k[:2] == (ds, c))
            print(line(f"{c} (s{''.join(map(str, seeds))})", [r for s in seeds for r in R[(ds, c, s)]], len(seeds)))
        for ref in ("C", "E"):
            print(f"-- paired vs {ref}")
            for c in conds:
                if c != ref and c not in ("B0", "B1") and (x := compare(R, ds, c, ref)): print(x)

if __name__ == "__main__":
    main()
