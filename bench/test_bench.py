"""Unit tests for the bench guards that had never been shown to fail. Tiny synthetic histories, no API, no node,
no embedding model, nothing under bench/data touched (cb.ROOT is redirected to tmp).
Run: uv run --no-project --with pytest --with numpy python -m pytest test_bench.py
mutate_bench.py applies one mutant at a time to a COPY of the sources and checks these tests fail."""
import math, os, re, sqlite3
import numpy as np
import pytest
import cyth_bench as cb
import gf

PINNED = "<pinned>\n[1] #3 directive: never do X\n</pinned>\n"

def items(n, size=60):
    return [f"[2024/01/01] user: item {i} " + "w" * size for i in range(n)]

# ---------- (1) F's block is byte-identical to E's when the use-history is empty ----------

@pytest.mark.parametrize("events,j", [({}, 0), ({}, 7), ({5: [9]}, 9), ({5: [12]}, 9)])   # empty, or only events not before j
def test_F_equals_E_when_no_usable_history(events, j):
    its = items(80, size=400)
    for budget in range(2500, 3300, 37):       # sweep: the clip-in boundary moves with the budget
        e, en = cb.header_block(its, budget, PINNED)
        f, fn, nhot = gf.header_hot(its, budget, PINNED, events, j)
        assert f.encode() == e.encode() and fn == en and nhot == 0
        assert "<hot>" not in f and gf.F_CONTRACT not in f

def test_F_differs_from_E_with_history():
    its = items(80)
    f, _, nhot = gf.header_hot(its, 3000, PINNED, {5: [0]}, 3)
    assert nhot == 1 and "<hot>" in f and f != cb.header_block(its, 3000, PINNED)[0]

# ---------- (2) cyth store items equal the history, in order ----------

class FakeCy:
    def __init__(self, tmp, stored, n=None):
        self.db = str(tmp / "s.sqlite")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE items (seq INTEGER PRIMARY KEY, text TEXT)")
        con.executemany("INSERT INTO items VALUES (?,?)", list(enumerate(stored)))
        con.commit(); con.close()
        self.n = len(stored) if n is None else n
    def call(self, op, *a):
        assert op == "status"
        return {"items": self.n}

def test_ingest_accepts_identical(tmp_path):
    h = ["a", "b", "c"]
    assert cb.ingest(FakeCy(tmp_path, h), [], h)["items"] == 3

@pytest.mark.parametrize("stored", [["b", "a", "c"],        # same multiset, wrong order
                                    ["a", "b", "X"],        # same length, wrong content
                                    ["a", "b"],             # missing item
                                    ["a", "b", "c", "d"]])  # extra item
def test_ingest_rejects_mismatch(tmp_path, stored):
    with pytest.raises(AssertionError):
        cb.ingest(FakeCy(tmp_path, stored), [], ["a", "b", "c"])

# ---------- (3) store path under bench/data/cyth and not ~/.cyberthymesia ----------

class DummyProc:
    stdin = stdout = None
    def kill(self): pass

def make_cyth(monkeypatch, root, dbpath):
    monkeypatch.setattr(cb, "ROOT", str(root))
    monkeypatch.setattr(cb.subprocess, "Popen", lambda *a, **k: DummyProc())
    monkeypatch.setattr(cb.Cyth, "call", lambda self, op, *a: dbpath)
    return cb.Cyth("hid")

def test_store_path_ok(tmp_path, monkeypatch):
    root = tmp_path / "data" / "cyth"; root.mkdir(parents=True)
    assert make_cyth(monkeypatch, root, str(root / "hid" / "home" / "db.sqlite")).db.endswith("db.sqlite")

def test_store_path_rejected(tmp_path, monkeypatch):
    root = tmp_path / "data" / "cyth"; root.mkdir(parents=True)
    (tmp_path / "data" / "cyth-evil").mkdir()
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", root / "link")
    bad = {
        "home dir": os.path.expanduser("~/.cyberthymesia/cyth.sqlite"),
        "sibling sharing prefix": str(root) + "-evil/db.sqlite",
        "outside": str(tmp_path / "elsewhere" / "db.sqlite"),
        "symlink out": str(root / "link" / "db.sqlite"),
        "name inside root": str(root / "hid" / ".cyberthymesia" / "db.sqlite"),
    }
    for name, p in bad.items():
        with pytest.raises(AssertionError):
            make_cyth(monkeypatch, root, p)
        print("rejected:", name)

# ---------- (4) G's RRF fusion (BM25 + dense, k=60, positive BM25 only, depth, top 20, ties newest first) ----------

def make_index(texts, dense, monkeypatch):
    """Index with hand-set dense scores (cosine against the query = dense[i]); no embedding model."""
    ix = gf.Index.__new__(gf.Index)
    ix.items = texts
    ix.dl = np.zeros(len(texts)); ix.post = {}
    for i, t in enumerate(texts):
        c = {}
        for w in gf.toks(t): c[w] = c.get(w, 0) + 1
        ix.dl[i] = sum(c.values())
        for w, n in c.items(): ix.post.setdefault(w, []).append((i, n))
    ix.avg = float(ix.dl.mean()) or 1.0
    ix.emb = np.asarray(dense, np.float32).reshape(-1, 1)
    monkeypatch.setattr(gf, "embed_query", lambda q: np.ones(1, np.float32))
    return ix

def test_rrf_both_lists_beat_top_of_one(monkeypatch):
    # A: bm25 rank 1 only (dense last). B: rank 2 in both lists. C: dense rank 1, no bm25 match.
    # k=60: B = 2/62 = .03226 > A = 1/61 + 1/64 = .03202.  With a small k, A would win.
    texts = ["q q q q", "q q filler", "nothing", "other"]      # A=0 (bm25 best), B=1 (bm25 second)
    dense = [0.0, 0.8, 0.9, 0.1]                                 # dense order: C=2, B=1, D=3, A=0
    ix = make_index(texts, dense, monkeypatch)
    assert list(np.argsort(-ix.bm25("q"))[:2]) == [0, 1]
    assert ix.search("q") == [1, 0, 2, 3]

def test_rrf_bm25_positive_only(monkeypatch):
    # Doc 1 matches nothing, but is dense rank 1. If non-matching docs entered the bm25 list they would collect 1/(60+r) too.
    texts = ["zz", "aaa", "bbb", "ccc"]
    ix = make_index(texts, [0.0, 0.9, 0.8, 0.7], monkeypatch)
    # doc0: bm25 r1 (1/61) + dense r4 (1/64) = .03202;  doc1: dense r1 only = 1/61 = .01639
    assert ix.search("zz")[:2] == [0, 1]
    # Inject a second matching doc at the bottom of dense: it must outrank the dense-only docs 2,3
    texts = ["zz", "aaa", "bbb", "zz zz"]
    ix = make_index(texts, [0.0, 0.9, 0.8, 0.1], monkeypatch)
    assert ix.search("zz") == [0, 3, 1, 2] or ix.search("zz") == [3, 0, 1, 2]
    assert set(ix.search("zz")[:2]) == {0, 3}

@pytest.mark.parametrize("xpos,x_first", [(80, True), (101, False)])    # dense rank of X: inside depth 100, just outside
def test_rrf_depth_cut(monkeypatch, xpos, x_first):
    n = 130
    texts = [f"filler{i}" for i in range(n)]
    X, Y = 5, 6
    texts[X] = "zz"; texts[Y] = "zz zz"            # bm25: Y rank 1, X rank 2 (shorter doc scores lower with fewer tf)
    order = [i for i in range(n) if i not in (X, Y)]
    order = order[:xpos - 1] + [X] + order[xpos - 1:] + [Y]   # dense rank: X = xpos, Y = last (130)
    dense = np.zeros(n);
    for r, d in enumerate(order): dense[d] = 1.0 - r * 0.001
    ix = make_index(texts, dense, monkeypatch)
    bm = ix.bm25("zz"); assert bm[Y] > bm[X] > 0
    # X at 101: cut, X = 1/62 < Y = 1/61 (Y first).  X at 80: counts, X = 1/62+1/140 > Y = 1/61+1/190 (X first).
    res = ix.search("zz")
    assert (res.index(X) < res.index(Y)) == x_first

def test_rrf_exact_tie_newest_first(monkeypatch):
    # doc0: bm25 r1, dense r2.  doc1: bm25 r2, dense r1.  Fused scores are exactly equal -> newer doc first.
    ix = make_index(["zz zz", "zz"], [0.5, 0.6], monkeypatch)
    assert ix.bm25("zz")[0] > ix.bm25("zz")[1]
    assert ix.search("zz") == [1, 0]

def test_rrf_rank_is_one_based(monkeypatch):
    # P ranks (bm 6, dense 9), Q ranks (2, 14): with 1-based ranks and k=60, P wins by 2e-6; a 0-based rank flips it.
    n = 16; P, Q = 0, 1
    fill = list(range(2, n))
    bm_order = fill[:1] + [Q] + fill[1:4] + [P] + fill[4:]               # Q at rank 2, P at rank 6
    dn_order = fill[:8] + [P] + fill[8:12] + [Q] + fill[12:]             # P at rank 9, Q at rank 14
    assert bm_order.index(Q) == 1 and bm_order.index(P) == 5 and dn_order.index(P) == 8 and dn_order.index(Q) == 13
    ix = make_index(["zz"] * n, np.zeros(n), monkeypatch)
    bm = np.zeros(n); dn = np.zeros(n)
    for r, d in enumerate(bm_order): bm[d] = 100 - r
    for r, d in enumerate(dn_order): dn[d] = 1.0 - r * 0.01
    ix.bm25 = lambda q, **k: bm
    ix.emb = dn.astype(np.float32).reshape(-1, 1)
    res = ix.search("zz")
    assert res.index(P) < res.index(Q)

def test_rrf_top20_and_ties_newest_first(monkeypatch):
    n = 30
    ix = make_index([f"same text {i}" if False else "same text" for i in range(n)], [0.5] * n, monkeypatch)
    res = ix.search("same")
    assert len(res) == 20 and res == list(range(n - 1, n - 21, -1))    # identical docs: newest first

# ---------- (5) F's scoring: exp(-dq/tau), pins exempt, budget fill ----------

def test_score_decay_and_sum():
    s = gf.score({3: [0], 4: [0, 5], 9: [10], 8: [11]}, 10)
    assert s[3] == pytest.approx(math.exp(-1.0))
    assert s[4] == pytest.approx(math.exp(-1.0) + math.exp(-0.5))
    assert s[9] == 0 and s[8] == 0                    # events at or after j do not count
    assert gf.TAU == 10.0

def test_recency_beats_count_under_budget():
    its = items(60, size=250)
    ev = {10: [0, 0 + 0], 20: [9]}                      # item 10: 2 events at q0 (=.736 at j=10); item 20: 1 event at q9 (.905)
    ev = {10: [0, 0], 20: [9]}
    # room for exactly one hot line
    one = len(f"#10|{cb._one(its[10])}\n".encode())
    head = len((gf.F_CONTRACT + "\n\n<hot>\n").encode()) + len("</hot>\n<recent>\n".encode()) + len(("</recent>\n" + PINNED).encode())
    b, _, nhot = gf.header_hot(its, head + one + 50, PINNED, ev, 10)
    hot = b.split("<hot>\n")[1].split("</hot>")[0]
    assert nhot == 1 and hot.startswith("#20|")

def test_hot_budget_pins_and_no_duplicates():
    its = items(100, size=200)
    ev = {i: [0] for i in (3, 4, 5, 6, 98)}               # 98 is both hot and among the newest: must not print twice
    ev[6] = [0, 1, 2]                                    # 6 hottest
    for budget in (2500, 3500, 6000):
        b, nrec, nhot = gf.header_hot(its, budget, PINNED, ev, 5)
        assert len(b.encode()) <= budget
        assert b.endswith("</recent>\n" + PINNED)        # pins always present, after the recents, never ranked
        ids = re.findall(r"^#(\d+)\|", b, re.M)
        assert len(ids) == len(set(ids)) == nrec + nhot  # nothing printed twice
        assert "#99|" in b                               # newest item is in <recent>
        hot = re.findall(r"^#(\d+)\|", b.split("<hot>\n")[1].split("</hot>")[0], re.M)
        assert hot == sorted(hot, key=int)               # hot printed oldest first
        if nhot:
            assert "6" in hot                            # highest score kept first when space is short
    # budget fill: recents use the space that is left (unused room < one line)
    its = items(100, size=400)                           # lines ~430 B: the clip-in of the remainder (room >= 200) matters
    for budget in range(3000, 3500, 41):
        b, nrec, nhot = gf.header_hot(its, budget, PINNED, ev, 5)
        assert budget - len(b.encode()) < 200

# ---------- (A1) dev/test split is reproducible, disjoint, and keeps the pilot in dev ----------

def _splits_mod():
    import importlib.util
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "splits", "make.py")
    spec = importlib.util.spec_from_file_location("splits_make", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m

@pytest.mark.parametrize("ds", ["lme", "locomo"])
def test_A1_split_reproduces_files_and_is_clean(ds):
    import json, data
    here = os.path.dirname(os.path.abspath(__file__))
    if not os.path.exists(data.LME if ds == "lme" else data.LOCOMO):
        pytest.skip("dataset not downloaded")
    m = _splits_mod()
    files, _ = m.build(ds)
    for name, text in files.items():
        assert open(os.path.join(here, "splits", name), "rb").read() == text.encode()   # byte-for-byte
    dev = json.load(open(os.path.join(here, "splits", f"{ds}_dev.json")))["qids"]
    test = json.load(open(os.path.join(here, "splits", f"{ds}_test.json")))["qids"]
    pilot = json.load(open(os.path.join(here, "samples", f"{ds}_n50.json")))["qids"]
    assert not set(dev) & set(test)
    assert set(pilot) <= set(dev)
    assert sorted(dev + test) == sorted(q.qid for q in data.load(ds))
    assert len(dev) + len(test) == (500 if ds == "lme" else 1540)

def test_A1_split_function_is_deterministic_and_forces_pilot():
    m = _splits_mod()
    class Q:  # minimal stand-in
        def __init__(s, i, k): s.qid, s.stratum = i, k
    qs = [Q(f"q{i}", "a" if i % 2 else "b") for i in range(100)]
    pilot = {"q1", "q3", "q5", "q7", "q9", "q11", "q13", "q15", "q17", "q19", "q21", "q23", "q25", "q27", "q29", "q31"}  # 16 > 30% of 50
    d1, t1, c1 = m.split(qs, pilot)
    d2, t2, c2 = m.split(list(reversed(qs)), pilot)
    assert sorted(d1) == sorted(d2) and sorted(t1) == sorted(t2)    # input order does not matter
    assert pilot <= set(d1) and not set(d1) & set(t1) and c1["a"]["dev"] == 16
    assert c1["b"]["dev"] == 15 and c1["b"]["test"] == 35
