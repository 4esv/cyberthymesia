"""Conditions G (hybrid find), F (hot-path header) and FG. See CONDITIONS.md (unit 3).
Local embeddings only (fastembed + ONNX, BAAI/bge-small-en-v1.5), cached on disk under bench/data/emb/."""
import hashlib, math, os, re, sqlite3, threading
import numpy as np
import cyth_bench as cb

HERE = os.path.dirname(os.path.abspath(__file__))
EMB_DIR = os.path.join(HERE, "data", "emb")
# Pinned in DATA.md. fastembed's "BAAI/bge-small-en-v1.5" is the Qdrant ONNX int8 export of that model.
REPO, REV = "Qdrant/bge-small-en-v1.5-onnx-Q", "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
QPREFIX = "Represent this sentence for searching relevant passages: "
RRF_K, TOPN, DEPTH = 60, 20, 100
TAU = 10.0

# ---------- embeddings ----------
_lock = threading.Lock()
_model = None
_con = None

def _db():
    global _con
    if _con is None:
        os.makedirs(EMB_DIR, exist_ok=True)
        _con = sqlite3.connect(os.path.join(EMB_DIR, f"bge-small-en-v1.5-{REV[:8]}.sqlite"), check_same_thread=False)
        _con.execute("CREATE TABLE IF NOT EXISTS e (h TEXT PRIMARY KEY, v BLOB)")
    return _con

def _m():
    global _model
    if _model is None:
        from huggingface_hub import snapshot_download
        from fastembed import TextEmbedding
        p = snapshot_download(REPO, revision=REV, cache_dir=os.path.join(EMB_DIR, "hf"))
        _model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5", specific_model_path=p, providers=["CPUExecutionProvider"])
    return _model

def embed_docs(texts):
    """float32 [n,384], L2-normalised, cached by sha256(text)."""
    hs = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
    with _lock:
        con = _db()
        have = {}
        for i in range(0, len(hs), 500):
            ch = hs[i:i + 500]
            for h, v in con.execute(f"SELECT h, v FROM e WHERE h IN ({','.join('?' * len(ch))})", ch):
                have[h] = np.frombuffer(v, dtype=np.float32)
        miss = list({h: t for h, t in zip(hs, texts) if h not in have}.items())
        for i in range(0, len(miss), 512):
            part = miss[i:i + 512]
            vecs = list(_m().embed([t for _, t in part], batch_size=64))
            con.executemany("INSERT OR REPLACE INTO e VALUES (?,?)", [(h, np.asarray(v, np.float32).tobytes()) for (h, _), v in zip(part, vecs)])
            con.commit()
            for (h, _), v in zip(part, vecs):
                have[h] = np.asarray(v, np.float32)
    return np.stack([have[h] for h in hs])

def embed_query(q):
    with _lock:
        v = np.asarray(next(iter(_m().embed([QPREFIX + q]))), np.float32)
    return v / (np.linalg.norm(v) or 1.0)

# ---------- per-history index (BM25 + dense) ----------
_tok = re.compile(r"\w+")
def toks(s): return _tok.findall(s.lower())

class Index:
    def __init__(self, items):
        self.items = items
        self.tf = [None] * len(items); self.dl = np.zeros(len(items))
        self.post = {}
        for i, t in enumerate(items):
            c = {}
            for w in toks(t): c[w] = c.get(w, 0) + 1
            self.dl[i] = sum(c.values())
            for w, n in c.items(): self.post.setdefault(w, []).append((i, n))
        self.avg = float(self.dl.mean()) or 1.0
        self.emb = embed_docs(items)

    def bm25(self, query, k1=1.5, b=0.75):
        N = len(self.items); s = np.zeros(N)
        for w in set(toks(query)):
            p = self.post.get(w)
            if not p: continue
            idf = math.log(1 + (N - len(p) + 0.5) / (len(p) + 0.5))
            for i, n in p:
                s[i] += idf * n * (k1 + 1) / (n + k1 * (1 - b + b * self.dl[i] / self.avg))
        return s

    def search(self, query):
        """RRF(k=60) of BM25 (positive scores only) and dense cosine, each cut to DEPTH; top TOPN; ties newest first."""
        bm = self.bm25(query); dn = self.emb @ embed_query(query)
        fused = {}
        for sc, ok in ((bm, bm > 0), (dn, np.ones(len(dn), bool))):
            idx = [i for i in np.lexsort((-np.arange(len(sc)), -sc)) if ok[i]][:DEPTH]   # score desc, newer first on ties
            for r, i in enumerate(idx, 1): fused[int(i)] = fused.get(int(i), 0.0) + 1.0 / (RRF_K + r)
        return sorted(fused, key=lambda i: (-fused[i], -i))[:TOPN]

_idx, _idx_lock = {}, threading.Lock()
def index_of(items):
    k = hashlib.sha256("\n".join(items).encode()).hexdigest()
    with _idx_lock:
        if k not in _idx: _idx[k] = Index(items)
        return _idx[k]

def _query_snip(t, query, before=80, after=120):
    m = None
    for w in sorted(set(toks(query)), key=len, reverse=True):
        m = re.search(re.escape(w), t, re.I)
        if m: break
    a, b = (max(0, m.start() - before), min(len(t), m.end() + after)) if m else (0, min(len(t), 200))
    return ("..." if a else "") + " ".join(t[a:b].split()) + ("..." if b < len(t) else "")

def hybrid_find_c(items, query):
    """G: C's output format ('id | snippet'), ranked by fused score (ties newest first)."""
    if not items: return "no matches"
    ids = index_of(items).search(query)
    return "\n".join(f"{i} | {_query_snip(items[i], query)}" for i in ids) or "no matches"

_leaf = {}
def leaf_lines(db_path):
    with _idx_lock:
        if db_path not in _leaf:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            _leaf[db_path] = dict(con.execute("SELECT i, text FROM nodes WHERE l = 0").fetchall()); con.close()
        return _leaf[db_path]

def hybrid_find_cyth(cy, items, query):
    """FG: cyth search output format ('#n|<leaf>\\n  <snippet>'), hits chosen by hybrid RRF, ranked by fused score."""
    ids = index_of(items).search(query)
    if not ids: return f"no hits for {query}"
    leaf = leaf_lines(cy.db)
    out = []
    for i in ids:
        sn = cb._one(_query_snip(items[i], query, 60, 60))
        if len(sn.encode()) > 120: sn = cb._clip(sn, 120)
        out.append(f"#{i}|{leaf.get(i, '')}\n  {sn}")
    return "\n".join(out)

# ---------- F: hot-path header ----------
F_CONTRACT = """## Memory
This conversation keeps one log of every message, verbatim. Two views of it follow, one line per item,
oldest first: `#n|...` is item n. <hot> shows the items earlier lookups in this conversation used most.
<recent> shows the newest items. A line ending in … is clipped; zoom it to read it whole. Other items
are not shown here.
- The latest word on a thing is the truth. Before you answer about anything past,
  find it with memory_find and zoom until you have it whole.
- memory_zoom(ref): #n gives item n whole (paged: #n@offset).
- memory_find(query): full-text search over every item, newest first."""

def score(events, j):
    """events: {item: [question positions of its events]}; sum over prior events of exp(-(j-e)/TAU)."""
    return {i: sum(math.exp(-(j - e) / TAU) for e in es if e < j) for i, es in events.items()}

def header_hot(items, budget, pinned, events, j):
    sc = {i: s for i, s in score(events, j).items() if s > 0 and i < len(items)}
    if not sc:
        b, n = cb.header_block(items, budget, pinned)    # empty use-history: byte-identical to E
        return b, n, 0
    head = F_CONTRACT + "\n\n<hot>\n"; mid = "</hot>\n<recent>\n"; tail = "</recent>\n" + pinned
    room = budget - len((head + mid).encode()) - len(tail.encode())
    hot = {}
    for i in sorted(sc, key=lambda i: (-sc[i], -i)):          # by score, ties newest first
        ln = f"#{i}|{cb._one(items[i])}\n"; b = len(ln.encode())
        if b <= room: hot[i] = ln; room -= b
        elif room < 200: break
    rec = {}
    for n in range(len(items) - 1, -1, -1):                   # remaining space by recency
        if n in hot: continue
        ln = f"#{n}|{cb._one(items[n])}\n"; b = len(ln.encode())
        if b <= room: rec[n] = ln; room -= b; continue
        if room >= 200: rec[n] = cb._clip(ln[:-1], room - 1) + "\n"
        break
    block = head + "".join(hot[i] for i in sorted(hot)) + mid + "".join(rec[i] for i in sorted(rec)) + tail
    assert len(block.encode()) <= budget, (len(block.encode()), budget)
    return block, len(rec), len(hot)

def cited(answer, i):
    return re.search(rf"#{i}\b", answer or "") is not None

def update_events(events, j, answer, zoomed, hits):
    """An event for question j: item zoomed (whole, '#n' or '#n@off'), or in a find hit list and cited in the answer.
    One event per (item, question). Returns the number of items touched."""
    touched = set(zoomed) | {i for i in hits if cited(answer, i)}
    for i in touched: events.setdefault(i, []).append(j)
    return len(touched)
