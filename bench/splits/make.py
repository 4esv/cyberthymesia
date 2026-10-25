#!/usr/bin/env python3
"""A1 dev/test split (PREREG.md Amendment A1). Per dataset, stratified by question type (data.Q.stratum: the
question type, with LME abstention items as their own stratum, as in the pilot sample), ordered by sha256("20261025:<qid>").
Dev target per stratum = round(0.30 * size). All pilot (samples/*_n50.json) questions are forced into dev; the
rest of dev is the lowest-hash questions; test = everything else. LoCoMo: categories 1-4 only (data.load).
Output files hold qids in dataset order. Run: python splits/make.py  (from bench/, rewrites bench/splits/*.json)."""
import hashlib, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import data

SEED = 20261025
DEV_FRAC = 0.30

def h(qid):
    return hashlib.sha256(f"{SEED}:{qid}".encode()).hexdigest()

def split(qs, pilot):
    """qs: list of data.Q; pilot: set of qids. Returns (dev_qids, test_qids, counts) with qids in dataset order."""
    strata = {}
    for q in qs:
        strata.setdefault(q.stratum, []).append(q)
    dev = set()
    counts = {}
    for k in sorted(strata):
        l = sorted(strata[k], key=lambda q: h(q.qid))
        target = round(DEV_FRAC * len(l))
        forced = [q for q in l if q.qid in pilot]
        rest = [q for q in l if q.qid not in pilot]
        d = forced + rest[:max(0, target - len(forced))]
        dev |= {q.qid for q in d}
        counts[k] = {"total": len(l), "dev": len(d), "test": len(l) - len(d), "pilot": len(forced)}
    order = [q.qid for q in qs]
    return [i for i in order if i in dev], [i for i in order if i not in dev], counts

def render(ds, part, qids, counts):
    return json.dumps({"dataset": ds, "part": part, "seed": SEED, "dev_frac": DEV_FRAC, "n": len(qids),
                       "strata": {k: v[part] for k, v in counts.items()}, "qids": qids}, indent=1) + "\n"

def build(ds):
    qs = data.load(ds)
    pilot = set(json.load(open(os.path.join(os.path.dirname(HERE), f"samples/{ds}_n50.json")))["qids"])
    dev, test, counts = split(qs, pilot)
    return {f"{ds}_dev.json": render(ds, "dev", dev, counts), f"{ds}_test.json": render(ds, "test", test, counts)}, counts

if __name__ == "__main__":
    for ds in ("lme", "locomo"):
        files, counts = build(ds)
        for name, text in files.items():
            open(os.path.join(HERE, name), "w").write(text)
        print(ds, json.dumps(counts))
