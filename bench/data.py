"""Loaders. Everything downloaded is parsed as JSON only, never executed."""
import json, os, random, re
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
LME = os.path.join(HERE, "data/lme/longmemeval_s_cleaned.json")
LOCOMO = os.path.join(HERE, "data/locomo/locomo10.json")
SAMPLE_SEED = 20261024  # fixed: the same 50 questions for every condition and run seed

class Q:
    def __init__(self, qid, qtype, question, gold, date, items, stratum):
        self.qid, self.qtype, self.question, self.gold, self.date = qid, qtype, question, gold, date
        self.items, self.stratum = items, stratum  # items: list[str], oldest first; id = index

def _lme_items(x):
    pairs = sorted(zip(x["haystack_dates"], x["haystack_sessions"]),
                   key=lambda p: datetime.strptime(p[0], "%Y/%m/%d (%a) %H:%M"))
    items = []
    for d, sess in pairs:
        for m in sess:
            items.append(f"[{d}] {m['role']}: {m['content']}")
    return items

def load_lme():
    for x in json.load(open(LME)):
        abs_ = "_abs" in x["question_id"]
        yield Q(x["question_id"], x["question_type"], x["question"], x["answer"],
                x["question_date"], _lme_items(x), x["question_type"] + ("|abs" if abs_ else ""))

def load_locomo():
    """Category 5 (adversarial, no gold answer) is excluded, as in published LoCoMo scoring.
    No question date exists in LoCoMo; the date of the last session is used."""
    for ci, c in enumerate(json.load(open(LOCOMO))):
        conv = c["conversation"]
        n = sorted(int(m.group(1)) for k in conv if (m := re.fullmatch(r"session_(\d+)", k)))
        items = []
        for i in n:
            d = conv[f"session_{i}_date_time"]
            for t in conv[f"session_{i}"]:
                s = f"[{d}] {t['speaker']}: {t['text']}"
                if t.get("blip_caption"):
                    s += f" [shares image: {t['blip_caption']}]"
                items.append(s)
        last = conv[f"session_{n[-1]}_date_time"]
        for qi, qa in enumerate(c["qa"]):
            if qa["category"] == 5 or "answer" not in qa:
                continue
            cat = {1: "multi-hop", 2: "temporal", 3: "open-domain", 4: "single-hop"}[qa["category"]]
            yield Q(f"locomo{ci}-{qi}", cat, qa["question"], str(qa["answer"]), last, items, cat)

def load(ds):
    return list(load_lme() if ds == "lme" else load_locomo())

def sample(qs, n, ds):
    """Stratified (proportional, largest remainder, min 1 per stratum), seeded. Saved to samples/."""
    path = os.path.join(HERE, f"samples/{ds}_n{n}.json")
    if os.path.exists(path):
        ids = json.load(open(path))["qids"]
        by = {q.qid: q for q in qs}
        return [by[i] for i in ids]
    rng = random.Random(SAMPLE_SEED)
    strata = {}
    for q in qs:
        strata.setdefault(q.stratum, []).append(q)
    keys = sorted(strata)
    tot = len(qs)
    quota = {k: max(1, int(n * len(strata[k]) / tot)) for k in keys}
    rem = sorted(keys, key=lambda k: -(n * len(strata[k]) / tot - int(n * len(strata[k]) / tot)))
    while sum(quota.values()) < n:
        quota[rem.pop(0)] += 1
    while sum(quota.values()) > n:
        k = max(quota, key=quota.get); quota[k] -= 1
    out = []
    for k in keys:
        out += rng.sample(strata[k], quota[k])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({"dataset": ds, "n": n, "sample_seed": SAMPLE_SEED, "quota": quota,
               "qids": [q.qid for q in out]}, open(path, "w"), indent=1)
    return out
