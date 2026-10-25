import json, glob, os, sys, statistics as st
sys.path.insert(0, "/Users/axel/Code/projects/cyberthymesia/bench")
import llm
R = "/Users/axel/Code/projects/cyberthymesia/bench/results"
def load(f): return {r["qid"]: r for r in map(json.loads, open(f)) if r.strip() if True} if False else {json.loads(l)["qid"]: json.loads(l) for l in open(f) if l.strip()}
def p95(x): x = sorted(x); return x[min(len(x) - 1, int(0.95 * len(x)))]
runs = sorted(glob.glob(R + "/*-[DE]-n50-s*.jsonl"))
for f in runs:
    rid = os.path.basename(f)[:-6]
    A = load(f); ds, cond, n, s = rid.split("-")
    rows = list(A.values())
    ok = [r for r in rows if r["judge"]]
    acc = sum(r["judge"] == "yes" for r in ok) / max(1, len(ok))
    ans = {k: sum(r["usage"][k] for r in rows) for k in ("prompt", "cached", "completion")}
    jud = {k: sum(r["judge_usage"][k] for r in rows) for k in ("prompt", "cached", "completion")}
    line = (f"{rid:22s} n={len(rows)} err={sum(1 for r in rows if r['error'])} acc={acc:.3f} "
            f"ctx_mean={st.mean(r['ctx_tokens_mean'] for r in rows):.0f} ctx_p95={p95([r['ctx_tokens_max'] for r in rows])} "
            f"tools/q={st.mean(r['tool_calls'] for r in rows):.2f} block_bytes_med={st.median(r.get('block_bytes',0) for r in rows):.0f} "
            f"answer$peak={llm.cost(ans):.3f} judge$peak={llm.cost(jud):.3f}")
    cf = f"{R}/{ds}-C-n50-{s}.jsonl"
    if os.path.exists(cf):
        C = load(cf); q = [k for k in A if k in C and A[k]["judge"] and C[k]["judge"]]
        cr = sum(C[k]["judge"] == "yes" and A[k]["judge"] == "no" for k in q)
        rc = sum(C[k]["judge"] == "no" and A[k]["judge"] == "yes" for k in q)
        line += f" | vs C-{s} (n={len(q)}): C-right/{cond}-wrong={cr} {cond}-right/C-wrong={rc} C_acc={sum(C[k]['judge']=='yes' for k in q)/len(q):.3f}"
    print(line)
    types = {}
    for r in ok: types.setdefault(r["qtype"], []).append(r["judge"] == "yes")
    print("   " + "  ".join(f"{k}:{sum(v)}/{len(v)}" for k, v in sorted(types.items())))
# D vs E paired
for f in runs:
    if "-D-" not in f: continue
    e = f.replace("-D-", "-E-")
    if not os.path.exists(e): continue
    D, E = load(f), load(e); q = [k for k in D if k in E and D[k]["judge"] and E[k]["judge"]]
    print(os.path.basename(f)[:-6], "vs E: D-right/E-wrong", sum(D[k]["judge"] == "yes" and E[k]["judge"] == "no" for k in q),
          "E-right/D-wrong", sum(D[k]["judge"] == "no" and E[k]["judge"] == "yes" for k in q))
