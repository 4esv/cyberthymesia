"""Conditions D (cyth-tree) and E (header) support. See CONDITIONS.md.

- Adapter: a benchmark history -> Claude Code transcript JSONL (one file per haystack session) -> cyth's own
  syncClaude, into a throwaway store under bench/data/cyth/<hid>/ (asserted; HOME is also pointed there).
- Summaries: cyth's pending() prompts (core/src/leaves.ts, verbatim) answered by deepseek-flash with the
  claude-code adapter's summarizeOne logic, cached on disk by sha256(attempt, prompt).
- View: store.view('claude', 'bench') on a fully drained store, as a new session in a project with history.
- Tools: memory_find / memory_zoom, names, descriptions and failure text as claude-code/hooks/register.ts.
"""
import hashlib, json, os, re, sqlite3, subprocess, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import data, llm

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "data", "cyth")
REPO = os.path.dirname(HERE)
RPC = os.path.join(HERE, "cyth_rpc.ts")
NODE = 512
SUMMARY_MAX_TOKENS = 1024        # claude-code SUMMARY_ASK.maxTokens
SUMMARY_TEMP = 0.7               # same sampling as the answerer; cached, so seeds share summaries
MAX_TRIES = 2                    # SPEC §2 "after two failed tries a node keeps its clipped verbatim text"
LLM_SEM = threading.Semaphore(int(os.environ.get("CYTH_BENCH_LLM", "48")))

# ---------- histories with session boundaries (same order and strings as data.py) ----------

_lme_raw = None
def _lme(qid):
    global _lme_raw
    if _lme_raw is None:
        _lme_raw = {x["question_id"]: x for x in json.load(open(data.LME))}
    return _lme_raw[qid]

def sessions_of(ds, q):
    """[(session_id, [(kind, text, ts_iso)])], oldest first. text == the C/B1 item string."""
    out = []
    if ds == "lme":
        x = _lme(q.qid)
        trip = sorted(zip(x["haystack_dates"], x["haystack_session_ids"], x["haystack_sessions"]),
                      key=lambda p: datetime.strptime(p[0], "%Y/%m/%d (%a) %H:%M"))
        for k, (d, sid, sess) in enumerate(trip):
            t0 = datetime.strptime(d, "%Y/%m/%d (%a) %H:%M")
            msgs = [("user" if m["role"] == "user" else "assistant", f"[{d}] {m['role']}: {m['content']}",
                     (t0 + timedelta(seconds=j)).isoformat() + ".000Z") for j, m in enumerate(sess)]
            out.append((f"{sid}", msgs))
    else:
        ci = int(re.match(r"locomo(\d+)-", q.qid).group(1))
        c = json.load(open(data.LOCOMO))[ci]["conversation"]
        n = sorted(int(m.group(1)) for k in c if (m := re.fullmatch(r"session_(\d+)", k)))
        for i in n:
            d = c[f"session_{i}_date_time"]
            t0 = datetime.strptime(d, "%I:%M %p on %d %B, %Y")
            msgs = []
            for j, t in enumerate(c[f"session_{i}"]):
                s = f"[{d}] {t['speaker']}: {t['text']}"
                if t.get("blip_caption"):
                    s += f" [shares image: {t['blip_caption']}]"
                kind = "user" if t["speaker"] == c["speaker_a"] else "assistant"
                msgs.append((kind, s, (t0 + timedelta(seconds=j)).isoformat() + ".000Z"))
            out.append((f"locomo{ci}-session{i}", msgs))
    flat = [t for _, ms in out for _, t, _ in ms]
    assert flat == q.items, f"adapter item order differs from data.py for {q.qid}"
    return out

def hid_of(sessions):
    return hashlib.sha256(json.dumps(sessions, ensure_ascii=False).encode()).hexdigest()[:16]

# ---------- RPC to cyth core ----------

class Cyth:
    def __init__(self, hid):
        self.dir = os.path.join(ROOT, hid)
        self.home = os.path.join(self.dir, "home")      # CYTH store home
        self.cwd = os.path.join(self.dir, "proj")
        os.makedirs(self.home, exist_ok=True); os.makedirs(self.cwd, exist_ok=True)
        env = dict(os.environ, HOME=self.home, CYTH_HOME=self.home)
        env.pop("CYTH_HIGH", None); env.pop("CYTH_TAIL", None)   # cyth defaults, as-is
        self.p = subprocess.Popen(["node", "--no-warnings", RPC, self.cwd, self.home], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, env=env, cwd=self.cwd)
        self.lock = threading.Lock()
        db = self.call("dbPath")
        assert os.path.realpath(db).startswith(os.path.realpath(ROOT) + os.sep), f"store outside bench/data: {db}"
        assert ".cyberthymesia" not in db
        self.db = db

    def call(self, op, *args):
        with self.lock:
            self.p.stdin.write(json.dumps({"op": op, "args": list(args)}) + "\n"); self.p.stdin.flush()
            r = json.loads(self.p.stdout.readline())
        if not r["ok"]:
            raise RuntimeError(r["error"])
        return r["result"]

    def close(self):
        try:
            self.p.stdin.close(); self.p.wait(10)
        except Exception:
            self.p.kill()

def write_transcripts(cy, sessions):
    tdir = os.path.join(cy.dir, "transcripts"); os.makedirs(tdir, exist_ok=True)
    files, g = [], 0
    for k, (sid, msgs) in enumerate(sessions):
        f = os.path.join(tdir, f"{k:04d}.jsonl")
        with open(f, "w") as fh:
            for kind, text, ts in msgs:
                content = text if kind == "user" else [{"type": "text", "text": text}]
                fh.write(json.dumps({"type": kind, "uuid": f"u{g:06d}", "sessionId": sid, "timestamp": ts,
                                     "cwd": cy.cwd, "message": {"role": kind, "content": content}},
                                    ensure_ascii=False) + "\n")
                g += 1
        files.append(f)
    return files

def ingest(cy, sessions, items):
    st = cy.call("status")
    if st["items"] == 0:
        for f in write_transcripts(cy, sessions):
            cy.call("syncClaude", f)
        st = cy.call("status")
    con = sqlite3.connect(f"file:{cy.db}?mode=ro", uri=True)
    got = [r[0] for r in con.execute("SELECT text FROM items ORDER BY seq")]
    con.close()
    assert got == items, f"store items differ from history: {len(got)} vs {len(items)}"
    return st

# ---------- summaries (claude-code summarizeOne, answered by deepseek-flash) ----------

_cache_lock = threading.Lock()
def _cache():
    os.makedirs(ROOT, exist_ok=True)
    c = sqlite3.connect(os.path.join(ROOT, "summaries.sqlite"), check_same_thread=False)
    c.execute("CREATE TABLE IF NOT EXISTS s (key TEXT PRIMARY KEY, reply TEXT, usage TEXT, model TEXT, ts REAL)")
    return c
_CACHE = None

def complete(prompt, attempt):
    """Cached single-prompt completion. Returns (text, usage, was_cached)."""
    global _CACHE
    with _cache_lock:
        if _CACHE is None:
            _CACHE = _cache()
        key = hashlib.sha256(f"{llm.MODEL}\0{attempt}\0{prompt}".encode()).hexdigest()
        r = _CACHE.execute("SELECT reply, usage FROM s WHERE key = ?", (key,)).fetchone()
    if r:
        return r[0], json.loads(r[1]), True
    with LLM_SEM:
        m, u = llm.chat([{"role": "user", "content": prompt}], temperature=SUMMARY_TEMP, max_tokens=SUMMARY_MAX_TOKENS)
    text = m.get("content") or ""
    with _cache_lock:
        _CACHE.execute("INSERT OR REPLACE INTO s VALUES (?,?,?,?,?)", (key, text, json.dumps(u), llm.MODEL, time.time()))
        _CACHE.commit()
    return text, u, False

def _flat(t):
    return re.sub(r"\s*\n\s*", " ", t.strip())

def summarize_one(cy, ref, prompt, attempt, acc):
    """Mirror of claude-code/hooks/register.ts summarizeOne. Returns outcome label."""
    raw, u, hit = complete(prompt, attempt)
    acc.append((u, hit))
    text = _flat(raw)
    if text == "":
        return "empty"
    n = len(text.encode())
    if n > NODE:
        raw2, u2, hit2 = complete(f"{prompt}\n\n{text}\n\nToo long: {n} bytes, limit {NODE}. Cut the least valuable items.", attempt)
        acc.append((u2, hit2))
        text = _flat(raw2)
        if text == "":
            return "empty"
        if len(text.encode()) > NODE:
            return "too_long"          # adapter returns false without put(): core's tries is not incremented
    return "put_ok" if cy.call("put", ref, text) else "put_rejected"

def _level(ref):
    m = re.fullmatch(r"#(\d+)-(\d+)", ref)
    return 0 if not m else (int(m.group(2)) - int(m.group(1)) + 1).bit_length() - 1

def drain(cy, workers=8):
    """Level by level (children before parents, as pending()'s ORDER BY l ASC gives), until nothing is pending
    or every pending node has had MAX_TRIES attempts."""
    tries, outcomes, acc = {}, {}, []
    with ThreadPoolExecutor(workers) as ex:
        while True:
            jobs = [j for j in cy.call("pending", 1_000_000) if tries.get(j["ref"], 0) < MAX_TRIES]
            if not jobs:
                break
            lv = min(_level(j["ref"]) for j in jobs)
            jobs = [j for j in jobs if _level(j["ref"]) == lv]
            for j in jobs:
                tries[j["ref"]] = tries.get(j["ref"], 0) + 1
            for o in ex.map(lambda j: summarize_one(cy, j["ref"], j["prompt"], tries[j["ref"]], acc), jobs):
                outcomes[o] = outcomes.get(o, 0) + 1
    tot = {"prompt": 0, "cached": 0, "completion": 0}; new = dict(tot); calls = [0, 0]
    for u, hit in acc:
        for k in tot:
            tot[k] += u[k]
            if not hit: new[k] += u[k]
        calls[hit] += 1
    return {"outcomes": outcomes, "calls_new": calls[0], "calls_cached": calls[1],
            "usage_onetime": tot, "usage_new_this_run": new, "retries_by_node": sum(1 for v in tries.values() if v > 1)}

# ---------- build per history ----------

VIEW_SESSION = "bench-answer"

def build(ds, q, drain_summaries=True):
    """Ingest + drain + view for q's history. Cached in bench/data/cyth/<hid>/view.json.
    drain_summaries=False (LME test, conditions E/FG only: a drain costs ~$0.25 per history): ingest + view with no
    model summaries (pins come from sync, not from summaries); cached apart as view.nodrain.json."""
    sessions = sessions_of(ds, q)
    hid = hid_of(sessions)
    vf = os.path.join(ROOT, hid, "view.json" if drain_summaries else "view.nodrain.json")
    if os.path.exists(vf):
        return hid, json.load(open(vf))
    cy = Cyth(hid)
    try:
        st0 = ingest(cy, sessions, q.items)
        t0 = time.time()
        sm = drain(cy) if drain_summaries else {"outcomes": {}, "calls_new": 0, "calls_cached": 0, "retries_by_node": 0,
                                                "usage_onetime": {"prompt": 0, "cached": 0, "completion": 0},
                                                "usage_new_this_run": {"prompt": 0, "cached": 0, "completion": 0}}
        v = cy.call("view", "claude", VIEW_SESSION)
        st = cy.call("status")
        ver = cy.call("verify")
        con = sqlite3.connect(f"file:{cy.db}?mode=ro", uri=True)
        src = dict(con.execute("SELECT source, COUNT(*) FROM nodes GROUP BY source").fetchall())
        pins = dict(con.execute("SELECT kind, COUNT(*) FROM pins WHERE resolved = 0 GROUP BY kind").fetchall())
        con.close()
        rec = {"hid": hid, "dataset": ds, "items": st0["items"], "sessions": len(sessions), "block": v["block"],
               "bytes": v["bytes"], "viewEnd": v["viewEnd"], "parts": v["block"].count("\n#"),
               "status": st, "verify": ver, "node_sources": src, "open_pins": pins,
               "summary": sm, "drain_s": round(time.time() - t0, 1)}
    finally:
        cy.close()
    json.dump(rec, open(vf, "w"), ensure_ascii=False, indent=1)
    return hid, rec

# ---------- answer-time tools ----------

# Verbatim from claude-code/hooks/register.ts TOOLS (memory_pin/unpin/pins not offered: the bench budget is find+zoom).
TOOLS = [
    {"type": "function", "function": {
        "name": "memory_zoom",
        "description": "Open a memory ref: #a-b gives its two halves, #n the item whole (paged; #n@offset continues).",
        "parameters": {"type": "object", "properties": {"ref": {"type": "string", "description": "#a-b, #n or #n@offset"}},
                       "required": ["ref"]}}},
    {"type": "function", "function": {
        "name": "memory_find",
        "description": "Full-text search over every item of the project's history, verbatim, newest first.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "regex": {"type": "boolean", "description": "treat query as a regex"}},
            "required": ["query"]}}},
]

def tool(cy, name, a):
    """Mirror of the adapter: success -> core's text; any core error -> the hook's deny text."""
    try:
        if name == "memory_zoom":
            return cy.call("zoom", str(a.get("ref")))
        if name == "memory_find":
            return cy.call("search", str(a.get("query")), a.get("regex") is True)
    except Exception:
        return f"{name} failed"
    return "error: unknown tool"

# ---------- E: header (pins + decisions + last N items, fixed byte budget) ----------

E_CONTRACT = """## Memory
This conversation keeps one log of every message, verbatim. <recent> shows the newest
items of that log, oldest first, one line per item: `#n|...` is item n. A line ending
in … is clipped; zoom it to read it whole. Older items are not shown here.
- The latest word on a thing is the truth. Before you answer about anything past,
  find it with memory_find and zoom until you have it whole.
- memory_zoom(ref): #n gives item n whole (paged: #n@offset).
- memory_find(query): full-text search over every item, newest first."""

def _one(s):
    return " ".join(s.split())

def _clip(s, n):
    b = s.encode()
    if len(b) <= n: return s
    return b[:max(0, n - 3)].decode("utf8", "ignore") + "…"

def header_block(items, budget, pinned=""):
    """E block <= budget bytes: contract, <recent> with the newest whole items that fit (the next older item
    clipped into what is left, if >= 200 bytes), then the same <pinned> block D shows (empty when none)."""
    head = E_CONTRACT + "\n\n<recent>\n"; tail = "</recent>\n" + pinned
    room = budget - len(head.encode()) - len(tail.encode())
    lines = []
    for n in range(len(items) - 1, -1, -1):
        ln = f"#{n}|{_one(items[n])}\n"
        b = len(ln.encode())
        if b <= room:
            lines.append(ln); room -= b; continue
        if room >= 200:
            lines.append(_clip(ln[:-1], room - 1) + "\n")
        break
    block = head + "".join(reversed(lines)) + tail
    assert len(block.encode()) <= budget, (len(block.encode()), budget)
    return block, len(lines)

def pinned_of(block):
    i = block.find("</memory>\n")
    return block[i + len("</memory>\n"):] if i >= 0 else ""

if __name__ == "__main__":
    import sys
    for ds in sys.argv[1:]:
        qs = data.sample(data.load(ds), 50, ds)
        uniq = {}
        for q in qs:
            uniq.setdefault(tuple(q.items), q)
        t0 = time.time()
        with ThreadPoolExecutor(int(os.environ.get("CYTH_BENCH_HIST", "12"))) as ex:
            for hid, r in ex.map(lambda q: build(ds, q), uniq.values()):
                print(f"{ds} {hid} items={r['items']} bytes={r['bytes']} parts={r['parts']} pending_left={r['status']['pending']} "
                      f"pins={r['open_pins']} outcomes={r['summary']['outcomes']} verify={r['verify']['ok']}", flush=True)
        print(f"{ds}: {len(uniq)} histories in {time.time()-t0:.0f}s", flush=True)
