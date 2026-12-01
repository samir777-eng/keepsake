"""LongMemEval_S, retrieval-only + abstention, on keepsake's recall (no reader model, no LLM).

    python3 -I bench/longmemeval.py [--data PATH] [--limit N [--seed S]] [--embed MODEL] [--json] [--write]

Dataset (public, MIT): LongMemEval (Wu et al., ICLR 2025), cleaned release on Hugging Face:
    https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json
Download it yourself into bench/.cache/ (git-ignored); nothing is sent anywhere. Per question, each haystack session
becomes one memory note in a fresh temp install; the question is ranked by mindex.recall (session recall@k, NDCG@5
against answer_session_ids, abstention questions `_abs` skipped as the official retrieval eval does), and run through
mindex.recall_hook (the UserPromptSubmit hook) for the gate numbers: on `_abs` questions the share where nothing is
injected; on the others hit rate, wrong-injection share and tokens.
"""
import hashlib, json, random, re, shutil, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import benchlib  # noqa: E402
from benchlib import mconfig, mind, mindex  # noqa: E402

URL = "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json"
SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"  # HF LFS oid, checked 2026-11-25
DEFAULT = HERE / ".cache" / "longmemeval_s_cleaned.json"
KS = (1, 3, 5)


def _stem(sid):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(sid))[:120] or "session"


def _one_line(s, n):
    s = " ".join(str(s).split()).replace("---", "-")
    return s if len(s) <= n else s[: n - 1] + "…"


def to_notes(entry):
    """One keepsake note per haystack session: [{session_id, stem, text}] (frontmatter + dated transcript)."""
    out = []
    dates = entry.get("haystack_dates") or [""] * len(entry["haystack_session_ids"])
    for sid, date, turns in zip(entry["haystack_session_ids"], dates, entry["haystack_sessions"]):
        first = next((t["content"] for t in turns if t.get("role") == "user"), turns[0]["content"] if turns else "")
        body = "\n\n".join(f"{t.get('role', 'user')}: {t.get('content', '')}" for t in turns)
        text = (f"---\nname: {_stem(sid)}\ndescription: {_one_line(f'{date}: {first}', 200)}\nmetadata:\n  type: reference\n"
                f"  source: observed\n---\n\nSession date: {date}\n\n{body}\n")
        out.append({"session_id": sid, "stem": _stem(sid), "text": text})
    return out


def _layout(root):
    home, data = root / "h", root / "data"
    mem = home / ".claude" / "projects" / mconfig.slug(home) / "memory"  # all sessions are global memory
    mem.mkdir(parents=True)
    (data / "state").mkdir(parents=True)
    (data / "config.json").write_bytes(json.dumps({"user_name": "Bench User", "memory_root": str(home / ".claude/projects"),
                                                  "project_roots": [], "vault": None, "journal": None, "backup": None}).encode())
    return {"home": home, "data": data, "mem": mem,
            "env": {"root": str(root), "HOME": str(home), "USERPROFILE": str(home), "MIND_DATA_DIR": str(data), "MIND_STATE_DIR": str(data / "state")}}


def run(entries, calibration, embedder=None, progress=None):
    """Score `entries` (dataset objects). `calibration`: past-prompt texts for the keyword gate (global notes use all
    of them); with `calibration` a callable, it gets the entry and returns that entry's prompts."""
    per_k = {f"recall_any@{k}": [] for k in KS} | {f"recall_all@{k}": [] for k in KS}
    ndcg, gate_rows, abs_rows, times = [], [], [], []
    root = benchlib.short_tmp("klme-")
    try:
        lay = _layout(root)
        with benchlib.temp_env(lay["env"]):
            cfg = mind.load_config()
            benchlib.refuse_outside(cfg, root)
            hook_emb, degraded = benchlib.hook_embedder(embedder), {}
            max_notes = int(mindex._settings(cfg)["max_notes"])  # the recall setting the hook applies
            for i, e in enumerate(entries):
                for f in lay["mem"].glob("*.md"):
                    f.unlink()
                for f in lay["data"].glob("index.db*"):
                    f.unlink()
                notes = to_notes(e)
                by_stem = {}
                for n in notes:
                    (lay["mem"] / f"{n['stem']}.md").write_bytes(n["text"].encode())
                    by_stem[n["stem"]] = n["session_id"]
                benchlib.approve_all(lay, notes)
                db = mindex.connect(lay["data"] / "index.db")
                mindex.update(cfg, db, embedder)
                prompts = calibration(e) if callable(calibration) else calibration
                mindex.calibrate_bm25(cfg, db, [(p, "") for p in prompts])
                if embedder is not None:
                    mindex.calibrate(cfg, db, embedder, [(p, "") for p in prompts])
                q, gold = e["question"], set(e["answer_session_ids"])
                is_abs = str(e["question_id"]).endswith("_abs")
                if not is_abs:
                    ranked = [by_stem.get(h["stem"]) for h in mindex.recall(cfg, q[:2000], k=10, db=db, embedder=embedder)]
                    for k in KS:
                        per_k[f"recall_any@{k}"].append(benchlib.recall_any_at_k(ranked, gold, k))
                        per_k[f"recall_all@{k}"].append(benchlib.recall_all_at_k(ranked, gold, k))
                    ndcg.append(benchlib.ndcg_at_k(ranked, gold, 5))
                info = {}
                t0 = time.perf_counter()
                block = mindex.recall_hook(cfg, {"prompt": q, "cwd": str(lay["home"])}, db=db, embedder=hook_emb,
                                           state_dir=str(lay["data"] / "state"), info=info)
                times.append((time.perf_counter() - t0) * 1000)
                db.close()
                injected = [by_stem.get(Path(p).stem) for p in info.get("shown", [])] if block else []
                if info.get("degraded"):
                    degraded[info["degraded"]] = degraded.get(info["degraded"], 0) + 1
                row = {"kind": "none" if is_abs else "answerable", "gold": [] if is_abs else sorted(gold),
                       "injected": injected, "tokens": benchlib.approx_tokens(block), "stale_ok": None}
                (abs_rows if is_abs else gate_rows).append(row)
                if progress:
                    progress(i + 1, len(entries))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    mean = lambda v: sum(v) / len(v) if v else None
    gate = benchlib.summarize(gate_rows)  # the non-_abs questions only
    ab = benchlib.summarize(abs_rows)  # _abs: any injection (even the related answer_*_abs session) is wrong
    res = {"n": len(entries), "n_retrieval": len(ndcg), "n_abstention": len(abs_rows),
           **{k: mean(v) for k, v in per_k.items()}, "ndcg@5": mean(ndcg),
           "abstain_abs": ab["abstain_none"], "abs_wrong_prompts": ab["prompts_with_wrong"], "abs_tokens_mean": ab["tokens_mean"],
           "gate_hit_rate": gate["hit_rate"], "wrong_note_share": gate["wrong_note_share"],
           "prompts_with_wrong": gate["prompts_with_wrong"], "tokens_mean": gate["tokens_mean"],
           "counts": {"gate": gate["counts"], "abs": ab["counts"]}, "max_notes": max_notes, "degraded": degraded,
           "latency_p50_ms": benchlib.percentile(times, 0.5), "latency_p95_ms": benchlib.percentile(times, 0.95),
           "mode": "hybrid" if embedder is not None else "keyword", "model": getattr(embedder, "name", None)}
    return res


def stratum(e):
    """A question's stratum for sampling: "abstention" for `_abs` ids, else its question_type."""
    return "abstention" if str(e["question_id"]).endswith("_abs") else e.get("question_type", "?")


def type_mix(entries):
    out = {}
    for e in entries:
        out[stratum(e)] = out.get(stratum(e), 0) + 1
    return dict(sorted(out.items()))


def sample(entries, n, seed=0):
    """A seeded sample of n entries, stratified by stratum() with proportional allocation (largest remainder), in
    dataset order. The dataset is ordered by type, so its first n questions are all one type; this is not."""
    if n >= len(entries):
        return list(entries)
    groups = {}
    for i, e in enumerate(entries):
        groups.setdefault(stratum(e), []).append(i)
    quota = {k: len(v) * n / len(entries) for k, v in groups.items()}
    take = {k: int(q) for k, q in quota.items()}
    for k in sorted(quota, key=lambda k: (-(quota[k] - take[k]), k))[: n - sum(take.values())]:
        take[k] += 1
    rng = random.Random(seed)
    chosen = sorted(i for k in sorted(groups) for i in rng.sample(groups[k], take[k]))
    return [entries[i] for i in chosen]


def other_questions(entries, cap=300):
    """Calibration pool per entry: `cap` + 1 dataset questions spread evenly over the whole file, minus the entry's
    own question (then at most `cap`). They overlap with the scored questions: each question's gate is calibrated on
    OTHER questions, which are scored themselves in their own turn; a question never calibrates its own gate."""
    qs = [(e["question_id"], e["question"]) for e in entries]
    n = min(cap + 1, len(qs))
    pool = [qs[round(i * (len(qs) - 1) / max(n - 1, 1))] for i in range(n)] if qs else []
    return lambda e: [q for qid, q in pool if qid != e["question_id"]][:cap]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", default=str(DEFAULT))
    ap.add_argument("--limit", type=int, help="score a seeded, type-stratified sample of N questions")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--embed", help="Ollama embedding model for hybrid mode (slow)"); ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true", help="record the result in bench/RESULTS.md")
    a = ap.parse_args(argv)
    path = Path(a.data)
    if not path.is_file():
        raise SystemExit(f"dataset not found: {path}\ndownload it (public, MIT) into bench/.cache/:\n  curl -L -o {DEFAULT} {URL}")
    digest = sha256(path)
    entries = json.loads(path.read_text(encoding="utf-8"))
    pool = other_questions(entries)
    chosen = sample(entries, a.limit, a.seed) if a.limit else entries
    emb = None
    if a.embed:
        if not benchlib.ollama_ready(a.embed):
            raise SystemExit(f"Ollama does not answer with {a.embed}; run without --embed for keyword mode")
        emb = mindex.Ollama(a.embed, timeout=60)
    t0 = time.time()
    res = run(chosen, pool, embedder=emb, progress=lambda i, n: print(f"\r{i}/{n}", end="", file=sys.stderr, flush=True))
    print(file=sys.stderr)
    res.update({"file": path.name, "sha256_ok": digest == SHA256, "limit": a.limit, "seed": a.seed if a.limit else None,
                "type_mix": type_mix(chosen), "seconds": round(time.time() - t0, 1)})
    print(json.dumps(res, indent=1) if a.json else "\n".join(f"{k}: {v}" for k, v in res.items()))
    if a.write:
        import run as bench_run
        key = f"longmemeval-{res['mode']}" + (f"-sample{a.limit}-seed{a.seed}" if a.limit else "")
        bench_run.write_section(HERE / "RESULTS.md", key, report(res, len(entries)))
    return res


def report(res, total):
    def ci(k, n):
        w = benchlib.wilson(k, n)
        return f" [{w[0] * 100:.0f}-{w[1] * 100:.0f}%] {k}/{n}" if w else ""
    nr = res["n_retrieval"]
    # recall@k values are shares of 0/1 outcomes over the retrieval questions: shown with their count and interval
    f = lambda v: "n/a" if v is None else f"{v:.3f}" + ci(round(v * nr), nr)
    g, a = res["counts"]["gate"], res["counts"]["abs"]
    pct = lambda v, c=None: "n/a" if v is None else f"{v * 100:.1f}%" + (ci(*c) if c else "")
    import datetime, platform, run as bench_run
    scope = (f"a seeded type-stratified sample of {res['n']} of {total} questions (--limit {res['limit']} --seed {res['seed']})"
             if res.get("limit") else f"all {res['n']} questions")
    mix = ", ".join(f"{k} {v}" for k, v in res["type_mix"].items())
    return "\n".join([
        f"## LongMemEval_S (cleaned), retrieval-only + abstention, {res['mode']} mode{', ' + res['model'] if res['model'] else ''}",
        f"Run {datetime.date.today().isoformat()} at commit {bench_run.commit()}, Python {platform.python_version()}: {scope}; "
        f"file {res['file']} (sha256 {'matches' if res['sha256_ok'] else 'DOES NOT match'} the published one). "
        "Each haystack session is one note in a fresh temp memory; no reader model, so these are retrieval numbers, not "
        "QA accuracy. Gate calibrated per question on 300 other dataset questions spread over the file (they are scored too, in their own turn). "
        f"Question mix: {mix}.", "",
        f"- Session retrieval over {res['n_retrieval']} non-abstention questions (mindex.recall ranking): "
        f"recall_any@1/3/5 {f(res['recall_any@1'])} / {f(res['recall_any@3'])} / {f(res['recall_any@5'])}; "
        f"recall_all@1/3/5 {f(res['recall_all@1'])} / {f(res['recall_all@3'])} / {f(res['recall_all@5'])}; "
        f"NDCG@5 {'n/a' if res['ndcg@5'] is None else format(res['ndcg@5'], '.3f')}. [95% Wilson interval] count/total.",
        f"- Gate (mindex.recall_hook, at most {res['max_notes']} notes) on the {res['n_retrieval']} non-abstention questions: "
        f"injects an answer session on {pct(res['gate_hit_rate'], g['hit_rate'])}; wrong-note share "
        f"{pct(res['wrong_note_share'])} ({g['wrong_note_share'][0]}/{g['wrong_note_share'][1]} notes, no interval), prompts with a wrong note {pct(res['prompts_with_wrong'], g['prompts_with_wrong'])}; {res['tokens_mean']:.1f} tokens per prompt (chars/4, first-prompt cost).",
        f"- Gate on the {res['n_abstention']} `_abs` questions: injects nothing on {pct(res['abstain_abs'], a['abstain_none'])}; any injection "
        f"there counts as wrong, including the related `answer_*_abs` session; "
        f"{(res['abs_tokens_mean'] or 0):.1f} tokens per prompt.",
        (f"- Prompts that ran degraded (embedding over the hook's {benchlib.HOOK_EMBED_TIMEOUT} s timeout, keyword-only): "
         f"{sum(res['degraded'].values())} ({', '.join(f'{k}: {v}' for k, v in res['degraded'].items())})." if res["degraded"]
         else "- No prompt ran degraded." if res["mode"] == "hybrid" else "- Keyword mode (no embeddings)."),
        f"- Runtime {res['seconds']} s; hook latency p50 {res['latency_p50_ms']:.1f} ms, p95 {res['latency_p95_ms']:.1f} ms (machine-dependent).", ""])


if __name__ == "__main__":
    main(sys.argv[1:])
