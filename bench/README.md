# bench/ — harm-reporting benchmark (B8)

What keepsake's recall costs and how often it is wrong, on public data anyone can rerun. Not part of the plugin
payload. Stdlib only, Python 3.9+. No LLM anywhere in scoring.

```
python3 -I bench/run.py                    # synthetic corpus, keyword-only recall
python3 -I bench/run.py --mode hybrid      # + embeddings via local Ollama (mind init's model); falls back to keyword, and says so
python3 -I bench/longmemeval.py --limit 60 # LongMemEval_S: a seeded, type-stratified sample (--seed, default 0); no --limit = all 500
# add --write to record a run in bench/RESULTS.md, --json for raw numbers
```

## Isolation

Every run copies the corpus into a fresh temp tree (`HOME`, `USERPROFILE` (what `Path.home()` reads on Windows),
`MIND_DATA_DIR`, `MIND_STATE_DIR` all inside it,
`MIND_CONFIG` unset) under `/tmp` (override with `KEEPSAKE_BENCH_TMP`), refuses to start if the resolved memory root,
data dir or home is outside it, restores the environment and deletes the tree afterwards. The real data dir is never
read or written; a test points `HOME`/`MIND_DATA_DIR` at a sentinel tree and checks every byte and mtime in it is unchanged
after a run. The default `/tmp` base is POSIX; on Windows set `KEEPSAKE_BENCH_TMP` to a short folder (not tested there). Short temp paths matter: the hook's pointer line is capped at 258 characters including the note's
path, so a long path would cut descriptions and skew the token and stale numbers.

## What is measured

Each question is sent, as the user's prompt with the session's project as `cwd`, to `mindex.recall_hook`: the same
function the UserPromptSubmit hook calls. The gate is calibrated first (`mindex.calibrate_bm25`, plus
`mindex.calibrate` in hybrid) on `calibration.json`, 240 synthetic past prompts that are never scored. Shipped recall
settings are used unchanged; nothing is tuned, so dev and test are reported side by side only as a stability check.

- **hit rate**: answerable + stale questions with at least one gold note injected. A hit means the gold note's pointer
  line (name, current claim cut to fit, path) was injected; whether the shown text contains the answer is not checked
  (except for stale questions, below).
- **wrong-note share**: injected notes that are neither gold nor listed in the question's `also_ok` / all injected
  notes (for `none` and `off_domain` every injected note is wrong); **prompts with a wrong note**: share of all
  prompts. `also_ok` (5 questions) holds notes the corpus author reviewed against their text as also useful for that
  prompt (e.g. the Arabic-invoice rendering note for a question on digits in Arabic invoices); such a note is neither
  a hit nor wrong. **non-gold share (strict)**: every injected note that is not gold counts, `also_ok` or not.
- **abstention**: share of `none` (on-topic-sounding, no note answers) and `off_domain` prompts with nothing injected.
- **tokens / prompt**: characters / 4 (rounded up) of the injected block, the estimate keepsake itself uses
  (`mstate.approx_tokens`); per-row tiktoken counts are added when `tiktoken` happens to be installed.
- **stale correct**: for notes whose value changed (a Save-format `now:` History line), the gold note is injected,
  its line shows the current value, and the old value appears only after "was:".
- **conflicts** precision / recall: `mconflicts.find` on the whole corpus against 7 hand-labelled contradictory
  pairs (`corpus/conflicts.json`), plus how many of 7 look-alike non-conflicts it flags.
- Every prompt-level rate (hit, prompts with a wrong note, abstention, stale correct, recall@k) is shown as value
  [95% Wilson interval] count/total. The note-level shares (wrong-note, non-gold) are shown with their counts only:
  the notes injected for one prompt are not independent trials, so a binomial interval would be too narrow.
- **hybrid timeouts**: indexing and calibration embed with a long timeout, but the hook call gets the hook's own 2 s
  (`benchlib.hook_embedder`, as `mindex.embedder_from_config` builds it), so a slow embedding degrades that prompt to
  keyword-only exactly as it would live; the report counts such prompts.
- **latency**: p50 / p95 of the in-process hook call on a warm index (machine-dependent, reported separately).

Baselines in the same table: **no memory** (nothing injected: 0 tokens, 0 hits, perfect abstention); **project
MEMORY.md**, what Claude Code's auto memory loads natively without recall: the MEMORY.md index of the cwd's project
folder (outside every project, the home folder's, which is the global memory here); and **project + global
MEMORY.md**, a generous variant that also gives every project session the global index (native loads one, so this
overstates what a plain install sees). Both as written, once per session. Every note listed counts as injected, so a
gold note in a folder the session does not load is a miss; stale lines show the old value (MEMORY.md is not
superseded). Their tokens are the MEMORY.md bytes / 4: per session (the "1 prompt per session" row) and spread over an
assumed 10 prompts per session (`benchlib.PROMPTS_PER_SESSION`). keepsake's tokens are the first-prompt cost of each
prompt: the bench sends no session id, so the hook's once-per-session dedup and session budget never apply.

## Corpus and questions

`corpus/` holds 160 notes in keepsake's real note format (frontmatter with name / description / metadata.type /
source / created, MEMORY.md per folder) for one fictional freelance developer: a global folder (46: user, feedback,
reference) and five fictional projects (harbor-ledger, orbit-api, fern-garden, quill-docs, tidepool-ml; 22-25 each).
Four notes are in Arabic (Modern Standard); of the 11 Arabic questions 5 are Modern Standard and 6 Egyptian. Eleven notes are **stale** (a Save-format `- DATE: now: … (Name: "quote")` line supersedes
the description; one more carries an `also:` line) and the **contradiction set** is 7 pairs that disagree on a port,
a version, a CI queue or by negation, plus 7 look-alike pairs on different subjects. `corpus/facts.json` is the
structured fact sheet (note id → key: value facts, and for stale notes the old and current value).
`test_bench.py` checks the format, unique ids, that every gold id exists, and that no private path (`/Users/<name>/`,
`/home/<name>/`, `C:\Users\`) appears in the corpus, questions or calibration prompts. Personal terms (the owner's
names, real project names) are never written in published code: they are read from a git-ignored `bench/.denylist`
(one term per line) or the file named by `KEEPSAKE_BENCH_DENYLIST`; without one only the generic checks run. With a
denylist, a test also checks that no term appears in `bench/`, `test_bench.py` or the README's B8 section. Without one
that test is skipped; `KEEPSAKE_REQUIRE_DENYLIST=1` turns the skip into a failure. Before publishing (B7), run
`KEEPSAKE_REQUIRE_DENYLIST=1 ./check.sh` on a machine that has the denylist, so a missing list cannot pass silently.

**Where the corpus comes from, and why the hit rate is optimistic.** The corpus is fictional, but it was modelled on
a solo developer's workflow much like the author's own (coding conventions, a few client projects, Arabic and English
docs), and keepsake's recall settings were tuned on the author's private notes of that kind. Review round 1 found
notes that re-skinned the author's real rules and machines; they were replaced by clearly different topics and values
(a PDF-template review rule, log retention, Buildkite queues, Firebase emulator ports, and others), and their
questions were rewritten from the new facts by the same question-writing agent. Expect hit rate and abstention to be
better here than on a stranger's memory.

**How blindness was approximated (not truly blind).** The corpus and the fact sheet were written by one author
(an AI agent). The questions and the calibration prompts were then written by a separate agent instance that was
given only `facts.json` (not the notes) and told to use fresh wording: different verbs and nouns, phrased as a
developer asks mid-task. It is the same model family as the corpus author, and the fact sheet itself is close to
the notes' content (values such as port numbers or library names are shared by necessity), so vocabulary overlap is
reduced, not removed. Treat the absolute hit rate as optimistic; the harm numbers (wrong injections, abstention,
tokens) do not depend on that overlap in the same way. Splits (dev/test) were assigned by a hash of the question id
after the questions were written (`benchlib.split_for`: parity of the SHA-256 of the id; a test checks the file). One correction was made afterwards: the stale question on the
rate limit had `current`/`old` copied from an earlier fact-sheet wording ("200 per minute"); they were set to the
note's exact words ("200 requests per minute" / "100 requests per minute"), prompt unchanged.

## LongMemEval_S

LongMemEval (Wu et al., "LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory", ICLR 2025),
cleaned release; facts checked on 2026-11-25:
- Repository and README: https://github.com/xiaowu0162/LongMemEval — "The LongMemEval dataset is officially released
  at huggingface.co/datasets/xiaowu0162/longmemeval-cleaned"; the original `xiaowu0162/longmemeval` card says it is
  deprecated and replaced by `longmemeval-cleaned`.
- File: https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json
  (277,383,467 bytes, sha256 `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`; the script checks it).
- License: MIT (dataset card `license: mit`; repository LICENSE "MIT License, Copyright (c) 2024 Di Wu").
- Format: a list of 500 questions with `question_id`, `question_type`, `question`, `answer`, `question_date`,
  `haystack_session_ids`, `haystack_dates`, `haystack_sessions` (lists of `{role, content, has_answer?}` turns, about
  40-50 sessions per question in S) and `answer_session_ids`. A `question_id` ending in `_abs` is an abstention
  question (30); the official retrieval evaluation skips them, and so does this one.

```
curl -L -o bench/.cache/longmemeval_s_cleaned.json \
  https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json
```

`bench/.cache/` is git-ignored; the data is never committed and nothing is uploaded. Per question each haystack
session becomes one global note (description: date + first user turn; body: the dated transcript) in a fresh temp
memory. Retrieval: `mindex.recall` ranking → session recall_any@1/3/5 (at least one answer session in the top k),
recall_all@1/3/5 (all of them) and NDCG@5 (binary relevance) against `answer_session_ids`. Gate:
`mindex.recall_hook` on every question (calibrated on 300 dataset questions spread evenly over the file, never the question itself; they are also
scored in their own turn, so calibration and scoring prompts overlap across questions):
the share of `_abs` questions where it injects nothing, and hit rate / wrong-note share / tokens computed on the
non-`_abs` questions only (at most `max_notes` notes, read from the recall settings). On an `_abs` question every
injection counts as wrong, including the related `answer_*_abs` session the dataset lists for it: the question asks
about something that never happened, so the right behaviour is to inject nothing.
These are retrieval numbers with no reader model, not QA accuracy, and are not comparable with published end-to-end
LongMemEval scores.

## Approval ledger (B6c)

If B6c holds notes written outside keepsake until the user approves them, the bench must mark every corpus note
approved: that is one function, `benchlib.approve_all(layout, notes)` (a no-op today), already called by both
runners right after the corpus is copied into the temp install.

Results: `RESULTS.md` (written by the runners). Notes on the 2026-11-25 runs, not written by a runner:
- Run times on the author's laptop: synthetic keyword under 1 s, hybrid ~8 s; LongMemEval_S keyword, all 500
  questions, ~65 s; hybrid on the seeded 60-question sample ~280 s (it embeds every session of every question), so a
  full 500-question hybrid run was not done.
- Hybrid numbers move slightly between runs of the same commit (e.g. hit 84.8% vs 85.6%, `_abs` silent 3/4 vs 2/4): Ollama embeddings are not
  bit-for-bit deterministic. Keyword runs are deterministic.
- On the same seeded type-stratified 60-question LongMemEval sample, hybrid ranks a little better than keyword
  (recall_any@5 1.000 vs 0.946, NDCG@5 0.925 vs 0.877) and stays silent on 2 of 4 `_abs` questions against 1 of 4 (3 of 4 in an earlier hybrid run);
  the intervals overlap at this size. (An earlier note compared the first 50 questions, which are all
  single-session-user, and wrongly said hybrid was worse; that comparison is withdrawn.)
