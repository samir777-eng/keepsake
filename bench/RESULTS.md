# Benchmark results (bench/)

Written by bench/run.py and bench/longmemeval.py; do not edit by hand.

<!-- synthetic-keyword -->
## Synthetic corpus, keyword mode
Run 2026-11-25 at commit bd7ea05, Python 3.15.2.
Corpus: 160 notes (bench/corpus). Questions: 187 (answerable 121, none 30, off_domain 25, stale 11; 11 in Arabic). Gate calibrated on 240 shipped past prompts (bench/calibration.json); shipped recall settings, nothing tuned. Tokens = characters / 4 of the injected block.

Wrong-note share: injected notes that are neither gold nor in the question's `also_ok` list (notes reviewed against their text as also correct) / all injected. Non-gold share (strict): every injected note that is not gold counts. A hit is a pointer line to a gold note being injected, not the answer text being shown.

Baselines: no memory; the project MEMORY.md, which is what Claude Code's auto memory loads natively (the cwd project's index; outside every project the home folder's, the global one here); and a generous variant that adds the global MEMORY.md to every project session. Both as written, once per session. Their tokens are the MEMORY.md bytes / 4 per session (the 1-prompt row) and that load spread over 10 prompts (assumed); a gold note in another project's folder is a miss. keepsake's tokens are the first-prompt cost of each prompt (no session id, so no per-session dedup).

Each prompt-level rate: value [95% Wilson interval] count/total; the samples are small, so read the intervals, not the first decimal. The note-level shares (wrong-note, non-gold) are shown with their counts only: the notes injected for one prompt are not independent trials, so a binomial interval would be too narrow.

All questions:

| system | hit rate | wrong-note share | non-gold share (strict) | prompts with a wrong note | abstain (none) | abstain (off-domain) | tokens / prompt | notes / prompt | stale correct |
|---|---|---|---|---|---|---|---|---|---|
| keepsake (keyword) | 75.0% [67-82] 99/132 | 52.3% 113/216 | 54.2% 117/216 | 44.9% [38-52] 84/187 | 26.7% [14-44] 8/30 | 60.0% [41-77] 15/25 | 103.0 | 1.2 | 100.0% [74-100] 11/11 |
| project MEMORY.md (native auto memory), 1 prompt per session | 70.5% [62-78] 93/132 | 98.3% 5397/5492 | 98.3% 5399/5492 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 974.8 | 29.4 | 0.0% [0-26] 0/11 |
| project MEMORY.md (native), amortised over 10 prompts | 70.5% [62-78] 93/132 | 98.3% 5397/5492 | 98.3% 5399/5492 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 97.5 | 29.4 | 0.0% [0-26] 0/11 |
| project + global MEMORY.md (generous; native loads one), 1 prompt per session | 83.3% [76-89] 110/132 | 99.0% 11588/11702 | 99.1% 11592/11702 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 2103.2 | 62.6 | 0.0% [0-26] 0/11 |
| project + global MEMORY.md (generous), amortised over 10 prompts | 83.3% [76-89] 110/132 | 99.0% 11588/11702 | 99.1% 11592/11702 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 210.3 | 62.6 | 0.0% [0-26] 0/11 |
| no memory | 0.0% [0-3] 0/132 | n/a | n/a | 0.0% [0-2] 0/187 | 100.0% [89-100] 30/30 | 100.0% [87-100] 25/25 | 0.0 | 0.0 | 0.0% [0-26] 0/11 |

Dev / test halves (keepsake only; no setting was chosen on either):

- dev (n=95): hit rate: 73.1% [61-82] 49/67, wrong-note share: 54.9% 62/113, non-gold share (strict): 56.6% 64/113, prompts with a wrong note: 45.3% [36-55] 43/95, abstain (none): 25.0% [9-53] 3/12, abstain (off-domain): 68.8% [44-86] 11/16, tokens / prompt: 104.7, notes / prompt: 1.2, stale correct: 100.0% [57-100] 5/5
- test (n=92): hit rate: 76.9% [65-85] 50/65, wrong-note share: 49.5% 51/103, non-gold share (strict): 51.5% 53/103, prompts with a wrong note: 44.6% [35-55] 41/92, abstain (none): 27.8% [12-51] 5/18, abstain (off-domain): 44.4% [19-73] 4/9, tokens / prompt: 101.2, notes / prompt: 1.1, stale correct: 100.0% [61-100] 6/6

`conflicts` on the contradiction set: 3 pairs flagged, precision 100%, recall 43% (7 true pairs); look-alike non-conflicts flagged: 0/7. Missed: feedback-unit-tests-push vs feedback-unit-tests-push-conflict, fern-push vs fern-push-conflict, harbor-python-version vs harbor-python-version-old, reference-ci-buildkite vs reference-ci-buildkite-old. False: none.

Latency (machine-dependent, warm index, in-process call of mindex.recall_hook): p50 1.6 ms, p95 2.0 ms over 187 prompts.
<!-- /synthetic-keyword -->

<!-- synthetic-hybrid -->
## Synthetic corpus, hybrid mode
Run 2026-11-25 at commit bd7ea05, Python 3.15.2.
Corpus: 160 notes (bench/corpus). Questions: 187 (answerable 121, none 30, off_domain 25, stale 11; 11 in Arabic). Gate calibrated on 240 shipped past prompts (bench/calibration.json); shipped recall settings, nothing tuned. Tokens = characters / 4 of the injected block.

Wrong-note share: injected notes that are neither gold nor in the question's `also_ok` list (notes reviewed against their text as also correct) / all injected. Non-gold share (strict): every injected note that is not gold counts. A hit is a pointer line to a gold note being injected, not the answer text being shown.

Baselines: no memory; the project MEMORY.md, which is what Claude Code's auto memory loads natively (the cwd project's index; outside every project the home folder's, the global one here); and a generous variant that adds the global MEMORY.md to every project session. Both as written, once per session. Their tokens are the MEMORY.md bytes / 4 per session (the 1-prompt row) and that load spread over 10 prompts (assumed); a gold note in another project's folder is a miss. keepsake's tokens are the first-prompt cost of each prompt (no session id, so no per-session dedup).

Each prompt-level rate: value [95% Wilson interval] count/total; the samples are small, so read the intervals, not the first decimal. The note-level shares (wrong-note, non-gold) are shown with their counts only: the notes injected for one prompt are not independent trials, so a binomial interval would be too narrow.

All questions:

| system | hit rate | wrong-note share | non-gold share (strict) | prompts with a wrong note | abstain (none) | abstain (off-domain) | tokens / prompt | notes / prompt | stale correct |
|---|---|---|---|---|---|---|---|---|---|
| keepsake (hybrid, embeddinggemma) | 85.6% [79-91] 113/132 | 35.2% 63/179 | 36.9% 66/179 | 26.2% [20-33] 49/187 | 23.3% [12-41] 7/30 | 96.0% [80-99] 24/25 | 90.9 | 1.0 | 100.0% [74-100] 11/11 |
| project MEMORY.md (native auto memory), 1 prompt per session | 70.5% [62-78] 93/132 | 98.3% 5397/5492 | 98.3% 5399/5492 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 974.8 | 29.4 | 0.0% [0-26] 0/11 |
| project MEMORY.md (native), amortised over 10 prompts | 70.5% [62-78] 93/132 | 98.3% 5397/5492 | 98.3% 5399/5492 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 97.5 | 29.4 | 0.0% [0-26] 0/11 |
| project + global MEMORY.md (generous; native loads one), 1 prompt per session | 83.3% [76-89] 110/132 | 99.0% 11588/11702 | 99.1% 11592/11702 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 2103.2 | 62.6 | 0.0% [0-26] 0/11 |
| project + global MEMORY.md (generous), amortised over 10 prompts | 83.3% [76-89] 110/132 | 99.0% 11588/11702 | 99.1% 11592/11702 | 100.0% [98-100] 187/187 | 0.0% [0-11] 0/30 | 0.0% [0-13] 0/25 | 210.3 | 62.6 | 0.0% [0-26] 0/11 |
| no memory | 0.0% [0-3] 0/132 | n/a | n/a | 0.0% [0-2] 0/187 | 100.0% [89-100] 30/30 | 100.0% [87-100] 25/25 | 0.0 | 0.0 | 0.0% [0-26] 0/11 |

Dev / test halves (keepsake only; no setting was chosen on either):

- dev (n=95): hit rate: 86.6% [76-93] 58/67, wrong-note share: 35.2% 32/91, non-gold share (strict): 36.3% 33/91, prompts with a wrong note: 26.3% [19-36] 25/95, abstain (none): 25.0% [9-53] 3/12, abstain (off-domain): 93.8% [72-99] 15/16, tokens / prompt: 89.7, notes / prompt: 1.0, stale correct: 100.0% [57-100] 5/5
- test (n=92): hit rate: 84.6% [74-91] 55/65, wrong-note share: 35.2% 31/88, non-gold share (strict): 37.5% 33/88, prompts with a wrong note: 26.1% [18-36] 24/92, abstain (none): 22.2% [9-45] 4/18, abstain (off-domain): 100.0% [70-100] 9/9, tokens / prompt: 92.1, notes / prompt: 1.0, stale correct: 100.0% [61-100] 6/6

Prompts that ran degraded (embedding over the hook's 2 s timeout, so keyword-only, as live): 0.

`conflicts` on the contradiction set: 3 pairs flagged, precision 100%, recall 43% (7 true pairs); look-alike non-conflicts flagged: 0/7. Missed: feedback-unit-tests-push vs feedback-unit-tests-push-conflict, fern-push vs fern-push-conflict, harbor-python-version vs harbor-python-version-old, reference-ci-buildkite vs reference-ci-buildkite-old. False: none.

Latency (machine-dependent, warm index, in-process call of mindex.recall_hook): p50 18.3 ms, p95 22.7 ms over 187 prompts.
<!-- /synthetic-hybrid -->

<!-- longmemeval-keyword -->
## LongMemEval_S (cleaned), retrieval-only + abstention, keyword mode
Run 2026-11-25 at commit bd7ea05, Python 3.15.2: all 500 questions; file longmemeval_s_cleaned.json (sha256 matches the published one). Each haystack session is one note in a fresh temp memory; no reader model, so these are retrieval numbers, not QA accuracy. Gate calibrated per question on 300 other dataset questions spread over the file (they are scored too, in their own turn). Question mix: abstention 30, knowledge-update 72, multi-session 121, single-session-assistant 56, single-session-preference 30, single-session-user 64, temporal-reasoning 127.

- Session retrieval over 470 non-abstention questions (mindex.recall ranking): recall_any@1/3/5 0.881 [85-91%] 414/470 / 0.957 [94-97%] 450/470 / 0.972 [95-98%] 457/470; recall_all@1/3/5 0.309 [27-35%] 145/470 / 0.791 [75-83%] 372/470 / 0.860 [83-89%] 404/470; NDCG@5 0.901. [95% Wilson interval] count/total.
- Gate (mindex.recall_hook, at most 2 notes) on the 470 non-abstention questions: injects an answer session on 71.3% [67-75%] 335/470; wrong-note share 4.4% (21/475 notes, no interval), prompts with a wrong note 4.5% [3-7%] 21/470; 96.3 tokens per prompt (chars/4, first-prompt cost).
- Gate on the 30 `_abs` questions: injects nothing on 40.0% [25-58%] 12/30; any injection there counts as wrong, including the related `answer_*_abs` session; 86.1 tokens per prompt.
- Keyword mode (no embeddings).
- Runtime 64.4 s; hook latency p50 1.9 ms, p95 2.7 ms (machine-dependent).
<!-- /longmemeval-keyword -->

<!-- longmemeval-keyword-sample60-seed0 -->
## LongMemEval_S (cleaned), retrieval-only + abstention, keyword mode
Run 2026-11-25 at commit bd7ea05, Python 3.15.2: a seeded type-stratified sample of 60 of 500 questions (--limit 60 --seed 0); file longmemeval_s_cleaned.json (sha256 matches the published one). Each haystack session is one note in a fresh temp memory; no reader model, so these are retrieval numbers, not QA accuracy. Gate calibrated per question on 300 other dataset questions spread over the file (they are scored too, in their own turn). Question mix: abstention 4, knowledge-update 9, multi-session 14, single-session-assistant 7, single-session-preference 3, single-session-user 8, temporal-reasoning 15.

- Session retrieval over 56 non-abstention questions (mindex.recall ranking): recall_any@1/3/5 0.875 [76-94%] 49/56 / 0.946 [85-98%] 53/56 / 0.946 [85-98%] 53/56; recall_all@1/3/5 0.304 [20-43%] 17/56 / 0.714 [59-82%] 40/56 / 0.839 [72-91%] 47/56; NDCG@5 0.877. [95% Wilson interval] count/total.
- Gate (mindex.recall_hook, at most 2 notes) on the 56 non-abstention questions: injects an answer session on 75.0% [62-84%] 42/56; wrong-note share 1.8% (1/57 notes, no interval), prompts with a wrong note 1.8% [0-9%] 1/56; 98.6 tokens per prompt (chars/4, first-prompt cost).
- Gate on the 4 `_abs` questions: injects nothing on 25.0% [5-70%] 1/4; any injection there counts as wrong, including the related `answer_*_abs` session; 113.0 tokens per prompt.
- Keyword mode (no embeddings).
- Runtime 7.3 s; hook latency p50 1.8 ms, p95 2.4 ms (machine-dependent).
<!-- /longmemeval-keyword-sample60-seed0 -->

<!-- longmemeval-hybrid-sample60-seed0 -->
## LongMemEval_S (cleaned), retrieval-only + abstention, hybrid mode, embeddinggemma
Run 2026-11-25 at commit bd7ea05, Python 3.15.2: a seeded type-stratified sample of 60 of 500 questions (--limit 60 --seed 0); file longmemeval_s_cleaned.json (sha256 matches the published one). Each haystack session is one note in a fresh temp memory; no reader model, so these are retrieval numbers, not QA accuracy. Gate calibrated per question on 300 other dataset questions spread over the file (they are scored too, in their own turn). Question mix: abstention 4, knowledge-update 9, multi-session 14, single-session-assistant 7, single-session-preference 3, single-session-user 8, temporal-reasoning 15.

- Session retrieval over 56 non-abstention questions (mindex.recall ranking): recall_any@1/3/5 0.875 [76-94%] 49/56 / 0.982 [91-100%] 55/56 / 1.000 [94-100%] 56/56; recall_all@1/3/5 0.250 [16-38%] 14/56 / 0.839 [72-91%] 47/56 / 0.946 [85-98%] 53/56; NDCG@5 0.925. [95% Wilson interval] count/total.
- Gate (mindex.recall_hook, at most 2 notes) on the 56 non-abstention questions: injects an answer session on 80.4% [68-89%] 45/56; wrong-note share 5.5% (3/55 notes, no interval), prompts with a wrong note 5.4% [2-15%] 3/56; 99.4 tokens per prompt (chars/4, first-prompt cost).
- Gate on the 4 `_abs` questions: injects nothing on 50.0% [15-85%] 2/4; any injection there counts as wrong, including the related `answer_*_abs` session; 70.0 tokens per prompt.
- No prompt ran degraded.
- Runtime 271.4 s; hook latency p50 15.1 ms, p95 33.3 ms (machine-dependent).
<!-- /longmemeval-hybrid-sample60-seed0 -->
