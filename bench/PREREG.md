# Memory bench: pre-registration

Written 2026-10-24, before any run. Changes after the first full run go in
the Amendments section with a date and a reason. Nothing above it is edited.

## Question

Can an agent keep one session going forever, with full recall, without its
context growing? Which memory design gives the most recall per token in context?

## Conditions

All conditions use the same answering model, prompts, tool budget (max 8 tool
calls per question) and context cap.

| id | name | in context | tools |
|---|---|---|---|
| B0 | none | question only | none |
| B1 | full | whole history (truncated to the cap) | none |
| C | grep | fixed instructions | find (substring/regex, newest first), zoom |
| D | cyth-tree | cyth `<memory>` view as built today | find, zoom |
| E | header | pins + decisions + last N items, fixed token budget | find, zoom |
| F | hot-path | E, but the header is ranked by past retrieval use (count, recency decay); pins are exempt from ranking | find, zoom |
| G | hybrid | C, with find = BM25 + embedding, fused by reciprocal rank | find, zoom |
| FG | hot-path + hybrid | F with G's find | find, zoom |

## Datasets

1. **LongMemEval_S** (500 questions, MIT licence). The primary public set.
   Question types are reported separately, including knowledge-update and
   abstention.
2. **LoCoMo** (10 conversations, CC BY-NC 4.0). Included for comparison with
   published numbers (Letta 74.0%, Mem0 68.5%). Questions about one
   conversation are asked in order, so retrieval history builds up, which
   F needs.
3. **Stream replay.** LongMemEval haystack sessions replayed as one session
   through compaction at a fixed context cap, with questions at checkpoints.
   Measures whether context piles up over time.
4. **Own-log (private).** About 50 questions from Axel's cyth log, with answers
   verified against the log. Run locally only. Never published, and the
   questions and answers are never committed.

## Metrics

- Accuracy, from an LLM judge using LongMemEval's judge prompt.
- Mean and p95 tokens in context per answer. This is the "choking" metric.
- Accuracy per 1k context tokens.
- Tool calls, wall time and cost per question.
- Context size against session length (stream replay only).

## Judge validation

A 100-item stratified sample is hand-labelled. Judge-human agreement is
reported as Cohen's kappa. If kappa < 0.8, the judge is fixed before results
are reported.

## Statistics

- Paired comparisons on the same questions: McNemar on correctness, plus a
  paired bootstrap (10k resamples) for 95% CIs on accuracy and tokens.
- Holm correction across the hypotheses below.
- Three seeds per condition at temperature 0.7. Seed variance is reported.
- Pilot: 50 questions per dataset, used only to size cost and variance.
  Pilot results are not reported as findings.

## Hypotheses

- **H1.** C reaches accuracy within 2 points of D, with fewer context tokens.
- **H2.** E is at least as accurate as D, with fewer context tokens.
- **H3.** F beats E on LoCoMo and own-log, where retrieval is reused across
  questions. F does not beat E on LongMemEval_S, where it isn't. This is the
  negative control.
- **H4.** G beats C, with the largest gap on paraphrased questions.
- **H5.** In stream replay, E, F and FG keep context bounded while D's grows
  with session length.
- **H6.** FG has the best accuracy per 1k context tokens of all conditions.

A hypothesis that fails is reported as failed.

## Amendments

### A1, 2026-10-25: two stages, held-out test split, frontier objective

Reason: after the pilot (n=50 per dataset, 3 seeds, all of B0-FG, results in
the bench/results pilot files), the goal widened. Old: rank fixed designs.
New: find the best fixed-header + search design. Tuning a design on the same
questions it is scored on would overfit, so the question sets are split
before any further run.

- **Split.** Each dataset is split once by a seeded hash of qid (seed
  20261025), stratified by question type: dev 30%, test 70%. All pilot
  questions go to dev, and test is filled from questions the pilot never
  saw. Test is used exactly twice: in stage 1 and in the final run. The
  split lists are committed before stage 1 runs.
- **Objective.** The deliverable is a frontier: accuracy against mean
  context tokens per answer, with headers at 1k, 2k, 4k and 8k tokens. A
  design is better if it is more accurate at the same budget. "Best" is the
  design that is not beaten at any budget, reported per model.
- **Stage 1 (confirm, on test, frozen designs).** C, D (LoCoMo only; LME
  summaries are unaffordable), E, G, F (LoCoMo only; on LME it is identical
  to E), FG. One seed each on DeepSeek flash. Primary claims, Holm-corrected:
  - S1. Some header+search design (E, F or FG) is at least as accurate as D.
  - S2. That design is within 3 points of the most accurate condition, or
    is the most accurate.
  If S1 or S2 fails, stage 2 searches whatever design won instead.
- **Stage 2 (search, on dev only).** Vary one factor at a time from the
  stage-1 winner:
  - header content (recent tail, use-ranked, pins/decisions, a written
    digest)
  - header budget (1k, 2k, 4k, 8k)
  - search (substring, BM25, dense, hybrid)
  - hit format (snippet length, ids, dates)
  - zoom granularity
  - a nudge that tells the model to search before claiming absence (the
    pilot found D answering with zero tool calls)
  Every variant tried is logged, including the ones that lose.
- **Final (on test, once).** The stage-2 winner at each budget against the
  stage-1 conditions, on two answer models: DeepSeek flash plus one
  Anthropic model on the Max-plan agent credit. Reported with the
  stage-2 search count, so the reader can judge how much selection
  happened.
- **Subagent fidelity (exploratory, not confirmatory).** A subagent answers
  questions about its parent's session. It gets either a written brief, or
  the parent's header plus search over the parent's log.
- **Spend caps.** DeepSeek: stop at $10 of the $11.86 balance unless topped
  up. Claude: at most $60 of the $100 credit, with a running tally in
  every report.
