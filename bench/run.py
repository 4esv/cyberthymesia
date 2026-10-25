#!/usr/bin/env python3
"""run.py --dataset {lme,locomo} --cond {B0,B1,C,D,E} --n 50 --seed S
One JSONL row per question -> results/<run-id>.jsonl. See PREREG.md."""
import argparse, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
import data, llm, judge
import statistics
import cyth_bench as cb

HERE = os.path.dirname(os.path.abspath(__file__))
CAP = 128_000          # context cap, tokens
CHARS_PER_TOK = 4.5    # estimate for B1 truncation (no local tokenizer; measured ~4.57 on LME_S). If the API's
                       # prompt_tokens exceeds CAP the call is redone with a tighter ratio (logged as b1_retries).
MAX_TOOL_CALLS = 8
MAX_HITS = 20

# Identical across conditions. Tools differ only in the `tools` parameter (and its descriptions).
SYSTEM = ("You are an assistant with a long-running conversation history with a user. "
          "Answer the user's question using what that history says, taking the current date into account. "
          "Be concise. If the history does not contain the information needed, say so instead of guessing.")

TOOLS = [
    {"type": "function", "function": {
        "name": "find",
        "description": f"Search the conversation history (case-insensitive substring, or a regex if regex=true). "
                       f"Returns up to {MAX_HITS} matching items, newest first, as 'id | snippet'. Use zoom(id) to read an item in full.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "regex": {"type": "boolean", "description": "treat query as a regex"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "zoom",
        "description": "Return the full text of one history item by id.",
        "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}}},
]

def tool_find(items, query, regex=False):
    try:
        pat = re.compile(query if regex else re.escape(query), re.I)
    except re.error as e:
        return f"error: bad regex: {e}"
    hits = []
    for i in range(len(items) - 1, -1, -1):  # newest first
        m = pat.search(items[i])
        if m:
            hits.append((i, m))
    if not hits:
        return "no matches"
    out = []
    for i, m in hits[:MAX_HITS]:
        t = items[i]
        a = max(0, m.start() - 80); b = min(len(t), m.end() + 120)
        snip = ("..." if a else "") + " ".join(t[a:b].split()) + ("..." if b < len(t) else "")
        out.append(f"{i} | {snip}")
    if len(hits) > MAX_HITS:
        out.append(f"({len(hits)} matches, showing newest {MAX_HITS})")
    return "\n".join(out)

def tool_zoom(items, i):
    try:
        return items[int(i)][:30000]
    except (ValueError, IndexError, TypeError):
        return f"error: no item {i}"

def user_msg(q, history=None):
    s = f"Current date: {q.date}\n\n"
    if history is not None:
        s += f"Conversation history (oldest to newest):\n{history}\n\n"
    return s + f"Question: {q.question}"

def build_history(items, cpt=CHARS_PER_TOK):
    """Whole history, newest kept when truncated to CAP (estimated tokens)."""
    budget = int((CAP - 1000) * cpt)
    kept, n = [], 0
    for t in reversed(items):
        n += len(t) + 1
        if n > budget:
            break
        kept.append(t)
    return "\n".join(reversed(kept)), len(items) - len(kept)

def add(a, b):
    for k in b: a[k] += b[k]

def answer(q, cond):
    usage = {"prompt": 0, "cached": 0, "completion": 0}
    ctx, calls, extra = [], 0, {}
    msgs = [{"role": "system", "content": SYSTEM}]
    if cond == "B0":
        msgs.append({"role": "user", "content": user_msg(q)})
    elif cond == "B1":
        cpt, retries = CHARS_PER_TOK, 0
        while True:
            h, dropped = build_history(q.items, cpt)
            msgs.append({"role": "user", "content": user_msg(q, h)})
            m, u = llm.chat(msgs, tools=None)
            if u["prompt"] <= CAP or retries >= 4:
                break
            cpt *= (CAP - 1500) / u["prompt"]; retries += 1; msgs.pop()
            add(usage, u)  # failed attempt still billed
        extra.update(dropped_items=dropped, b1_retries=retries)
        add(usage, u); ctx.append(u["prompt"])
        return (m.get("content") or "").strip(), usage, ctx, calls, extra
    elif cond in ("D", "E"):
        hid, rec = cb.build(DS, q)          # cached; built beforehand by `python cyth_bench.py <ds>`
        if cond == "D":
            block = rec["block"]
        else:
            block, nitems = cb.header_block(q.items, E_BUDGET, cb.pinned_of(rec["block"]))
            extra["e_items"] = nitems
        extra.update(hid=hid, block_bytes=len(block.encode()))
        msgs.append({"role": "user", "content": block + "\n\n" + user_msg(q)})
        cy = cb.Cyth(hid)
    else:  # C
        msgs.append({"role": "user", "content": user_msg(q)})
    try:
        return _loop(q, cond, msgs, usage, ctx, extra, cy if cond in ("D", "E") else None)
    finally:
        if cond in ("D", "E"):
            cy.close()

def _loop(q, cond, msgs, usage, ctx, extra, cy):
    calls = 0
    tools = TOOLS if cond == "C" else cb.TOOLS if cond in ("D", "E") else None
    while True:
        m, u = llm.chat(msgs, tools=tools if calls < MAX_TOOL_CALLS else None)
        add(usage, u); ctx.append(u["prompt"])
        tcs = m.get("tool_calls") or []
        if not tcs:
            return (m.get("content") or "").strip(), usage, ctx, calls, extra
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": tcs})
        for tc in tcs:
            if calls >= MAX_TOOL_CALLS:
                res = "error: tool budget exhausted; answer now"
            else:
                calls += 1
                try:
                    a = json.loads(tc["function"]["arguments"] or "{}")
                    if cy is not None:
                        res = cb.tool(cy, tc["function"]["name"], a)
                        k = tc["function"]["name"] + (":range" if "-" in str(a.get("ref", "")) else "")
                        extra.setdefault("tool_names", {}); extra["tool_names"][k] = extra["tool_names"].get(k, 0) + 1
                        if res == tc["function"]["name"] + " failed":
                            extra["tool_fail"] = extra.get("tool_fail", 0) + 1
                            extra.setdefault("tool_fail_args", []).append(json.dumps(a, ensure_ascii=False)[:200])
                    elif tc["function"]["name"] == "find":
                        res = tool_find(q.items, str(a.get("query", "")), bool(a.get("regex")))
                    elif tc["function"]["name"] == "zoom":
                        res = tool_zoom(q.items, a.get("id"))
                    else:
                        res = "error: unknown tool"
                except Exception as e:
                    res = f"error: {e}"
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": res})

DS, E_BUDGET = None, None

def e_budget(qs, ds):
    """E's fixed budget: the median of D's view-block bytes over this dataset's pilot sample (per question)."""
    return int(statistics.median(cb.build(ds, q)[1]["bytes"] for q in qs))

def one(q, cond, seed, ds):
    t0 = time.time()
    try:
        ans, usage, ctx, calls, extra = answer(q, cond)
        ok, ju = judge.judge(q, ans)
        err = None
    except Exception as e:
        ans, usage, ctx, calls, extra, ok, ju, err = "", {"prompt": 0, "cached": 0, "completion": 0}, [0], 0, {}, None, \
            {"prompt": 0, "cached": 0, "completion": 0}, str(e)[:300]
    return {"qid": q.qid, "dataset": ds, "qtype": q.stratum, "condition": cond, "seed": seed,
            "model": llm.MODEL, "answer": ans, "gold": q.gold,
            "judge": None if ok is None else ("yes" if ok else "no"),
            "ctx_tokens_mean": round(sum(ctx) / len(ctx), 1), "ctx_tokens_max": max(ctx), "model_calls": len(ctx),
            "tool_calls": calls, "wall_s": round(time.time() - t0, 2),
            "usage": usage, "judge_usage": ju, "error": err, **extra}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=["lme", "locomo"], required=True)
    ap.add_argument("--cond", choices=["B0", "B1", "C", "D", "E"], required=True)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=0, help="replicate label; the API has no seed, so replicates differ by temperature 0.7 sampling only")
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    qs = data.sample(data.load(a.dataset), a.n, a.dataset)
    global DS, E_BUDGET
    DS = a.dataset
    if a.cond == "E":
        E_BUDGET = e_budget(qs, a.dataset)
        print(f"E budget = median D block bytes over the {len(qs)} sampled questions = {E_BUDGET}", file=sys.stderr)
    rid = f"{a.dataset}-{a.cond}-n{a.n}-s{a.seed}"
    path = os.path.join(HERE, "results", rid + ".jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    done = set()
    if os.path.exists(path):
        done = {json.loads(l)["qid"] for l in open(path) if l.strip() and not json.loads(l).get("error")}
        rows = [l for l in open(path) if l.strip() and not json.loads(l).get("error")]
        open(path, "w").writelines(rows)
    todo = [q for q in qs if q.qid not in done]
    t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex, open(path, "a") as f:
        for r in ex.map(lambda q: one(q, a.cond, a.seed, a.dataset), todo):
            f.write(json.dumps(r, ensure_ascii=False) + "\n"); f.flush()
    print(f"{rid}: {len(todo)} questions in {time.time()-t0:.0f}s -> {path}", file=sys.stderr)

if __name__ == "__main__":
    main()
