"""B8 harm-reporting benchmark: corpus loading/validation, metrics, baselines and the runner.

Stdlib only (Python 3.9+). The runner copies the corpus into a fresh temp HOME + MIND_DATA_DIR + MIND_STATE_DIR, runs
every question through `mindex.recall_hook` (the function the UserPromptSubmit hook calls), and deletes the temp
tree afterwards. It never reads or writes the real data dir: every keepsake path is resolved from the temp env.
No LLM anywhere in scoring.
"""
import contextlib, hashlib, json, math, os, re, shutil, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mconfig, mconflicts, mind, mindex  # noqa: E402

TYPES = {"user", "feedback", "project", "reference"}
KINDS = {"answerable", "none", "off_domain", "stale"}
GLOBAL = "global"  # corpus folder that becomes the global memory dir
# Private paths must never appear in the public corpus, questions or calibration prompts. Generic patterns live here;
# personal terms (names, real project names) are never written in published code: they are read from a git-ignored
# file, bench/.denylist (one term per line, # comments), or the file named by KEEPSAKE_BENCH_DENYLIST. Without one,
# only the generic checks run.
GENERIC_PRIVATE = re.compile(r"/Users/[^/\s]+/|/home/[^/\s]+/|[A-Za-z]:\\Users\\|\.claude/projects/-Users-", re.I)
DENYLIST = HERE / ".denylist"


def private_terms():
    """The local denylist's terms (lower-case), or [] when there is none."""
    path = Path(os.environ.get("KEEPSAKE_BENCH_DENYLIST") or DENYLIST)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [l.strip().lower() for l in lines if l.strip() and not l.lstrip().startswith("#")]


def denylist_status():
    """"ok" (a denylist with terms), "missing" (none: the published-files check is skipped) or "required-missing"
    (none, but KEEPSAKE_REQUIRE_DENYLIST=1 asks for one: the check fails; set it before publishing, B7)."""
    if private_terms():
        return "ok"
    return "required-missing" if os.environ.get("KEEPSAKE_REQUIRE_DENYLIST") == "1" else "missing"


def leaks(text, terms):
    """The first private path or term found in `text`, or None."""
    m = GENERIC_PRIVATE.search(text or "")
    if m:
        return m.group(0)
    low = (text or "").lower()
    return next((t for t in terms if t in low), None)
ENV_KEYS = ("HOME", "USERPROFILE", "MIND_DATA_DIR", "MIND_STATE_DIR", "MIND_CONFIG")  # Path.home(): HOME, or USERPROFILE on Windows


# ---------------------------------------------------------------------------------------------------- corpus
def split_for(question_id):
    """dev or test for a question, by the parity of the SHA-256 of its id: assigned after the questions were written,
    reproducible by anyone, and blind to the question's content."""
    return "dev" if int(hashlib.sha256(str(question_id).encode()).hexdigest(), 16) % 2 == 0 else "test"


def load_corpus(corpus_dir):
    """Every note of the corpus (MEMORY.md excluded): [{id, folder, file, text, fm, name, description, type}]."""
    out = []
    for folder in sorted(p for p in Path(corpus_dir).iterdir() if p.is_dir()):
        for f in sorted(folder.glob("*.md")):
            if f.name == "MEMORY.md":
                continue
            text = f.read_text(encoding="utf-8")
            fm = mind.frontmatter_all(text) if mind._fm_bounds(text) else {}
            unq = lambda s: s.strip().strip("'\"")
            out.append({"id": f.stem, "folder": folder.name, "file": f, "text": text, "fm": fm,
                        "name": unq(fm.get("name", f.stem)), "description": unq(fm.get("description", "")),
                        "type": mind.note_type(fm)})
    return out


def validate(corpus_dir, questions, calibration=None, private_terms=None):
    """Problems (strings) with the corpus, the questions and the calibration pool; [] when all is well.
    `private_terms` defaults to the local denylist (see private_terms())."""
    terms = [t.lower() for t in (globals()["private_terms"]() if private_terms is None else private_terms)]
    def _leak(where, text):
        hit = leaks(text, terms)
        return [f"{where}: leak: private name or path {hit!r}"] if hit else []
    probs, notes = [], load_corpus(corpus_dir)
    folders = {n["folder"] for n in notes}
    seen = {}
    for n in notes:
        if n["id"] in seen:
            probs.append(f"duplicate note id {n['id']} ({seen[n['id']]} and {n['folder']})")
        seen.setdefault(n["id"], n["folder"])
        if not n["fm"]:
            probs.append(f"{n['id']}: no frontmatter"); continue
        if n["name"] != n["id"]:
            probs.append(f"{n['id']}: name {n['name']!r} differs from the file name")
        if not n["description"]:
            probs.append(f"{n['id']}: no description")
        if n["type"] not in TYPES:
            probs.append(f"{n['id']}: type {n['type']!r} not one of {sorted(TYPES)}")
        probs += _leak(n["id"], n["text"])
    by_id = {n["id"]: n for n in notes}
    qids = set()
    for q in questions:
        qid = q.get("id")
        if qid in qids:
            probs.append(f"duplicate question id {qid}")
        qids.add(qid)
        kind, gold = q.get("kind"), q.get("gold")
        if kind not in KINDS:
            probs.append(f"{qid}: kind {kind!r}"); continue
        if q.get("split") not in ("dev", "test"):
            probs.append(f"{qid}: split must be dev or test")
        if q.get("project") not in folders - {GLOBAL} | {""}:
            probs.append(f"{qid}: project {q.get('project')!r} is not a corpus project or ''")
        if len(str(q.get("prompt", "")).split()) < 4:
            probs.append(f"{qid}: prompt under 4 words (the hook would skip it)")
        if not isinstance(gold, list) or (kind in ("answerable", "stale")) != bool(gold):
            probs.append(f"{qid}: {kind} needs {'a non-empty' if kind in ('answerable', 'stale') else 'an empty'} gold list")
            gold = gold if isinstance(gold, list) else []
        for g in gold:
            if g not in by_id:
                probs.append(f"{qid}: gold note {g} does not exist")
        for g in q.get("also_ok", []):
            if g not in by_id:
                probs.append(f"{qid}: also_ok note {g} does not exist")
            if g in gold:
                probs.append(f"{qid}: also_ok repeats a gold note ({g})")
        if kind == "stale":
            if not (q.get("current") and q.get("old")):
                probs.append(f"{qid}: stale needs current and old")
            elif gold and gold[0] in by_id:
                n = by_id[gold[0]]
                cur = mind.current_claim(n["description"], n["text"])
                if not cur["date"] or q["current"] not in cur["claim"] or q["old"] not in cur["was"]:
                    probs.append(f"{qid}: current/old do not match the note's History (`now:` line)")
        probs += _leak(qid, q.get("prompt"))
    for i, c in enumerate(calibration or []):
        if c.get("project") not in folders - {GLOBAL} | {""} or len(str(c.get("prompt", "")).split()) < 4:
            probs.append(f"calibration[{i}]: needs a prompt of 4+ words and a corpus project or ''")
        probs += _leak(f"calibration[{i}]", c.get("prompt"))
    cf = Path(corpus_dir) / "conflicts.json"
    if cf.is_file():
        data = json.loads(cf.read_text(encoding="utf-8"))
        for pair in data.get("conflicts", []) + data.get("lookalikes", []):
            for x in pair:
                if x not in by_id:
                    probs.append(f"conflicts.json: note {x} does not exist")
    return probs


# ---------------------------------------------------------------------------------------------------- metrics
def approx_tokens(text):
    """Token estimate used everywhere in keepsake (mstate.approx_tokens): characters / 4, rounded up."""
    return (len(text or "") + 3) // 4


def _share(num, den):
    return num / den if den else None


def wilson(k, n, z=1.96):
    """95% Wilson score interval (lo, hi) for k successes in n trials; None when n is 0."""
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def summarize(rows):
    """Aggregate per-prompt rows {kind, gold, injected, tokens, stale_ok}: rates, plus "counts" {rate: (k, n)}."""
    with_gold = [r for r in rows if r["kind"] in ("answerable", "stale")]
    injected = sum(len(r["injected"]) for r in rows)
    # wrong = neither gold nor an also_ok note (reviewed as also correct); non-gold = strict, anything not gold
    wrong = [sum(1 for x in r["injected"] if x not in r["gold"] and x not in r.get("also_ok", ())) for r in rows]
    non_gold = [sum(1 for x in r["injected"] if x not in r["gold"]) for r in rows]
    stale = [r for r in rows if r["kind"] == "stale"]
    kind = lambda k: [r for r in rows if r["kind"] == k]
    counts = {"hit_rate": (sum(1 for r in with_gold if set(r["injected"]) & set(r["gold"])), len(with_gold)),
              "wrong_note_share": (sum(wrong), injected),
              "prompts_with_wrong": (sum(1 for w in wrong if w), len(rows)),
              "non_gold_share": (sum(non_gold), injected),
              "prompts_with_non_gold": (sum(1 for w in non_gold if w), len(rows)),
              "abstain_none": (sum(1 for r in kind("none") if not r["injected"]), len(kind("none"))),
              "abstain_off_domain": (sum(1 for r in kind("off_domain") if not r["injected"]), len(kind("off_domain"))),
              "stale_correct": (sum(1 for r in stale if r["stale_ok"]), len(stale))}
    out = {"n": len(rows), **{k: _share(*v) for k, v in counts.items()},
           "notes_per_prompt": _share(injected, len(rows)),
           "tokens_mean": _share(sum(r["tokens"] for r in rows), len(rows)), "counts": counts}
    return out


def stale_ok(line, current, old):
    """The injected line shows the current claim, and the old value appears only after "was:" (never as current)."""
    if not line:
        return False
    head = line.split("; was:")[0]
    return current in head and old not in head


def _line_for(block, path):
    return next((l for l in (block or "").splitlines() if f"({path})" in l), None)


PROMPTS_PER_SESSION = 10  # assumed for the amortised whole-memory baseline (1 is reported too)


def whole_memory_rows(notes, questions, memory_md, prompts_per_session=1, with_global=True):
    """MEMORY.md baselines, no recall at all. with_global=False is what Claude Code's auto memory loads natively: the
    MEMORY.md of the cwd's project folder only (outside every project, the home folder's, which is the global one
    here). with_global=True adds the global MEMORY.md to every project session: generous, since native loads one.
    Either way the index is used as written, once per session. Its notes count as
    injected (hit when the gold note is listed there; a gold note in another project's folder is missed); tokens are
    the MEMORY.md bytes / 4, divided by `prompts_per_session` (the cost per prompt when one load serves that many);
    tokens_session is the undivided load. Stale: the listed line is the description as written (the old claim)."""
    by_folder = {}
    for n in notes:
        by_folder.setdefault(n["folder"], []).append(n["id"])
    rows = []
    for q in questions:
        folders = ([GLOBAL] if with_global or not q.get("project") else []) + ([q["project"]] if q.get("project") else [])
        text = "\n".join(memory_md.get(f, "") for f in folders)
        ids = [i for f in folders for i in by_folder.get(f, [])]
        ok = None
        if q["kind"] == "stale":
            g = q["gold"][0]
            ok = stale_ok(next((l for l in text.splitlines() if f"[{g}](" in l), None), q["current"], q["old"])
        tok = approx_tokens(text)
        rows.append({"id": q["id"], "kind": q["kind"], "split": q.get("split"), "gold": q["gold"],
                     "also_ok": q.get("also_ok", []), "injected": ids, "tokens": tok / prompts_per_session,
                     "tokens_session": tok, "stale_ok": ok})
    return rows


def no_memory_rows(questions):
    return [{"id": q["id"], "kind": q["kind"], "split": q.get("split"), "gold": q["gold"], "injected": [], "tokens": 0,
             "stale_ok": False if q["kind"] == "stale" else None} for q in questions]


def ndcg_at_k(ranked, relevant, k):
    dcg = sum(1 / math.log2(i + 2) for i, x in enumerate(ranked[:k]) if x in relevant)
    idcg = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), k)))
    return dcg / idcg if idcg else 0.0


def recall_any_at_k(ranked, relevant, k):
    return 1.0 if set(ranked[:k]) & set(relevant) else 0.0


def recall_all_at_k(ranked, relevant, k):
    return 1.0 if relevant and set(relevant) <= set(ranked[:k]) else 0.0


def pr(found, gold):
    """(precision, recall) of a set of found items against gold; precision None when nothing was found."""
    hit = len(set(found) & set(gold))
    return _share(hit, len(found)), (_share(hit, len(gold)) or 0.0)


def percentile(vals, p):
    """Linear-interpolated percentile (p in 0..1); None for no values."""
    v = sorted(vals)
    if not v:
        return None
    x = p * (len(v) - 1)
    lo, hi = math.floor(x), math.ceil(x)
    return v[lo] + (v[hi] - v[lo]) * (x - lo)


# ---------------------------------------------------------------------------------------------------- temp install
@contextlib.contextmanager
def temp_env(values):
    """Set HOME and USERPROFILE (what Path.home() reads on POSIX and on Windows), MIND_DATA_DIR and MIND_STATE_DIR
    (MIND_CONFIG removed) for the block, then restore them exactly."""
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    try:
        os.environ.pop("MIND_CONFIG", None)
        for k in ("HOME", "USERPROFILE", "MIND_DATA_DIR", "MIND_STATE_DIR"):
            os.environ[k] = values[k]
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def refuse_outside(cfg, root):
    """Raise unless the resolved memory root, data dir and home all lie inside the temp install `root` (both runners
    call it after switching the environment, before touching any file)."""
    for p in (cfg.projects, cfg.data_dir, Path.home()):
        if p is None or not Path(p).resolve().is_relative_to(root):
            raise RuntimeError(f"bench: {p} is outside the temp install")


def approve_all(layout, notes):
    """Mark every corpus note as approved by the user. Today a no-op: keepsake injects every note in the memory dirs.
    When the approval ledger (milestone B6c) holds notes written outside keepsake, record each of `notes` (their
    materialized paths in layout) as approved here, so the bench keeps measuring recall on the whole corpus.
    B6c (built on another branch) writes state/approved.json through the `mind migrate` baseline, and with no ledger
    file every note counts as approved: the temp install has none, so this no-op stays correct until that changes."""
    return None


def materialize(corpus_dir, root):
    """Copy the corpus into a keepsake layout under `root`: HOME=root/home, project roots root/home/work, memory in
    ~/.claude/projects/<slug>/memory, data dir root/data with a config naming only these temp paths."""
    home, data = root / "h", root / "data"  # short names: see short_tmp()
    work, projects = home / "w", home / ".claude" / "projects"
    layout = {"root": root, "home": home, "data": data, "state": data / "state", "work": work, "dirs": {}}
    for folder in sorted(p for p in Path(corpus_dir).iterdir() if p.is_dir()):
        if folder.name == GLOBAL:
            dest = projects / mconfig.slug(home) / "memory"
        else:
            dest = projects / f"{mconfig.slug(work)}-{folder.name}" / "memory"
            (work / folder.name).mkdir(parents=True, exist_ok=True)
        dest.mkdir(parents=True, exist_ok=True)
        for f in folder.glob("*.md"):
            shutil.copyfile(f, dest / f.name)
        layout["dirs"][folder.name] = dest
    layout["state"].mkdir(parents=True)
    (data / "config.json").write_bytes(json.dumps({"user_name": "Bench User", "memory_root": str(projects),
                                                  "project_roots": [str(work)], "vault": None, "journal": None,
                                                  "backup": None}).encode())
    layout["env"] = {"root": str(root), "HOME": str(home), "USERPROFILE": str(home), "MIND_DATA_DIR": str(data), "MIND_STATE_DIR": str(layout["state"])}
    return layout


def short_tmp(prefix):
    """A fresh temp dir with a short path. The hook's pointer line is capped at 258 characters INCLUDING the note's
    path, so a long temp path (macOS /private/var/folders/..., repeated in the project folder's slug) would cut the
    description and skew tokens and stale checks; under /tmp the paths are about as long as a real install's
    (~/.claude/projects/-Users-me-code-app/memory/note.md). KEEPSAKE_BENCH_TMP overrides the base."""
    base = os.environ.get("KEEPSAKE_BENCH_TMP") or ("/tmp" if os.path.isdir("/tmp") else None)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base)).resolve()


HOOK_EMBED_TIMEOUT = 2  # seconds: what mindex.embedder_from_config gives the UserPromptSubmit hook


def hook_embedder(embedder):
    """The embedder as the hook would have it: an Ollama with the hook's short timeout (indexing and calibration keep
    their long one), so a slow embedding degrades a prompt to keyword-only here exactly as it would live."""
    if isinstance(embedder, mindex.Ollama):
        return mindex.Ollama(embedder.name, timeout=HOOK_EMBED_TIMEOUT)
    return embedder


def degraded_counts(rows):
    out = {}
    for r in rows:
        if r.get("degraded"):
            out[r["degraded"]] = out.get(r["degraded"], 0) + 1
    return out


def ollama_ready(model, timeout=5):
    """True when Ollama answers an embedding request for `model` (hybrid mode); False otherwise."""
    try:
        return bool(mindex.Ollama(model, timeout=timeout).embed(["probe"], "query"))
    except Exception:
        return False


def _tiktoken():
    try:
        import tiktoken  # optional; not a dependency
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def run(corpus_dir, questions, calibration, mode="keyword", embedder=None, settings=None):
    """Run every question through mindex.recall_hook on a temp install of the corpus. Returns rows, summaries per
    split, both baselines, conflicts precision/recall and hook latency. The temp tree is deleted afterwards."""
    if mode == "hybrid" and embedder is None:
        raise ValueError("hybrid mode needs an embedder")
    root = short_tmp("kb-")
    enc = _tiktoken()
    try:
        layout = materialize(corpus_dir, root)
        with temp_env(layout["env"]):
            cfg = mind.load_config()
            refuse_outside(cfg, root)
            corpus = load_corpus(corpus_dir)
            notes = []
            for n in corpus:
                path = layout["dirs"][n["folder"]] / n["file"].name
                notes.append(dict(n, path=str(path), shown=mind.shown_description(n["description"], n["text"])))
            approve_all(layout, notes)
            db = mindex.connect(layout["data"] / "index.db")
            emb = embedder if mode == "hybrid" else None
            hook_emb = hook_embedder(emb)
            mindex.update(cfg, db, emb)
            prompts = [(c["prompt"], c["project"]) for c in calibration]
            calibrated = {"bm25_rows": mindex.calibrate_bm25(cfg, db, prompts, settings)}
            if emb is not None:
                calibrated["vector_prompts"] = mindex.calibrate(cfg, db, emb, prompts)
            by_id = {n["id"]: n for n in notes}
            memory_md = {f.name: (f / "MEMORY.md").read_text(encoding="utf-8")
                         for f in Path(corpus_dir).iterdir() if (f / "MEMORY.md").is_file()}
            rows, times = [], []
            for q in questions:
                cwd = layout["work"] / q["project"] if q["project"] else layout["home"]
                info = {}
                t0 = time.perf_counter()
                block = mindex.recall_hook(cfg, {"prompt": q["prompt"], "cwd": str(cwd)}, db=db, embedder=hook_emb,
                                           state_dir=str(layout["state"]), settings=settings, info=info)
                times.append((time.perf_counter() - t0) * 1000)
                injected = [Path(p).stem for p in info.get("shown", [])] if block else []
                row = {"id": q["id"], "kind": q["kind"], "split": q.get("split"), "project": q["project"],
                       "gold": q["gold"], "also_ok": q.get("also_ok", []), "injected": injected,
                       "tokens": approx_tokens(block), "stale_ok": None,
                       "degraded": info.get("degraded")}
                if enc is not None:
                    row["tokens_tiktoken"] = len(enc.encode(block)) if block else 0
                if q["kind"] == "stale":
                    row["stale_ok"] = stale_ok(_line_for(block, by_id[q["gold"][0]]["path"]), q["current"], q["old"])
                rows.append(row)
            db.close()
            cdata = json.loads((Path(corpus_dir) / "conflicts.json").read_text(encoding="utf-8")) if (Path(corpus_dir) / "conflicts.json").is_file() else {}
            found = {frozenset((p["a"]["stem"], p["b"]["stem"])) for p in mconflicts.find(cfg)}
            gold_c = {frozenset(p) for p in cdata.get("conflicts", [])}
            look = {frozenset(p) for p in cdata.get("lookalikes", [])}
            prec, rec = pr(found, gold_c)
            conflicts = {"found": len(found), "gold": len(gold_c), "precision": prec, "recall": rec,
                         "lookalikes_flagged": len(found & look), "lookalikes": len(look),
                         "false_pairs": sorted(sorted(p) for p in found - gold_c),
                         "missed_pairs": sorted(sorted(p) for p in gold_c - found)}
        splits = lambda rs: {"all": summarize(rs), "dev": summarize([r for r in rs if r.get("split") == "dev"]),
                             "test": summarize([r for r in rs if r.get("split") == "test"])}
        return {"mode": mode, "model": getattr(emb, "name", None), "notes": len(notes), "questions": len(questions),
                "calibration_prompts": len(prompts), "calibrated": calibrated, "rows": rows, "summary": splits(rows),
                "baselines": {"memory_md_1": splits(whole_memory_rows(notes, questions, memory_md, 1, False)),
                              "memory_md_amortised": splits(whole_memory_rows(notes, questions, memory_md, PROMPTS_PER_SESSION, False)),
                              "memory_md_global_1": splits(whole_memory_rows(notes, questions, memory_md, 1)),
                              "memory_md_global_amortised": splits(whole_memory_rows(notes, questions, memory_md, PROMPTS_PER_SESSION)),
                              "no_memory": splits(no_memory_rows(questions))},
                "prompts_per_session": PROMPTS_PER_SESSION, "conflicts": conflicts, "tiktoken": enc is not None,
                "degraded": degraded_counts(rows),
                "latency": {"n": len(times), "p50_ms": percentile(times, 0.5), "p95_ms": percentile(times, 0.95)},
                "env": dict(layout["env"])}
    finally:
        shutil.rmtree(root, ignore_errors=True)
