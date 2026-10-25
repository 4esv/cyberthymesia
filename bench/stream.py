#!/usr/bin/env python3
"""Stream replay (PREREG dataset 3, H5). See the STREAM section of CONDITIONS.md-style notes printed by --help.

K LongMemEval_S histories -> all their haystack sessions merged in date order (stable by history) -> ONE stream of
items replayed one by one through a simulated agent context with a fixed cap. Per condition the simulated context is:
  C / G      : SYSTEM + that condition's tool schemas + newest whole items filling E_BUDGET bytes (verbatim tail)
  E          : SYSTEM + cyth tool schemas + E block (cb.header_block over the stream so far; its <recent> is the tail)
  F / FG     : same with gf.header_hot; use-history = SYNTHETIC oracle events (see below). F and FG differ only in `find`,
               so one column.
  D          : SYSTEM + cyth tool schemas + cyth view at the last compaction point + verbatim items since; a compaction
               fires when that would exceed the cap. The view is cyth's real store.view() over a store fed with the stream.
               Summaries come ONLY from bench/data/cyth/summaries.sqlite (cache-only drain; a miss leaves the node
               pending, nothing is generated). If any node is still pending at a compaction point, D is UNAVAILABLE there
               and the column is reported as D* = the same view with the unsummarised nodes as cyth shows them undrained.
Sizes are chars / 4.5 (run.py CHARS_PER_TOK), no tokenizer, no API. Deterministic: the same inputs give the same table.

Synthetic F use-history: when a question becomes askable (its evidence session is in the stream), its evidence items get an
event at that question's index (what an oracle zoom would record). It only exercises F's header_hot at scale; F's size
is budget-bound either way.

--qa N: ask up to N askable questions, once each, at the first checkpoint after their evidence arrived, condition E only,
against the cyth store as it is at that checkpoint. API spend is tracked from response usage at DATA.md peak prices and
the run aborts above --cap-usd (default 1.00)."""
import argparse, hashlib, json, os, shutil, sqlite3, sys, time
from datetime import datetime
import data, llm, judge
import cyth_bench as cb
import gf

HERE = os.path.dirname(os.path.abspath(__file__))
CPT = 4.5                  # chars per token, as run.py
CAP_TOK = 32_000
E_BUDGET = 19285           # CONDITIONS.md: LME pilot budget (median D block bytes), same for E/F
STEP = 250                 # checkpoint every STEP items

# ---------- stream ----------
def load_stream(k):
    qs = [q for q in data.sample(data.load("lme"), 50, "lme") if "|abs" not in q.stratum][:k]
    sess = []     # (dt, hist, sid, items, is_evidence)
    for h, q in enumerate(qs):
        x = cb._lme(q.qid)
        ev = set(x["answer_session_ids"])
        trip = sorted(zip(x["haystack_dates"], x["haystack_session_ids"], x["haystack_sessions"]),
                      key=lambda p: datetime.strptime(p[0], "%Y/%m/%d (%a) %H:%M"))
        for d, sid, s in trip:
            sess.append((datetime.strptime(d, "%Y/%m/%d (%a) %H:%M"), h, sid,
                         [(m["role"], f"[{d}] {m['role']}: {m['content']}") for m in s], sid in ev))
    sess.sort(key=lambda s: (s[0], s[1]))                     # stable: date, then history
    items, ev_pos = [], [[] for _ in qs]
    for dt, h, sid, its, is_ev in sess:
        for role, t in its:
            if is_ev: ev_pos[h].append(len(items))
            items.append((role, t))
    return qs, items, ev_pos

# ---------- cyth store fed with the stream ----------
def fresh_cyth(tag):
    d = os.path.join(cb.ROOT, f"stream-{tag}")
    assert os.path.realpath(d).startswith(os.path.realpath(cb.ROOT) + os.sep) and ".cyberthymesia" not in d
    shutil.rmtree(d, ignore_errors=True)
    return cb.Cyth(f"stream-{tag}")

class Feed:
    """One growing Claude Code transcript (one session) synced into the store; asserts store items == stream prefix."""
    def __init__(self, cy, items):
        self.cy, self.items, self.n = cy, items, 0
        os.makedirs(os.path.join(cy.dir, "transcripts"), exist_ok=True)
        self.f = os.path.join(cy.dir, "transcripts", "stream.jsonl")
        open(self.f, "w").close()
    def sync(self, upto):
        if upto <= self.n: return
        with open(self.f, "a") as fh:
            for g in range(self.n, upto):
                role, t = self.items[g]
                s = g; ts = f"2024-01-{1 + s // 86400:02d}T{(s % 86400) // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}.000Z"
                content = t if role == "user" else [{"type": "text", "text": t}]
                fh.write(json.dumps({"type": "user" if role == "user" else "assistant", "uuid": f"u{g:07d}", "sessionId": "stream",
                                     "timestamp": ts, "cwd": self.cy.cwd, "message": {"role": "user" if role == "user" else "assistant",
                                     "content": content}}, ensure_ascii=False) + "\n")
        self.cy.call("syncClaude", self.f)
        self.n = upto
        cb.ingest(self.cy, None, [t for _, t in self.items[:upto]])    # status.items > 0 -> only the equality assertion runs

class Miss(Exception): pass
_ro = None
def cache_only_complete(prompt, attempt):
    global _ro
    if _ro is None:
        _ro = sqlite3.connect(f"file:{os.path.join(cb.ROOT, 'summaries.sqlite')}?mode=ro", uri=True, check_same_thread=False)
    key = hashlib.sha256(f"{llm.MODEL}\0{attempt}\0{prompt}".encode()).hexdigest()
    r = _ro.execute("SELECT reply, usage FROM s WHERE key = ?", (key,)).fetchone()
    if not r: raise Miss()
    return r[0], json.loads(r[1]), True

def cache_only_drain(cy):
    """Like cb.drain but a cache miss leaves the node pending; no API call is possible (cb.complete is replaced)."""
    old = cb.complete; cb.complete = cache_only_complete
    tries, missed, hits = {}, set(), 0
    try:
        while True:
            jobs = [j for j in cy.call("pending", 1_000_000) if j["ref"] not in missed and tries.get(j["ref"], 0) < cb.MAX_TRIES]
            if not jobs: break
            lv = min(cb._level(j["ref"]) for j in jobs)
            for j in [j for j in jobs if cb._level(j["ref"]) == lv]:
                tries[j["ref"]] = tries.get(j["ref"], 0) + 1
                try:
                    hits += cb.summarize_one(cy, j["ref"], j["prompt"], tries[j["ref"]], []) == "put_ok"
                except Miss:
                    missed.add(j["ref"])
    finally:
        cb.complete = old
    return {"put": hits, "missed": len(missed), "pending": cy.call("status")["pending"]}

# ---------- sizes ----------
import run
BASE = {"C": len(run.SYSTEM) + len(json.dumps(run.TOOLS)), "G": len(run.SYSTEM) + len(json.dumps(run.TOOLS_G))}
BASE_CY = len(run.SYSTEM) + len(json.dumps(cb.TOOLS))

def tail_bytes(texts, budget):
    out, n = [], 0
    for t in reversed(texts):
        n += len(t.encode()) + 1
        if n > budget: break
        out.append(t)
    return "\n".join(reversed(out))

def tok(chars): return round(chars / CPT)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--k", type=int, default=20)
    ap.add_argument("--qa", type=int, default=0)
    ap.add_argument("--cap-usd", type=float, default=1.00)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    t0 = time.time()
    qs, items, ev_pos = load_stream(a.k)
    N = len(items); texts = [t for _, t in items]
    ev_end = [max(p) if p else None for p in ev_pos]
    print(f"stream: K={a.k} histories, {N} items, {tok(sum(map(len, texts)))} tokens raw, cap {CAP_TOK}; load {time.time()-t0:.0f}s", file=sys.stderr)

    spend = {"usd": 0.0, "calls": 0}
    real_chat = llm.chat
    def chat(*args, **kw):
        if spend["usd"] > a.cap_usd:
            raise SystemExit(f"ABORT: spend ${spend['usd']:.4f} above cap ${a.cap_usd}")
        m, u = real_chat(*args, **kw)
        spend["usd"] += llm.cost(u, "peak"); spend["calls"] += 1
        return m, u
    llm.chat = chat

    cy = fresh_cyth(f"k{a.k}"); feed = Feed(cy, items)
    rows, arrived, asked, events, qa = [], [], set(), {}, []
    d_base, d_since, d_ok = None, 0, []          # D state: chars of view at last compaction (None = none yet), chars since
    d_fixed = BASE_CY
    pinned_now = ""
    try:
        for pos in range(1, N + 1):
            d_since += len(texts[pos - 1]) + 1
            cur = (d_base or 0) + d_since + d_fixed
            if tok(cur) > CAP_TOK:                                  # compaction point: rebuild D's view
                feed.sync(pos)
                dr = cache_only_drain(cy)
                v = cy.call("view", "claude", f"comp-{pos}")
                d_base, d_since = len(v["block"]), 0
                d_ok.append({"pos": pos, "view_chars": d_base, "view_tok": tok(d_base), "available": dr["pending"] == 0, **dr})
                print(f"compaction at item {pos}: view {tok(d_base)} tok, pending {dr['pending']} (put {dr['put']}, missed {dr['missed']})", file=sys.stderr)
            if pos % STEP and pos != N: continue
            # ---- checkpoint ----
            feed.sync(pos)
            v = cy.call("view", "claude", f"ck-{pos}")
            pinned_now = cb.pinned_of(v["block"])
            askable = [i for i, e in enumerate(ev_end) if e is not None and e < pos]
            for i in askable:                                        # synthetic oracle events (F only), question order = arrival order
                if i not in arrived:
                    for g in ev_pos[i]: events.setdefault(g, []).append(len(arrived))
                    arrived.append(i)
            ev, j = events, len(arrived)
            eb, en = cb.header_block(texts[:pos], E_BUDGET, pinned_now)
            fb, fn, fh = gf.header_hot(texts[:pos], E_BUDGET, pinned_now, ev, j)
            tail = tail_bytes(texts[:pos], E_BUDGET)
            d_ctx = (d_base or 0) + d_since + d_fixed if d_base is not None else None
            row = {"items": pos, "raw_tok": tok(sum(map(len, texts[:pos]))),
                   "C": tok(BASE["C"] + len(tail)), "G": tok(BASE["G"] + len(tail)),
                   "E": tok(BASE_CY + len(eb)), "F": tok(BASE_CY + len(fb)), "F_hot_items": fh,
                   "D": tok(d_ctx) if d_ctx is not None else tok(sum(map(len, texts[:pos])) + d_fixed),   # before the first compaction D = raw chat
                   "D_view_now": tok(BASE_CY + len(v["block"])), "D_available": (d_ok[-1]["available"] if d_ok else None),
                   "askable_q": len(askable)}
            rows.append(row)
            # ---- QA smoke: E only ----
            for i in askable:
                if i in asked or len(asked) >= a.qa: continue
                asked.add(i); q = qs[i]
                msgs = [{"role": "system", "content": run.SYSTEM},
                        {"role": "user", "content": eb + "\n\n" + run.user_msg(q)}]
                usage, ctx, extra = {"prompt": 0, "cached": 0, "completion": 0}, [], {}
                t1 = time.time()
                try:
                    ans, usage, ctx, calls, extra = run._loop(q, "E", msgs, usage, ctx, extra, cy)
                    ok, ju = judge.judge(q, ans); err = None
                except SystemExit: raise
                except Exception as e:
                    ans, ok, calls, err = "", None, 0, str(e)[:300]
                qa.append({"qid": q.qid, "qtype": q.stratum, "stream_pos": pos, "evidence_end": ev_end[i], "judge": None if ok is None else bool(ok),
                           "answer": ans[:200], "gold": str(q.gold)[:120], "tool_calls": calls, "ctx_first": ctx[0] if ctx else None,
                           "est_first_tok": tok(len(msgs[0]["content"]) + len(msgs[1]["content"])), "wall_s": round(time.time() - t1, 1), "error": err})
                print(f"  QA {q.qid} @item {pos}: judge={qa[-1]['judge']} calls={calls} ctx_first={qa[-1]['ctx_first']} spend=${spend['usd']:.4f}", file=sys.stderr)
    finally:
        cy.close(); llm.chat = real_chat
    res = {"k": a.k, "items": N, "cap_tok": CAP_TOK, "step": STEP, "e_budget_bytes": E_BUDGET, "rows": rows, "compactions": d_ok,
           "d_available_any": any(c["available"] for c in d_ok), "qa": qa, "spend_usd_peak": round(spend["usd"], 4), "api_calls": spend["calls"],
           "table_sha": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16]}
    out = a.out or os.path.join(HERE, "results", f"stream-k{a.k}-qa{a.qa}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(res, open(out, "w"), indent=1)
    print(f"done in {time.time()-t0:.0f}s -> {out}; table_sha={res['table_sha']} spend=${spend['usd']:.4f}", file=sys.stderr)
    cols = ["items", "raw_tok", "C", "G", "E", "F", "D", "D_view_now"]
    print("\t".join(cols))
    idx = sorted({0, len(rows) // 4, len(rows) // 2, 3 * len(rows) // 4, len(rows) - 1})
    for i in idx: print("\t".join(str(rows[i][c]) for c in cols))

if __name__ == "__main__":
    main()
