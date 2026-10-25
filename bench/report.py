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

# ---------- stage 1 (A1): test-split runs, results/<ds>-<cond>-test-s0.jsonl ----------

def wilson(k, n, z=1.96):
    if n == 0: return (float("nan"), float("nan"))
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h

def load_test():
    R = {}
    for f in sorted(glob.glob(os.path.join(HERE, "results/*-test-s*.jsonl"))):
        ds, cond, _, s = os.path.basename(f)[:-6].split("-")
        R[(ds, cond, int(s[1:]))] = [json.loads(l) for l in open(f) if l.strip()]
    return R

def holm(ps):
    """Holm step-down adjusted p-values for a dict name -> p."""
    order = sorted(ps, key=ps.get); m = len(order); out = {}; run = 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (m - i) * ps[k])); out[k] = run
    return out

def boot(P, B=10000):
    byq = {}
    for (q, s), (x, y) in P.items(): byq.setdefault(q, []).append(int(x) - int(y))
    sums = np.array([sum(v) for v in byq.values()], float); cnt = np.array([len(v) for v in byq.values()], float)
    idx = np.random.default_rng(20261025).integers(0, len(sums), (B, len(sums)))
    d = sums[idx].sum(1) / cnt[idx].sum(1)
    return sums.sum() / cnt.sum(), *np.percentile(d, [2.5, 97.5])

def test_table(R, ds, rows_by_cond, label=None):
    out = []
    for c, rows in rows_by_cond.items():
        sc = [r for r in rows if not r.get("warmup")]; ok = [r for r in sc if r["judge"]]
        k = sum(r["judge"] == "yes" for r in ok); lo, hi = wilson(k, len(ok))
        f1 = [first(r) for r in sc if first(r) is not None]
        allc = sum(r["ctx_tokens_mean"] * r["model_calls"] for r in sc) / max(1, sum(r["model_calls"] for r in sc))
        tc = [r["tool_calls"] for r in sc]
        tot = usage(rows, "usage"); tj = usage(rows, "judge_usage"); tt = {x: tot[x] + tj[x] for x in tot}
        out.append(dict(cond=c, n=len(sc), err=len(sc) - len(ok), k=k, acc=k / max(1, len(ok)), lo=lo, hi=hi,
                        c1m=st.mean(f1), c1p=p95(f1), cam=allc, cap=p95([r["ctx_tokens_max"] for r in sc]),
                        tpq=st.mean(tc), zero=100 * sum(t == 0 for t in tc) / len(tc), wu=len(rows) - len(sc),
                        peak=llm.cost(tt, "peak"), off=llm.cost(tt, "offpeak")))
    return out

def stage1():
    R = load_test(); S = {}
    for ds in ("lme", "locomo"):
        conds = [c for c in ORDER if (ds, c, 0) in R]
        if not conds: continue
        print(f"\n=== {ds} TEST, seed 0 (ctx tokens mean/p95; cost = answer+judge+warm-up, peak / off-peak) ===")
        print(f"{'cond':4s} {'n':>5s} {'err':>3s} {'acc':>6s} {'Wilson95':>15s} {'ctx1 mean/p95':>14s} {'ctxAll mean/p95':>16s} {'tools/q':>7s} {'zero%':>6s} {'warmup':>6s} {'$peak':>7s} {'$off':>7s}")
        T = test_table(R, ds, {c: R[(ds, c, 0)] for c in conds})
        for t in T:
            print(f"{t['cond']:4s} {t['n']:5d} {t['err']:3d} {t['acc']:6.3f} [{t['lo']:.3f},{t['hi']:.3f}] {t['c1m']:6.0f}/{t['c1p']:6.0f} {t['cam']:7.0f}/{t['cap']:7.0f} {t['tpq']:7.2f} {t['zero']:6.1f} {t['wu']:6d} {t['peak']:7.3f} {t['off']:7.3f}")
        best = max(T, key=lambda t: t["acc"])["cond"]
        print(f"most accurate: {best}")
        P = {}
        for c in conds:
            for ref in dict.fromkeys(["D", best]):
                if c == ref or ref not in conds: continue
                p = pairs(R, ds, c, ref)
                if not p: continue
                b = sum(x and not y for x, y in p.values()); cc = sum(y and not x for x, y in p.values())
                d, lo, hi = boot(p)
                P[(c, ref)] = (len(p), b, cc, mcnemar(b, cc), d, lo, hi)
        print("-- paired (a vs ref): pairs, a-only-right, ref-only-right, McNemar p, diff [paired bootstrap 95% CI]")
        for (c, ref), (n, b, cc, p, d, lo, hi) in P.items():
            print(f"{c:>2s} vs {ref:<2s}: n={n:4d} {b:3d}/{cc:3d} p={p:.4f} diff={100*d:+5.1f}pt [{100*lo:+5.1f},{100*hi:+5.1f}]")
        S[ds] = (T, P, best, conds)
        # per question type
        types = sorted({r["qtype"] for r in R[(ds, conds[0], 0)]})
        print("-- per question type: accuracy (n) by condition")
        print(f"{'type':28s} " + " ".join(f"{c:>9s}" for c in conds))
        for ty in types:
            cells = []
            for c in conds:
                sc = [r for r in R[(ds, c, 0)] if r["qtype"] == ty and not r.get("warmup") and r["judge"]]
                cells.append(f"{sum(r['judge']=='yes' for r in sc)/max(1,len(sc)):.3f}({len(sc)})")
            print(f"{ty:28s} " + " ".join(f"{x:>9s}" for x in cells))
    # S1 / S2 per dataset family, Holm over the family
    print("\n=== S1 / S2 (A1) ===")
    print("S1: some design in {E,F,FG} is at least as accurate as D (one-sided: NOT inferior). Test per dataset: designs' McNemar vs D; S1 fails for a design only if D is significantly better.")
    print("S2: that design is within 3 points of the most accurate condition (or is it).")
    fam = {}
    for ds, (T, P, best, conds) in S.items():
        acc = {t["cond"]: t["acc"] for t in T}
        for c in ("E", "F", "FG"):
            if c in acc and (c, "D") in P:
                n, b, cc, p, d, lo, hi = P[(c, "D")]
                fam[f"S1:{ds}:{c}"] = p      # H0: c no better/no worse -> two-sided McNemar p of difference
    for ds, (T, P, best, conds) in S.items():
        acc = {t["cond"]: t["acc"] for t in T}
        cand = [c for c in ("E", "F", "FG") if c in acc]
        if "D" in acc:
            ok1 = [c for c in cand if acc[c] >= acc["D"] or not (P[(c, "D")][3] < 0.05 and P[(c, "D")][4] < 0)]
            print(f"{ds}: acc D={acc['D']:.3f}; " + ", ".join(f"{c}={acc[c]:.3f}" for c in cand) + f"; non-inferior-to-D (point estimate >= D, or not significantly worse): {ok1}")
        else:
            print(f"{ds}: no D run (S1 untestable here)")
        gap = {c: acc[best] - acc[c] for c in cand}
        print(f"{ds}: most accurate {best} ({acc[best]:.3f}); gap to best: " + ", ".join(f"{c}={100*g:.1f}pt" for c, g in gap.items()) +
              f"; within 3pt: {[c for c, g in gap.items() if g <= 0.03]}")
    if fam:
        adj = holm(fam)
        print("Holm-adjusted two-sided McNemar p of (design vs D), family = all S1 comparisons:")
        for k in fam: print(f"  {k}: raw p={fam[k]:.4f} holm p={adj[k]:.4f}")

def main():
    if "--stage1" in sys.argv: return stage1()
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
