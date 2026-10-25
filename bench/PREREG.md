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

(none)
