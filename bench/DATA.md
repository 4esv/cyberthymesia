# Data and model provenance (fetched 2026-10-24)

Downloads are untrusted data: parsed as JSON only, never executed. `data/` is gitignored.

## LongMemEval_S (cleaned)
- URL: https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_s_cleaned.json
- HF revision: 98d7416c24c778c2fee6e6f3006e7a073259d48f (lastModified 2025-09-19)
- sha256: d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442 (277 MB)
- Licence: MIT (HF card; repo LICENSE "Copyright (c) 2024 Di Wu")
- NOTE: the original `xiaowu0162/longmemeval` (longmemeval_s.json) is marked deprecated on HF and replaced by the
  `-cleaned` repo (removes noisy history sessions). The cleaned file is used. Not compared against the original.
- 500 questions. Exclusive of abstention: temporal-reasoning 127, multi-session 121, knowledge-update 72, single-session-user 64,
  single-session-assistant 56, single-session-preference 30. Abstention (`_abs` in id): multi-session 12, single-session-user 6,
  temporal-reasoning 6, knowledge-update 6 (30 total). Sum 500.
- Judge prompts: https://github.com/xiaowu0162/LongMemEval/blob/9e0b455f4ef0e2ab8f2e582289761153549043fc/src/evaluation/evaluate_qa.py
  (repo HEAD 9e0b455f4ef0e2ab8f2e582289761153549043fc, 2026-05-11; file sha256 ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251).
  Copied verbatim into judge.py; verified by regex-diff of all 5 templates (identical).

## LoCoMo
- URL: https://raw.githubusercontent.com/snap-research/locomo/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/data/locomo10.json
- commit: 3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376
- sha256: 79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4 (2.8 MB)
- Licence: CC BY-NC 4.0 (repo LICENSE.txt text begins "Attribution-NonCommercial 4.0 International"; GitHub API reports NOASSERTION)
- 10 conversations, 1986 questions: category 1 multi-hop 282, 2 temporal 321, 3 open-domain 96, 4 single-hop 841, 5 adversarial 446.
  Category 5 (and 444 questions lacking an `answer` field) are excluded: 1540 scored questions
  (single-hop 841, temporal 321, multi-hop 282, open-domain 96).

## Model
- GET https://api.deepseek.com/models returned: `deepseek-flash` (DeepSeek-V4.1-Flash, 1M ctx, text+image) and `deepseek-v4-pro` (text, 1M ctx).
- Answerer and judge for the pilot: `deepseek-flash` (cheapest; non-thinking mode via `"thinking":{"type":"disabled"}`; thinking is the default and would change cost/latency).
- Prices (https://api-docs.deepseek.com/quick_start/pricing, fetched 2026-10-24), USD per 1M tokens:
  | | flash peak | flash off-peak | v4-pro peak |
  |---|---|---|---|
  | input cache hit | 0.006 | 0.003 | 0.044 |
  | input cache miss | 0.30 | 0.15 | 1.32 |
  | output | 1.20 | 0.60 | 3.96 |
  Peak = 01:00-04:00 and 06:00-10:00 UTC Mon-Fri. Costs in reports use peak (upper bound) and off-peak.
- Usage (prompt, cached, completion) is recorded per row (answer calls in `usage`, judge in `judge_usage`).
