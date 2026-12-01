"""Harm-reporting benchmark on the synthetic corpus (no private data, no LLM in scoring).

    python3 -I bench/run.py [--mode keyword|hybrid] [--model NAME] [--split all|dev|test] [--json] [--write]

keyword (default): keyword-only recall, as with no embed_model configured. hybrid: also embeddings through a local
Ollama (default model: the one `mind init` configures); when Ollama does not answer with that model the run says so
and falls back to keyword. --write records the result in bench/RESULTS.md (its own section per mode).
"""
import datetime, json, platform, re, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import benchlib  # noqa: E402
from benchlib import mindex  # noqa: E402

COLS = (("hit_rate", "hit rate"), ("wrong_note_share", "wrong-note share"), ("non_gold_share", "non-gold share (strict)"),
        ("prompts_with_wrong", "prompts with a wrong note"),
        ("abstain_none", "abstain (none)"), ("abstain_off_domain", "abstain (off-domain)"),
        ("tokens_mean", "tokens / prompt"), ("notes_per_prompt", "notes / prompt"), ("stale_correct", "stale correct"))


NOTE_LEVEL = ("wrong_note_share", "non_gold_share")  # shares over injected notes, not over prompts


def fmt(v, key, counts=None):
    """A rate as "71.2% [62.4-78.6] 87/121" (95% Wilson interval, then the counts); means as plain numbers."""
    if v is None:
        return "n/a"
    if key in ("tokens_mean", "notes_per_prompt"):
        return f"{v:.1f}"
    k, n = (counts or {}).get(key, (None, None))
    if n is None:
        return f"{v * 100:.1f}%"
    if key in NOTE_LEVEL:  # injected notes of one prompt are not independent trials: no binomial interval
        return f"{v * 100:.1f}% {k}/{n}"
    lo, hi = benchlib.wilson(k, n)
    return f"{v * 100:.1f}% [{lo * 100:.0f}-{hi * 100:.0f}] {k}/{n}"


def table(res, split):
    head = "| system | " + " | ".join(c for _, c in COLS) + " |"
    rows = [head, "|" + "---|" * (len(COLS) + 1)]
    label = f"keepsake ({res['mode']}{', ' + res['model'] if res['model'] else ''})"
    pps = res["prompts_per_session"]
    for name, s in ((label, res["summary"][split]),
                    ("project MEMORY.md (native auto memory), 1 prompt per session", res["baselines"]["memory_md_1"][split]),
                    (f"project MEMORY.md (native), amortised over {pps} prompts", res["baselines"]["memory_md_amortised"][split]),
                    ("project + global MEMORY.md (generous; native loads one), 1 prompt per session", res["baselines"]["memory_md_global_1"][split]),
                    (f"project + global MEMORY.md (generous), amortised over {pps} prompts", res["baselines"]["memory_md_global_amortised"][split]),
                    ("no memory", res["baselines"]["no_memory"][split])):
        rows.append(f"| {name} | " + " | ".join(fmt(s[k], k, s.get("counts")) for k, _ in COLS) + " |")
    return "\n".join(rows)


def commit():
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", ".", ":!bench/RESULTS.md"], cwd=HERE.parent,
                               capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()  # the results file itself does not count
        return sha + (" (+ uncommitted changes)" if dirty else "")
    except OSError:
        return "unknown"


def counts(questions):
    out = {}
    for q in questions:
        out[q["kind"]] = out.get(q["kind"], 0) + 1
    ar = sum(1 for q in questions if re.search("[؀-ۿ]", q["prompt"]))
    return out, ar


def report(res, questions, note=""):
    kinds, ar = counts(questions)
    c, lat = res["conflicts"], res["latency"]
    pct = lambda v: "n/a" if v is None else f"{v * 100:.0f}%"
    lines = [f"## Synthetic corpus, {res['mode']} mode",
             f"Run {datetime.date.today().isoformat()} at commit {commit()}, Python {platform.python_version()}. {note}".rstrip(),
             f"Corpus: {res['notes']} notes (bench/corpus). Questions: {res['questions']} "
             f"({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))}; {ar} in Arabic). "
             f"Gate calibrated on {res['calibration_prompts']} shipped past prompts (bench/calibration.json); "
             f"shipped recall settings, nothing tuned. Tokens = characters / 4 of the injected block"
             f"{' (tiktoken also recorded per row)' if res['tiktoken'] else ''}.", "",
             "Wrong-note share: injected notes that are neither gold nor in the question's `also_ok` list (notes reviewed "
             "against their text as also correct) / all injected. Non-gold share (strict): every injected note that is not "
             "gold counts. A hit is a pointer line to a gold note being injected, not the answer text being shown.", "",
             "Baselines: no memory; the project MEMORY.md, which is what Claude Code's auto memory loads natively (the cwd "
             "project's index; outside every project the home folder's, the global one here); and a generous variant that "
             "adds the global MEMORY.md to every project session. Both as written, once per session. Their tokens "
             "are the MEMORY.md bytes / 4 per session (the 1-prompt row) and that load spread over "
             f"{res['prompts_per_session']} prompts (assumed); a gold note in another project's folder is a miss. keepsake's "
             "tokens are the first-prompt cost of each prompt (no session id, so no per-session dedup).", "",
             "Each prompt-level rate: value [95% Wilson interval] count/total; the samples are small, so read the "
             "intervals, not the first decimal. The note-level shares (wrong-note, non-gold) are shown with their counts "
             "only: the notes injected for one prompt are not independent trials, so a binomial interval would be too narrow.", "",
             "All questions:", "", table(res, "all"), "",
             "Dev / test halves (keepsake only; no setting was chosen on either):", ""]
    for sp in ("dev", "test"):
        s = res["summary"][sp]
        lines.append(f"- {sp} (n={s['n']}): " + ", ".join(f"{c_}: {fmt(s[k], k, s.get('counts'))}" for k, c_ in COLS))
    if res["mode"] == "hybrid":
        d = res["degraded"]
        lines += ["", f"Prompts that ran degraded (embedding over the hook's {benchlib.HOOK_EMBED_TIMEOUT} s timeout, so keyword-only, as "
                  f"live): {sum(d.values())}" + (f" ({', '.join(f'{k}: {v}' for k, v in d.items())})" if d else "") + "."]
    lines += ["", f"`conflicts` on the contradiction set: {c['found']} pairs flagged, precision {pct(c['precision'])}, "
              f"recall {pct(c['recall'])} ({c['gold']} true pairs); look-alike non-conflicts flagged: "
              f"{c['lookalikes_flagged']}/{c['lookalikes']}. Missed: {', '.join(' vs '.join(p) for p in c['missed_pairs']) or 'none'}. "
              f"False: {', '.join(' vs '.join(p) for p in c['false_pairs']) or 'none'}.", "",
              f"Latency (machine-dependent, warm index, in-process call of mindex.recall_hook): p50 {lat['p50_ms']:.1f} ms, "
              f"p95 {lat['p95_ms']:.1f} ms over {lat['n']} prompts.", ""]
    return "\n".join(lines)


def write_section(path, key, text):
    """Replace (or append) the block between <!-- key --> markers in a results file."""
    path = Path(path)
    old = path.read_text(encoding="utf-8") if path.is_file() else "# Benchmark results (bench/)\n\nWritten by bench/run.py and bench/longmemeval.py; do not edit by hand.\n"
    block = f"<!-- {key} -->\n{text.strip()}\n<!-- /{key} -->"
    pat = re.compile(rf"<!-- {re.escape(key)} -->.*?<!-- /{re.escape(key)} -->", re.S)
    new = pat.sub(lambda m: block, old) if pat.search(old) else old.rstrip() + "\n\n" + block + "\n"
    path.write_bytes((new if new.endswith("\n") else new + "\n").encode())


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", choices=("keyword", "hybrid"), default="keyword")
    ap.add_argument("--model", default=None, help="Ollama embedding model for hybrid (default: mind init's)")
    ap.add_argument("--split", choices=("all", "dev", "test"), default="all")
    ap.add_argument("--json", action="store_true"); ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    calibration = json.loads((HERE / "calibration.json").read_text(encoding="utf-8"))
    probs = benchlib.validate(HERE / "corpus", questions, calibration)
    if probs:
        raise SystemExit("corpus/questions invalid:\n" + "\n".join(probs))
    if a.split != "all":
        questions = [q for q in questions if q["split"] == a.split]
    mode, emb, note = a.mode, None, ""
    if mode == "hybrid":
        import minit
        model = a.model or minit.EMBED_MODEL
        if benchlib.ollama_ready(model):
            emb = mindex.Ollama(model, timeout=30)
        else:
            mode, note = "keyword", f"Hybrid requested but Ollama did not answer with {model}: ran keyword-only."
            print(note, file=sys.stderr)
    res = benchlib.run(HERE / "corpus", questions, calibration, mode=mode, embedder=emb)
    if a.json:
        print(json.dumps({k: v for k, v in res.items() if k != "env"}, indent=1, ensure_ascii=False))
    else:
        print(report(res, questions, note))
    if a.write:
        write_section(HERE / "RESULTS.md", f"synthetic-{mode}", report(res, questions, note))
    return res


if __name__ == "__main__":
    main(sys.argv[1:])
