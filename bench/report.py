#!/usr/bin/env python3
"""Summarise results/*.jsonl: accuracy, ctx tokens, tool calls, tokens, cost, wall."""
import glob, json, os, sys, statistics as st
import llm
HERE = os.path.dirname(os.path.abspath(__file__))
def p95(x): x = sorted(x); return x[min(len(x) - 1, int(0.95 * len(x)))]
for f in sorted(glob.glob(os.path.join(HERE, "results/*.jsonl"))):
    R = [json.loads(l) for l in open(f) if l.strip()]
    ok = [r for r in R if r["judge"]]; err = len(R) - len(ok)
    tot = {k: sum(r["usage"][k] + r["judge_usage"][k] for r in R) for k in ("prompt", "cached", "completion")}
    ctx = [r["ctx_tokens_mean"] for r in R]; mx = [r["ctx_tokens_max"] for r in R]
    acc = sum(r["judge"] == "yes" for r in ok) / max(1, len(ok))
    wall = [r["wall_s"] for r in R]
    print(f"{os.path.basename(f)[:-6]:28s} n={len(R)} err={err} acc={acc:.3f} ctx_mean={st.mean(ctx):.0f} "
          f"ctx_p95(max-per-q)={p95(mx)} ctx_max={max(mx)} tools={st.mean(r['tool_calls'] for r in R):.2f} "
          f"tok(in/cached/out)={tot['prompt']}/{tot['cached']}/{tot['completion']} "
          f"cost_peak=${llm.cost(tot):.3f} cost_off=${llm.cost(tot,'offpeak'):.3f} "
          f"wall_mean={st.mean(wall):.1f}s wall_sum={sum(wall):.0f}s")
    types = {}
    for r in ok: types.setdefault(r["qtype"], []).append(r["judge"] == "yes")
    print("   " + "  ".join(f"{k}:{sum(v)}/{len(v)}" for k, v in sorted(types.items())))
