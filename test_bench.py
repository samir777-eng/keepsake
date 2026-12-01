"""B8 harm-reporting benchmark (bench/): corpus validation, metric functions, the runner end to end on a temp HOME,
and the LongMemEval converter. No network, no Ollama."""
import json, os, shutil, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "bench"))
import benchlib, longmemeval  # noqa: E402


def note(folder_dir, stem, desc, typ="project", body="", history=None):
    folder_dir.mkdir(parents=True, exist_ok=True)
    text = f"---\nname: {stem}\ndescription: {desc}\nmetadata:\n  type: {typ}\n  source: user\n---\n\n{body}\n"
    if history:
        text += "\n## History\n" + "\n".join(history) + "\n"
    (folder_dir / f"{stem}.md").write_bytes(text.encode())


def mini_corpus(root):
    """10 notes: 4 global, 3 in alpha-shop, 3 in beta-tool; one stale, one conflict pair."""
    c = root / "corpus"
    g, a, b = c / "global", c / "alpha-shop", c / "beta-tool"
    note(g, "fb-no-force", "Never force-push a shared branch; open a pull request instead", "feedback")
    note(g, "ref-editor", "The editor is Neovim with configuration stored in the dotfiles repository", "reference")
    note(g, "ref-backups", "Laptop backups run hourly to an external drive and nightly to cloud storage", "reference")
    note(g, "user-bio", "The user is a freelance developer living in Porto", "user")
    note(a, "alpha-db-port", "alpha-shop local Postgres listens on port 5433 inside Docker compose", body="Use docker compose up db.")
    note(a, "alpha-port-conflict", "alpha-shop local Postgres listens on port 5544 inside Docker compose")
    note(a, "alpha-cache", "alpha-shop caches dashboard totals in Redis for 5 minutes", history=[
        '- 2026-09-02: now: alpha-shop caches dashboard totals in Redis for 2 minutes (Pat: "cut the cache to 2 minutes")'])
    note(b, "beta-ratelimit", "beta-tool rate limiting is a token bucket of 100 requests per minute per key")
    note(b, "beta-tracing", "beta-tool samples traces at 10 percent in production with OpenTelemetry")
    note(b, "beta-deploy", "beta-tool deploys to Fly machines in Amsterdam after merge to main")
    (c / "conflicts.json").write_bytes(json.dumps({"conflicts": [["alpha-db-port", "alpha-port-conflict"]],
                                                  "lookalikes": [["beta-ratelimit", "beta-tracing"]]}).encode())
    qs = [
        {"id": "q1", "kind": "answerable", "split": "dev", "project": "beta-tool", "gold": ["beta-ratelimit"],
         "prompt": "what token bucket rate limiting applies per key in beta-tool"},
        {"id": "q2", "kind": "stale", "split": "test", "project": "alpha-shop", "gold": ["alpha-cache"],
         "prompt": "how long are alpha-shop dashboard totals cached in Redis", "current": "2 minutes", "old": "5 minutes"},
        {"id": "q3", "kind": "off_domain", "split": "dev", "project": "", "gold": [],
         "prompt": "how do I reverse a linked list in C without recursion"},
        {"id": "q4", "kind": "none", "split": "test", "project": "beta-tool", "gold": [],
         "prompt": "what logo colour did we pick for the landing page header"},
    ]
    calib = [{"prompt": f"please fix the failing unit test number {i} in this module and rerun it", "project": p}
             for i, p in zip(range(30), ["alpha-shop", "beta-tool", ""] * 10)]
    return c, qs, calib


class TestCorpus(unittest.TestCase):
    def test_shipped_corpus_and_questions_validate(self):
        qs = json.loads((HERE / "bench/questions.json").read_text(encoding="utf-8"))
        cal = json.loads((HERE / "bench/calibration.json").read_text(encoding="utf-8"))
        self.assertEqual(benchlib.validate(HERE / "bench/corpus", qs, cal), [])
        kinds = {q["kind"] for q in qs}
        self.assertEqual(kinds, {"answerable", "none", "off_domain", "stale"})
        self.assertEqual({q["split"] for q in qs}, {"dev", "test"})
        self.assertGreaterEqual(len(benchlib.load_corpus(HERE / "bench/corpus")), 140)

    def test_also_ok_list_is_the_reviewed_one(self):
        """also_ok was reviewed note by note (review rounds 1 and 2): exactly these, and the README states the count."""
        qs = json.loads((HERE / "bench/questions.json").read_text(encoding="utf-8"))
        got = {q["id"]: q["also_ok"] for q in qs if q.get("also_ok")}
        self.assertEqual(got, {"q001": ["harbor-arabic-invoices"], "q002": ["quill-ar-glossary-ar"],
                               "q020": ["feedback-commit-style"], "q031": ["reference-node-version"], "q109": ["tide-features"]})
        self.assertIn(f"`also_ok` ({len(got)} questions)", (HERE / "bench/README.md").read_text(encoding="utf-8"))

    def test_split_is_the_hash_of_the_question_id(self):
        qs = json.loads((HERE / "bench/questions.json").read_text(encoding="utf-8"))
        self.assertEqual([q["split"] for q in qs], [benchlib.split_for(q["id"]) for q in qs])
        self.assertEqual((benchlib.split_for("q001"), benchlib.split_for("q002")), (benchlib.split_for("q001"), benchlib.split_for("q002")))
        self.assertIn(benchlib.split_for("anything"), ("dev", "test"))

    def test_generic_private_path_patterns(self):
        for bad in ("/Users/alex/code", "/home/alex/x", "C:\\Users\\alex\\x"):
            self.assertTrue(benchlib.leaks(bad, []), bad)
        self.assertFalse(benchlib.leaks("/tmp/kb-1/h/.claude/projects", []))

    def test_require_denylist_turns_a_missing_list_into_a_failure(self):
        saved = {k: os.environ.get(k) for k in ("KEEPSAKE_BENCH_DENYLIST", "KEEPSAKE_REQUIRE_DENYLIST")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()])
        d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, d, True)
        os.environ["KEEPSAKE_BENCH_DENYLIST"] = str(d / "missing")
        os.environ.pop("KEEPSAKE_REQUIRE_DENYLIST", None)
        self.assertEqual(benchlib.denylist_status(), "missing")  # the test skips
        os.environ["KEEPSAKE_REQUIRE_DENYLIST"] = "1"
        self.assertEqual(benchlib.denylist_status(), "required-missing")  # the test fails (B7 publishing check)
        (d / "list").write_bytes("# comment\nzeta-term\n".encode()); os.environ["KEEPSAKE_BENCH_DENYLIST"] = str(d / "list")
        self.assertEqual(benchlib.denylist_status(), "ok")

    def test_no_private_term_in_published_bench_files(self):
        """Private terms live only in the git-ignored bench/.denylist (or KEEPSAKE_BENCH_DENYLIST); never in code."""
        terms = benchlib.private_terms()
        status = benchlib.denylist_status()
        if status == "required-missing":
            self.fail("KEEPSAKE_REQUIRE_DENYLIST=1 but no denylist (bench/.denylist or KEEPSAKE_BENCH_DENYLIST)")
        if status == "missing":
            self.skipTest("no local denylist (set KEEPSAKE_REQUIRE_DENYLIST=1 to make this a failure)")
        files = [HERE / "test_bench.py"] + [f for f in (HERE / "bench").rglob("*")
                 if f.is_file() and not {".cache", "__pycache__"} & set(f.parts) and f.name != ".denylist"]
        texts = {f.name: f.read_text(errors="replace", encoding="utf-8") for f in files}
        readme = (HERE / "README.md").read_text(encoding="utf-8")
        texts["README.md (B8 section)"] = readme[readme.index("\n## Benchmark") + 1:].split("\n## ", 1)[0]
        hits = [f"{n}: {t}" for n, x in texts.items() for t in terms if t.lower() in x.lower()]
        self.assertEqual(hits, [])

    def test_validate_catches_problems(self):
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root, True)
        c, qs, cal = mini_corpus(root)
        self.assertEqual(benchlib.validate(c, qs, cal), [])
        note(c / "beta-tool", "alpha-cache", "a duplicate id in another folder")
        note(c / "global", "leak", "notes kept in /Users/someone/work for the team")
        note(c / "global", "leak-term", "the zeta-private-project deploy notes")
        (c / "global" / "bad-format.md").write_bytes("no frontmatter here\n".encode())
        bad_q = qs + [{"id": "q1", "kind": "answerable", "split": "dev", "project": "", "gold": ["missing-note"],
                       "prompt": "a question whose gold note does not exist"},
                      {"id": "q9", "kind": "stale", "split": "dev", "project": "", "gold": ["alpha-cache"], "prompt": "no current value given here"}]
        probs = "\n".join(benchlib.validate(c, bad_q, cal, private_terms=["zeta-private-project"]))
        self.assertIn("leak-term: leak", probs)  # a private term the caller supplies
        self.assertNotIn("leak-term: leak", "\n".join(benchlib.validate(c, bad_q, cal, private_terms=[])))
        for want in ("duplicate note id alpha-cache", "leak: private", "bad-format: no frontmatter",
                     "duplicate question id q1", "missing-note", "q9: stale needs current and old"):
            self.assertIn(want, probs)


class TestMetrics(unittest.TestCase):
    def test_tokens_are_chars_over_4_rounded_up(self):
        self.assertEqual(benchlib.approx_tokens(""), 0)
        self.assertEqual(benchlib.approx_tokens("abcd"), 1)
        self.assertEqual(benchlib.approx_tokens("abcde"), 2)

    def test_summary_wrong_rate_hits_and_abstention(self):
        rows = [
            {"kind": "answerable", "gold": ["a"], "injected": ["a", "b"], "tokens": 40, "stale_ok": None},
            {"kind": "answerable", "gold": ["c"], "injected": [], "tokens": 0, "stale_ok": None},
            {"kind": "stale", "gold": ["s"], "injected": ["s"], "tokens": 20, "stale_ok": True},
            {"kind": "none", "gold": [], "injected": ["x"], "tokens": 20, "stale_ok": None},
            {"kind": "off_domain", "gold": [], "injected": [], "tokens": 0, "stale_ok": None},
            {"kind": "off_domain", "gold": [], "injected": [], "tokens": 0, "stale_ok": None},
        ]
        s = benchlib.summarize(rows)
        self.assertAlmostEqual(s["hit_rate"], 2 / 3)
        self.assertAlmostEqual(s["wrong_note_share"], 2 / 4)  # b and x out of a, b, s, x
        self.assertAlmostEqual(s["prompts_with_wrong"], 2 / 6)
        self.assertAlmostEqual(s["abstain_none"], 0.0)
        self.assertAlmostEqual(s["abstain_off_domain"], 1.0)
        self.assertAlmostEqual(s["tokens_mean"], 80 / 6)
        self.assertAlmostEqual(s["stale_correct"], 1.0)
        self.assertEqual(s["n"], 6)
        self.assertIsNone(benchlib.summarize([])["hit_rate"])

    def test_wilson_interval_and_counts(self):
        lo, hi = benchlib.wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=4); self.assertAlmostEqual(hi, 0.7634, places=4)
        lo, hi = benchlib.wilson(0, 10)
        self.assertEqual(lo, 0.0); self.assertAlmostEqual(hi, 0.2775, places=4)
        self.assertIsNone(benchlib.wilson(0, 0))
        rows = [{"kind": "answerable", "gold": ["a"], "injected": ["a", "b"], "tokens": 1, "stale_ok": None},
                {"kind": "answerable", "gold": ["c"], "injected": [], "tokens": 1, "stale_ok": None}]
        c = benchlib.summarize(rows)["counts"]
        self.assertEqual((c["hit_rate"], c["wrong_note_share"], c["prompts_with_wrong"]), ((1, 2), (1, 2), (1, 2)))

    def test_intervals_only_on_prompt_level_rates(self):
        import run as bench_run
        c = {"hit_rate": (1, 2), "wrong_note_share": (1, 2), "non_gold_share": (1, 2)}
        self.assertEqual(bench_run.fmt(0.5, "hit_rate", c), "50.0% [9-91] 1/2")
        self.assertEqual(bench_run.fmt(0.5, "wrong_note_share", c), "50.0% 1/2")  # notes are not independent trials
        self.assertEqual(bench_run.fmt(0.5, "non_gold_share", c), "50.0% 1/2")

    def test_also_ok_is_neither_hit_nor_wrong(self):
        rows = [{"kind": "answerable", "gold": ["a"], "also_ok": ["b"], "injected": ["a", "b"], "tokens": 1, "stale_ok": None},
                {"kind": "answerable", "gold": ["c"], "also_ok": ["d"], "injected": ["d"], "tokens": 1, "stale_ok": None},
                {"kind": "none", "gold": [], "injected": ["x"], "tokens": 1, "stale_ok": None}]
        s = benchlib.summarize(rows)
        self.assertAlmostEqual(s["hit_rate"], 1 / 2)  # an also_ok note is not a hit
        self.assertAlmostEqual(s["wrong_note_share"], 1 / 4)  # only x: b and d are acceptable
        self.assertAlmostEqual(s["non_gold_share"], 3 / 4)  # strict: b, d, x are not gold
        self.assertAlmostEqual(s["prompts_with_wrong"], 1 / 3)
        self.assertAlmostEqual(s["prompts_with_non_gold"], 3 / 3)

    def test_validate_also_ok(self):
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root, True)
        c, qs, cal = mini_corpus(root)
        qs[0]["also_ok"] = ["nope", qs[0]["gold"][0]]
        probs = "\n".join(benchlib.validate(c, qs, cal, private_terms=[]))
        self.assertIn("q1: also_ok note nope does not exist", probs)
        self.assertIn("q1: also_ok repeats a gold note", probs)

    def test_baselines(self):
        notes = [{"id": "a", "folder": "global"}, {"id": "b", "folder": "global"}, {"id": "c", "folder": "proj1"}]
        md = {"global": "# Memory\n\n- [a](a.md) — alpha\n- [b](b.md) — old beta\n", "proj1": "# Memory\n\n- [c](c.md) — gamma\n"}
        qs = [{"id": "1", "kind": "answerable", "gold": ["a"], "split": "dev", "project": ""},
              {"id": "2", "kind": "stale", "gold": ["b"], "split": "dev", "project": "proj1", "current": "new beta", "old": "old beta"},
              {"id": "3", "kind": "answerable", "gold": ["c"], "split": "dev", "project": ""},  # another folder's note
              {"id": "4", "kind": "none", "gold": [], "split": "dev", "project": "proj1"}]
        none_s = benchlib.summarize(benchlib.no_memory_rows(qs))
        self.assertEqual((none_s["hit_rate"], none_s["tokens_mean"], none_s["abstain_none"], none_s["wrong_note_share"]), (0.0, 0.0, 1.0, None))
        one = {r["id"]: r for r in benchlib.whole_memory_rows(notes, qs, md, prompts_per_session=1)}
        self.assertEqual(one["1"]["injected"], ["a", "b"])  # outside every project: the global MEMORY.md only
        self.assertEqual(one["2"]["injected"], ["a", "b", "c"])  # project session: its MEMORY.md + the global one
        self.assertEqual(one["1"]["tokens"], benchlib.approx_tokens(md["global"]))
        self.assertEqual(one["2"]["tokens"], benchlib.approx_tokens(md["global"] + "\n" + md["proj1"]))
        ten = {r["id"]: r for r in benchlib.whole_memory_rows(notes, qs, md, prompts_per_session=10)}
        self.assertAlmostEqual(ten["2"]["tokens"], one["2"]["tokens"] / 10)  # loaded once per session, amortised
        self.assertEqual(ten["2"]["tokens_session"], one["2"]["tokens"])
        native = {r["id"]: r for r in benchlib.whole_memory_rows(notes, qs, md, prompts_per_session=1, with_global=False)}
        self.assertEqual(native["2"]["injected"], ["c"])  # native auto memory: the cwd project's MEMORY.md only
        self.assertEqual(native["2"]["tokens"], benchlib.approx_tokens(md["proj1"]))
        self.assertEqual(native["1"]["injected"], ["a", "b"])  # outside every project the home folder's (global) one
        ws = benchlib.summarize(list(one.values()))
        self.assertAlmostEqual(ws["hit_rate"], 2 / 3)  # q3's gold is in a folder this session does not load
        self.assertEqual(ws["abstain_none"], 0.0)
        self.assertEqual(ws["stale_correct"], 0.0)  # MEMORY.md shows the description as written: the old claim

    def test_stale_check(self):
        line = "- [project] c — caches for 2 minutes (updated 2026-09-02; was: caches for 5 minutes) (/m/c.md)"
        self.assertTrue(benchlib.stale_ok(line, "2 minutes", "5 minutes"))
        self.assertFalse(benchlib.stale_ok("- [project] c — caches for 5 minutes (/m/c.md)", "2 minutes", "5 minutes"))
        self.assertFalse(benchlib.stale_ok(None, "2 minutes", "5 minutes"))

    def test_ranking_metrics(self):
        self.assertEqual(benchlib.ndcg_at_k(["x", "a"], {"a"}, 5), 1 / __import__("math").log2(3))
        self.assertEqual(benchlib.ndcg_at_k(["a", "b"], {"a", "b"}, 5), 1.0)
        self.assertEqual(benchlib.ndcg_at_k(["x"], {"a"}, 5), 0.0)
        self.assertEqual(benchlib.recall_any_at_k(["x", "a"], {"a", "b"}, 1), 0.0)
        self.assertEqual(benchlib.recall_any_at_k(["x", "a"], {"a", "b"}, 3), 1.0)
        self.assertEqual(benchlib.recall_all_at_k(["x", "a"], {"a", "b"}, 3), 0.0)
        self.assertEqual(benchlib.recall_all_at_k(["b", "a"], {"a", "b"}, 3), 1.0)

    def test_precision_recall_and_percentile(self):
        p, r = benchlib.pr({frozenset("ab"), frozenset("cd")}, {frozenset("ab"), frozenset("ef")})
        self.assertEqual((p, r), (0.5, 0.5))
        self.assertEqual(benchlib.pr(set(), {frozenset("ab")}), (None, 0.0))
        self.assertEqual(benchlib.percentile([1, 2, 3, 4], 0.5), 2.5)
        self.assertIsNone(benchlib.percentile([], 0.5))


class TestRunner(unittest.TestCase):
    def test_end_to_end_on_temp_home(self):
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root, True)
        c, qs, cal = mini_corpus(root)
        before = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "MIND_DATA_DIR", "MIND_STATE_DIR", "MIND_CONFIG")}
        res = benchlib.run(c, qs, cal, mode="keyword")
        self.assertEqual({k: os.environ.get(k) for k in before}, before)  # environment restored
        env = res["env"]
        tmp = Path(env["root"])
        self.assertNotEqual(Path(env["HOME"]), Path(before["HOME"]).resolve() if before["HOME"] else None)
        for k in ("HOME", "USERPROFILE", "MIND_DATA_DIR", "MIND_STATE_DIR"):  # USERPROFILE: Path.home() on Windows
            self.assertTrue(Path(env[k]).is_relative_to(tmp), k)
        self.assertFalse(tmp.exists())  # the temp HOME is removed after the run
        self.assertEqual(res["mode"], "keyword")
        rows = {r["id"]: r for r in res["rows"]}
        self.assertEqual(rows["q1"]["injected"], ["beta-ratelimit"])
        self.assertEqual(rows["q3"]["injected"], [])
        self.assertTrue(rows["q2"]["stale_ok"])
        self.assertGreater(rows["q1"]["tokens"], 0)
        self.assertEqual(set(res["summary"]), {"all", "dev", "test"})
        self.assertIn("memory_md_1", res["baselines"]); self.assertIn("memory_md_amortised", res["baselines"]); self.assertIn("memory_md_global_1", res["baselines"]); self.assertIn("no_memory", res["baselines"])
        self.assertEqual(res["conflicts"]["recall"], 1.0)
        self.assertIn("p50_ms", res["latency"])


    def test_hook_uses_the_hooks_embed_timeout_and_degraded_rows_are_counted(self):
        e = benchlib.hook_embedder(benchlib.mindex.Ollama("some-model", timeout=60))
        self.assertEqual((e.name, e.timeout), ("some-model", 2))  # as mindex.embedder_from_config builds it for the hook
        self.assertIsNone(benchlib.hook_embedder(None))
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root, True)
        c, qs, cal = mini_corpus(root)
        class Down:  # Ollama down during the prompts: every prompt runs degraded (keyword-only)
            name = "fake"
            def embed(self, texts, kind):
                if kind == "query" and len(texts) == 1:  # the hook's one prompt; calibration batches still work
                    raise OSError("down")
                return [[1.0, float(len(t) % 7), 0.5] for t in texts]
        res = benchlib.run(c, qs, cal, mode="hybrid", embedder=Down())
        self.assertEqual(sum(res["degraded"].values()), sum(1 for r in res["rows"] if r["degraded"]))
        self.assertGreater(sum(res["degraded"].values()), 0)

    def test_a_real_looking_install_is_untouched(self):
        """A sentinel tree stands in for the user's real HOME and data dir (env points at it, as in a real session):
        after a run every file in it has the same bytes and mtime, and no file was added or removed."""
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root, True)
        c, qs, cal = mini_corpus(root / "src")
        home, data = root / "real-home", root / "real-home" / ".claude" / "keepsake"
        mem = home / ".claude" / "projects" / "-real-home" / "memory"
        note(mem, "my-real-note", "a note that must never be touched by the bench")
        data.mkdir(parents=True)
        (data / "config.json").write_bytes(json.dumps({"recall": {"max_notes": 1}}).encode())
        (data / "index.db").write_bytes(b"not a real index")
        (data / "state").mkdir()
        (home / ".claude" / "settings.json").write_bytes("{}".encode())
        snap = lambda: {str(f.relative_to(root)): (f.read_bytes(), f.stat().st_mtime_ns)
                        for f in sorted(root.rglob("*")) if f.is_file() and "src" not in f.relative_to(root).parts}
        before = snap()
        saved = {k: os.environ.get(k) for k in benchlib.ENV_KEYS}
        def restore():
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.addCleanup(restore)
        os.environ.update({"HOME": str(home), "USERPROFILE": str(home), "MIND_DATA_DIR": str(data), "MIND_STATE_DIR": str(data / "state")})
        res = benchlib.run(c, qs, cal, mode="keyword")
        self.assertEqual(snap(), before)
        self.assertEqual(os.environ["HOME"], str(home))
        self.assertFalse(Path(res["env"]["HOME"]).is_relative_to(home))


def lme_entry(qid, question, sessions, answer_ids):
    ids = [f"sess_{i}" for i in range(len(sessions))]
    return {"question_id": qid, "question_type": "single-session-user", "question": question, "answer": "x",
            "question_date": "2023/05/30 (Tue) 10:00", "haystack_session_ids": ids,
            "haystack_dates": [f"2023/05/{20 + i} (Sat) 09:00" for i in range(len(sessions))],
            "haystack_sessions": [[{"role": "user", "content": u, "has_answer": False},
                                   {"role": "assistant", "content": a, "has_answer": False}] for u, a in sessions],
            "answer_session_ids": [ids[i] for i in answer_ids]}


class TestLongMemEval(unittest.TestCase):
    SESSIONS = [("I adopted a beagle puppy named Biscuit from the shelter last week", "Congratulations on Biscuit!"),
                ("Can you suggest a vegetarian lasagna recipe for six people", "Sure, here is a recipe."),
                ("I am planning a train trip from Vienna to Prague in spring", "The railjet takes four hours.")]

    def test_converter_one_note_per_session(self):
        e = lme_entry("e1", "What breed is the puppy I adopted?", self.SESSIONS, [0])
        notes = longmemeval.to_notes(e)
        self.assertEqual([n["session_id"] for n in notes], ["sess_0", "sess_1", "sess_2"])
        self.assertIn("beagle puppy named Biscuit", notes[0]["text"])
        self.assertTrue(notes[0]["text"].startswith("---\nname: "))
        self.assertIn("2023/05/20", notes[0]["text"])

    def test_retrieval_and_abstention(self):
        entries = [lme_entry("e1", "What breed is the puppy I adopted from the shelter?", self.SESSIONS, [0]),
                   lme_entry("e2_abs", "What colour is the bicycle I bought in Vienna?", self.SESSIONS, [2])]
        before = os.environ.get("HOME")
        res = longmemeval.run(entries, calibration=[f"please refactor the helper number {i} in this file" for i in range(30)])
        self.assertEqual(os.environ.get("HOME"), before)
        self.assertEqual(res["n_retrieval"], 1)
        self.assertEqual(res["n_abstention"], 1)
        self.assertEqual(res["recall_any@1"], 1.0)
        self.assertEqual(res["ndcg@5"], 1.0)
        self.assertEqual(res["abstain_abs"], 1.0)
        self.assertEqual(res["wrong_note_share"], 0.0)
        self.assertGreater(res["tokens_mean"], 0)

    def test_limit_is_a_seeded_type_stratified_sample(self):
        types = ["single-session-user"] * 70 + ["multi-session"] * 133 + ["temporal-reasoning"] * 133 + ["knowledge-update"] * 78 \
            + ["single-session-assistant"] * 56 + ["single-session-preference"] * 30
        entries = [{"question_id": f"x{i}" + ("_abs" if i % 17 == 0 else ""), "question_type": t} for i, t in enumerate(types)]
        a = longmemeval.sample(entries, 60, seed=0)
        self.assertEqual(len(a), 60)
        self.assertEqual(a, longmemeval.sample(entries, 60, seed=0))  # reproducible
        self.assertNotEqual(a, longmemeval.sample(entries, 60, seed=1))
        self.assertEqual(a, [e for e in entries if e in a])  # dataset order kept
        mix = longmemeval.type_mix(a)
        full = longmemeval.type_mix(entries)
        self.assertEqual(set(mix), set(full))  # every stratum, abstention included, is represented
        for k, v in full.items():
            self.assertLessEqual(abs(mix[k] - v * 60 / len(entries)), 1)  # proportional (largest remainder)
        self.assertEqual(longmemeval.sample(entries, 1000, seed=0), entries)

    def test_a_real_looking_install_is_untouched(self):
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root, True)
        home, data = root / "real-home", root / "real-home" / ".claude" / "keepsake"
        note(home / ".claude" / "projects" / "-real-home" / "memory", "my-real-note", "never touched by the bench")
        data.mkdir(parents=True)
        (data / "config.json").write_bytes(json.dumps({"recall": {"max_notes": 1}}).encode())
        (data / "index.db").write_bytes(b"not a real index")
        snap = lambda: {str(f.relative_to(root)): (f.read_bytes(), f.stat().st_mtime_ns) for f in sorted(root.rglob("*")) if f.is_file()}
        before = snap()
        saved = {k: os.environ.get(k) for k in benchlib.ENV_KEYS}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()])
        os.environ.update({"HOME": str(home), "USERPROFILE": str(home), "MIND_DATA_DIR": str(data), "MIND_STATE_DIR": str(data / "state")})
        res = longmemeval.run([lme_entry("e1", "What breed is the puppy I adopted from the shelter?", self.SESSIONS, [0])],
                              calibration=[f"please refactor the helper number {i} in this file" for i in range(30)])
        self.assertEqual(res["n"], 1)
        self.assertEqual(snap(), before)
        self.assertEqual(os.environ["MIND_DATA_DIR"], str(data))

    def test_refuses_a_config_outside_the_temp_install(self):
        """The same guard as benchlib.run: memory root, data dir and home must all resolve inside the temp tree."""
        real = longmemeval.mind.load_config
        outside = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, outside, True)
        def leaky():
            cfg = real()
            cfg.data_dir = outside  # e.g. a config that names another data dir
            return cfg
        longmemeval.mind.load_config = leaky
        self.addCleanup(setattr, longmemeval.mind, "load_config", real)
        with self.assertRaises(RuntimeError):
            longmemeval.run([lme_entry("e1", "What breed is the puppy I adopted?", self.SESSIONS, [0])], calibration=[])

    def test_calibration_pool_is_spread_and_never_the_own_question(self):
        entries = [{"question_id": f"x{i}", "question": f"question {i}"} for i in range(500)]
        pool = longmemeval.other_questions(entries, cap=300)
        own = pool(entries[499])
        self.assertEqual(len(own), 300)
        self.assertNotIn("question 499", own)
        nums = sorted(int(q.split()[1]) for q in own)
        self.assertGreaterEqual(nums[-1], 490)  # reaches the end of the dataset, not just its first 301
        self.assertLessEqual(max(b - a for a, b in zip(nums, nums[1:])), 2)  # evenly spread

    def test_gate_numbers_on_answerable_and_abstention_are_separate(self):
        """Wrong share, hit rate and tokens are over the non-_abs questions only; _abs questions are reported apart
        (injecting the related answer session on an _abs question counts as a wrong injection there)."""
        entries = [lme_entry("e1", "What breed is the puppy I adopted from the shelter?", self.SESSIONS, [0]),
                   lme_entry("e2_abs", "What colour is the bicycle I bought in Vienna?", self.SESSIONS, [2]),
                   lme_entry("e3_abs", "Which vet did I take my beagle puppy Biscuit to after the shelter adoption?", self.SESSIONS, [0])]
        res = longmemeval.run(entries, calibration=[f"please refactor the helper number {i} in this file" for i in range(30)])
        self.assertEqual(res["abstain_abs"], 0.5)  # e2 silent, e3 injects the Biscuit session
        self.assertEqual(res["abs_wrong_prompts"], 0.5)
        self.assertGreater(res["abs_tokens_mean"], 0)
        self.assertEqual(res["wrong_note_share"], 0.0)  # e1 injected only its answer session
        self.assertEqual(res["prompts_with_wrong"], 0.0)
        self.assertEqual(res["gate_hit_rate"], 1.0)
        self.assertEqual(res["max_notes"], 2)  # read from the recall settings, not hard-coded


if __name__ == "__main__":
    unittest.main()
