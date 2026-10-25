# Conditions D and E (unit 2)

Same answerer, judge, sampling, SYSTEM prompt, user-message format, result-row schema and tool budget
(8 calls) as B0/B1/C in `run.py` (unit 1, 59ffe47). Rows add `hid` (history id), `block_bytes`
and, for E, `e_items`.

## D: cyth-tree

**In context:** the user message is `<cyth view block>` + `\n\n` + the unit-1 user message
(current date + question). The block is cyth's own `store.view('claude', 'bench-answer')`:
contract (SPEC §7), `<memory>` lines, `<pinned>`. Same position as the claude-code adapter puts it
(a context block on the first user message).

**Built with cyth's real code** (`core/src/index.ts`, through `bench/cyth_rpc.ts`, a line-JSON
bridge; nothing in `core/` is changed or reimplemented):

1. Adapter (`cyth_bench.py`): each haystack session becomes one Claude Code transcript JSONL
   (`type`, `uuid`, `sessionId`, `timestamp`, `message`), synced with `store.syncClaude` in
   chronological order. One store per distinct history, under
   `bench/data/cyth/<hid>/home/` (`CYTH_HOME` and `HOME` both point there; the store path is
   asserted to be under `bench/data/cyth/` and not `~/.cyberthymesia`).
2. Item text = the exact unit-1 item string (`[date] role: content`), so item `#n` in cyth is
   item `n` in C. Asserted after ingest: the store's items equal the history, in order.
   Dates are in the text because a cyth leaf carries no timestamp (the ts is only in `zoom #n`);
   without this, temporal questions would test the adapter, not the memory.
3. Kinds: LME `user`/`assistant` as given. LoCoMo has two humans: `speaker_a` → `user`,
   `speaker_b` → `assistant` (the names stay in the text).
4. Sessions: LME `haystack_session_ids`; LoCoMo `locomo<c>-session<i>`. Timestamps: session date
   + j seconds for the j-th message (distinct, so cyth's compaction-copy dedup cannot drop a repeat).
5. Summaries: cyth's `pending()` prompts (leaves.ts `leafPrompt`/`mergePrompt`, verbatim) are
   answered by `deepseek-flash` (non-thinking, temperature 0.7, max_tokens 1024 = the adapter's
   `SUMMARY_ASK.maxTokens`) with the claude-code adapter's `summarizeOne` logic: flatten newlines,
   empty → no put, > 512 bytes → one retry with the adapter's `Too long: …` prompt, still too long →
   no put; else `store.put`. Drained level by level (children before parents, as `pending()`'s
   `ORDER BY l ASC` gives), so a merge is summarized from its children's summaries.
   Each node gets at most 2 attempts (SPEC §2 "after two failed tries"). The bench has to cap
   this itself: when a reply is still too long, the adapter returns without calling `put`, so
   core's `tries` never rises and the node stays pending forever.
6. Cache: `bench/data/cyth/summaries.sqlite`, key = sha256(model, attempt, prompt). Seeds and
   reruns reuse every summary, so D's view is identical across seeds.
7. The view is built once per history, after the drain, as a new session in a project with that
   history (`view()` with no row: tailStart = item count, `reach`, `fit`). This is the best case
   for cyth: every summary that will ever land has landed. Defaults as-is: HIGH = 32 KB, NODE = 512,
   PIN_BYTES = 8 KB (no `CYTH_HIGH`/`CYTH_TAIL` in the env).
8. Auto-pins are left on, as cyth does today. The directive heuristic fires on these
   conversations (LoCoMo: "I've always just stayed away"), so D's block has a `<pinned>` block.

**Tools:** `memory_find(query, regex?)` → `store.search`; `memory_zoom(ref)` → `store.zoom`
(`#a-b` gives the two child lines, `#n` the item whole, paged at 20000 bytes, `#n@offset`).
Names, descriptions and schemas copied from `claude-code/hooks/register.ts`. A core error returns
the hook's deny text (`memory_zoom failed`), as the adapter does. `memory_pin/unpin/pins` are not
offered (PREREG budget is find + zoom), though the contract mentions them.

Differences from C's tools: find is FTS5 bm25 top 20 shown newest first (C: substring, newest 20);
a hit shows the leaf line (may be a model summary) + a ~120-byte snippet; zoom pages at 20000
bytes (C: 30000 chars, no paging).

**Summary cost** is a one-time write cost per history, reported apart from answer cost
(`view.json` → `summary.usage_onetime`).

## E: header

**In context:** `<E block>` + `\n\n` + the unit-1 user message. The E block is:
a short contract (`cyth_bench.E_CONTRACT`, every sentence true of E), `<recent>` with the newest
items as `#n|<item, whitespace collapsed>` lines (oldest first; whole items, newest first until the
next one does not fit; that one is clipped into the remainder with `…` if ≥ 200 bytes are left),
then the same `<pinned>` block D shows.

- PREREG E = pins + decisions + last N items. These datasets have no decisions. They have no
  real pins either, but cyth's heuristic makes some; E shows D's exact `<pinned>` block, so D and
  E differ only in tree vs recent items.
- **Budget:** fixed per dataset = the median of D's block bytes over that dataset's 50 pilot
  questions (computed in `run.py e_budget`, printed at start). Bytes, not tokens, because cyth's
  own caps are bytes and both blocks are English text with similar bytes/token; the API's
  prompt tokens for both are reported, so the same-budget claim is checkable.
  Pilot values: LME 19285 bytes (median 15 recent items), LoCoMo 22526 bytes (median 99 items).
- **Tools:** the same `memory_find`/`memory_zoom` on the same cyth store as D. E's ids are item
  seqs, so zoom works on them.

## Running

```
uv run python cyth_bench.py locomo lme        # ingest + summaries + views, cached (one-time cost)
uv run python run.py --dataset lme --cond D --n 50 --seed 0
uv run python run.py --dataset lme --cond E --n 50 --seed 0
```

# Conditions G, F, FG (unit 3)

Same answerer, judge, sampling, SYSTEM prompt, user-message format, result-row schema (plus the keys below) and tool
budget (8 calls) as units 1-2. Code: `gf.py` (new), `run.py` (`--cond G|F|FG`), `report.py`. Embedding model: DATA.md.

## G: hybrid
C exactly (no context block; tools named `find`, `zoom`; `zoom` unchanged; output lines `id | snippet`), except `find`:
- ranking = reciprocal rank fusion, k = 60, of (a) BM25 (Okapi, k1 1.5, b 0.75, `\w+` lowercase tokens, no stemming, positive scores only) and
  (b) dense cosine (bge-small); each list cut to depth 100 first; top 20 by fused score, ties newest first.
- Displayed in fused-rank order, best first (C is newest first). Only the `find` description changes ("hybrid keyword + semantic ranking … best first").
- Snippet: C's window (-80/+120 chars) around the first occurrence of the longest query term found in the item; when no query term occurs
  (dense-only hit) the first 200 chars.
- `regex=true`: C's regex path (newest 20 matches), unchanged.

## F: hot-path
E's context shape and budget: cyth contract + `<recent>` + the same `<pinned>` block, same cyth store, same `memory_find`/`memory_zoom`
(cyth FTS5 bm25), same per-dataset byte budget as E (LME 19285, LoCoMo 22526; asserted `len(block) <= budget`).
- score(item) at question j = sum over earlier events e of exp(-(j - e)/10); j = position in the history's question order.
- Event for item i at question e: model called `memory_zoom` on `#i` or `#i@off` (successful; range zooms `#a-b` return summaries, not items, so they
  do not count), OR i appeared in a `memory_find` hit list AND the final answer contains `#i`. ("Hits the model subsequently zoomed" is already a zoom
  event.) One event per (item, question) however often it was touched. Warm-up and scored questions both add events. A question that errored adds none.
- Block = `<hot>` (items with score > 0 by score desc, ties newest first; whole items that fit; skip too-big ones, stop below 200 bytes left),
  then `<recent>` (E's rule on the remaining space: newest-first whole items, the one that doesn't fit clipped in if >= 200 bytes left), each
  printed oldest first, then `<pinned>` (always, budgeted first, as in E). Own contract text `F_CONTRACT` (every sentence true of F).
- Empty use-history (every LME question; the first LoCoMo question of each conversation): block is byte-identical to E's (E's contract, no `<hot>`).
  So F-lme = E-lme + sampling noise: the prereg negative control.
- State: one `events` dict per history, accumulated over that history's questions in dataset order, per (condition, seed) run; never shared between seeds/conditions.
- LoCoMo: each conversation containing a sampled question is run in conversation order from its first question up to its last sampled question.
  Unsampled questions in that range are warm-up rows (`warmup:true`; same pipeline, judge skipped, never scored). Questions after the last sampled
  one cannot affect a scored row and are not run. 1200 warm-up + 50 scored = 1250 questions per run (of 1540 in the dataset). Category 5 is excluded as everywhere.
- Rows add `hot_items` (items in `<hot>`), `e_items` (items in `<recent>`), `events_added`, `ctx_first`, `ctx_calls`; no resume (a run restarts from zero).

## FG
F with G's find, for non-regex `memory_find`: same hybrid ranking as G, but printed in cyth's search format (`#n|<leaf line from the cyth store>` + `\n  <snippet ≤120 bytes>`,
so hit lists are parsed the same way for the use-history). `regex=true` falls back to cyth's regex search (F's own, not C's). `memory_zoom` unchanged.

## Other additions (all conditions, new runs only)
`ctx_first` (prompt tokens of the first model call) and `ctx_calls` (all calls) are recorded; unit 1-2 rows lack them, and
`report.py` infers the first-call count only for rows with one model call (coverage `k` is printed).
