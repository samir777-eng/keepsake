"""B3 data versions: schema_version in index.db, inbox.json and state/; forward-only migrations with backups."""
import atexit, io, json, os, shutil, sqlite3, sys, tempfile, time, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parent))
os.environ["MIND_STATE_DIR"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["MIND_STATE_DIR"], True)  # never the real state
import mconfig, mind, mindex, mcapture, mstate, mversion
from test_mind import mem, SLUG

# the v0 index schema: what connect() created before vec.doc_mtime and bg.proj existed (no meta row)
V0_SCHEMA = """
CREATE TABLE docs(path TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER,
    stem TEXT, name TEXT, description TEXT, type TEXT, source TEXT, project TEXT);
CREATE VIRTUAL TABLE fts USING fts5(path UNINDEXED, title, description, body,
    tokenize='porter unicode61 remove_diacritics 2');
CREATE TABLE vec(path TEXT PRIMARY KEY, model TEXT, dim INTEGER, v BLOB);
CREATE TABLE bg(model TEXT, i INTEGER, v BLOB, PRIMARY KEY(model, i));
CREATE TABLE gate(path TEXT, model TEXT, thr REAL, PRIMARY KEY(path, model));
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
INSERT INTO meta VALUES ('calibrated:fake', '1');
INSERT INTO docs VALUES ('/x/a.md', 1, 2, 'a', 'a', 'alpha note', 'project', 'user', 'p');
INSERT INTO fts VALUES ('/x/a.md', 'a', 'alpha note', 'alpha body text');
"""


def cols(path, table):
    db = sqlite3.connect(str(path))
    try:
        return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
    finally:
        db.close()


def meta_version(path):
    db = sqlite3.connect(str(path))
    try:
        r = db.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
        return r and r[0]
    finally:
        db.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = self.tmp / "state"
        self.env = mock.patch.dict(os.environ, {"MIND_STATE_DIR": str(self.state), "MIND_DATA_DIR": str(self.tmp / "data"),
                                                "MIND_CONFIG": str(self.tmp / "missing.json")})
        self.env.start()
        self.cfg = mind.Config(vault=None, projects=self.tmp / "projects", repos=self.tmp / "repos", remember=None,
                               home_slug=SLUG, backup=None, index=self.tmp / "data/index.db",
                               inbox=self.tmp / "data/inbox.json", data_dir=self.tmp / "data")
        self.g = self.cfg.projects / SLUG / "memory"
        mem(self.g / "alpha.md", "alpha", "alpha note about the office network")
        (self.g / "MEMORY.md").write_bytes("# Memory\n".encode())
        (self.tmp / "data").mkdir(parents=True, exist_ok=True)
        self.idx = self.cfg.index
        self.inbox_path = self.cfg.inbox

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def backups(self, store=None):
        d = self.state / "backups"
        return sorted(p.name for p in d.iterdir() if not p.name.startswith(".") and (store is None or p.name.startswith(store + "-"))) \
            if d.is_dir() else []

    def v0_index(self):
        db = sqlite3.connect(str(self.idx)); db.executescript(V0_SCHEMA); db.commit(); db.close()

    def v0_inbox(self, items=None):
        items = items if items is not None else [{"id": "1", "status": "pending", "claim": "c", "op": "ADD", "type": "user",
                                                  "created": time.strftime("%Y-%m-%d %H:%M"), "order": time.time()}]
        self.inbox_path.write_bytes(json.dumps(items).encode())
        return items

    def by_store(self, results):
        return {r["store"]: r for r in results}


class TestFresh(Base):
    def test_fresh_index_is_stamped(self):
        db = mindex.connect(self.idx); db.close()
        self.assertEqual(str(meta_version(self.idx)), str(mversion.CURRENT["index"]))

    def test_fresh_inbox_written_in_v1_format(self):
        mcapture.Inbox(self.inbox_path).add({"claim": "x", "op": "ADD", "type": "user"})
        data = json.loads(self.inbox_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], mversion.CURRENT["inbox"])
        self.assertEqual([i["claim"] for i in data["items"]], ["x"])
        self.assertEqual(self.backups(), [])  # nothing to back up on a fresh inbox

    def test_fresh_state_marker_and_status(self):
        res = self.by_store(mversion.migrate(self.cfg))
        self.assertEqual(res["state"]["action"], "stamped")
        self.assertEqual(json.loads((self.state / "schema.json").read_text(encoding="utf-8"))["schema_version"], mversion.CURRENT["state"])
        self.assertEqual(res["index"]["action"], "missing")
        self.assertEqual(res["inbox"]["action"], "missing")
        self.assertEqual(self.backups(), [])
        st = self.by_store(mversion.status(self.cfg))
        self.assertEqual(st["state"]["state"], "current")


class TestIndexMigration(Base):
    def test_v0_migrates_with_backup_first(self):
        self.v0_index()
        self.assertEqual(self.by_store(mversion.status(self.cfg))["index"]["state"], "older")
        res = self.by_store(mversion.migrate(self.cfg))["index"]
        self.assertEqual((res["action"], res["from"], res["to"]), ("migrated", 0, 1))
        self.assertIn("doc_mtime", cols(self.idx, "vec"))
        self.assertIn("proj", cols(self.idx, "bg"))
        self.assertEqual(str(meta_version(self.idx)), "1")
        b = self.backups("index")
        self.assertEqual(len(b), 1)
        self.assertRegex(b[0], r"^index-v0-\d{8}-\d{6}Z\.db$")
        bp = self.state / "backups" / b[0]
        self.assertNotIn("doc_mtime", cols(bp, "vec"))  # the backup is the pre-change copy
        self.assertIsNone(meta_version(bp))
        db = sqlite3.connect(str(self.idx))  # old calibration is dropped with the old bg table (as connect() did)
        self.assertIsNone(db.execute("SELECT 1 FROM meta WHERE k LIKE 'calibrated:%'").fetchone()); db.close()

    def test_v0_with_columns_already_present_only_stamps(self):
        db = mindex.connect(self.idx); db.execute("DELETE FROM meta"); db.commit(); db.close()  # columns there, no row
        res = self.by_store(mversion.migrate(self.cfg))["index"]
        self.assertEqual(res["action"], "migrated")
        self.assertEqual(str(meta_version(self.idx)), "1")

    def test_connect_on_v0_does_not_alter(self):
        self.v0_index()
        db = mindex.connect(self.idx); db.close()
        self.assertNotIn("doc_mtime", cols(self.idx, "vec"))  # the ALTERs moved into the migration
        self.assertIsNone(meta_version(self.idx))

    def test_failure_rolls_back_and_keeps_backup(self):
        self.v0_index()
        def boom(db):
            db.execute("ALTER TABLE vec ADD COLUMN doc_mtime INTEGER DEFAULT 0")
            raise RuntimeError("disk on fire")
        with mock.patch.dict(mversion.STEPS["index"], {0: boom}):
            res = self.by_store(mversion.migrate(self.cfg))["index"]
        self.assertEqual(res["action"], "failed")
        self.assertIn("disk on fire", res["error"])
        self.assertNotIn("doc_mtime", cols(self.idx, "vec"))  # one transaction: nothing applied
        self.assertIsNone(meta_version(self.idx))
        self.assertEqual(len(self.backups("index")), 1)
        self.assertTrue(any("migrate index" in m for _, _, m in mstate.recent_events(1)))

    def test_idempotent(self):
        self.v0_index()
        mversion.migrate(self.cfg)
        res = self.by_store(mversion.migrate(self.cfg))
        self.assertEqual(res["index"]["action"], "current")
        self.assertEqual(len(self.backups("index")), 1)
        self.assertEqual(len(self.backups("state")), 0)

    def test_dry_run_changes_nothing(self):
        self.v0_index(); self.v0_inbox()
        (self.state).mkdir(parents=True, exist_ok=True); (self.state / "muted.json").write_bytes("[]".encode())
        before = (self.idx.read_bytes(), self.inbox_path.read_bytes())
        res = self.by_store(mversion.migrate(self.cfg, dry_run=True))
        self.assertEqual({k: r["action"] for k, r in res.items()}, {"index": "would", "inbox": "would", "state": "would", "approved": "would",
                                                                  "offload": "missing", "tools": "missing"})
        self.assertEqual((self.idx.read_bytes(), self.inbox_path.read_bytes()), before)
        self.assertFalse((self.state / "schema.json").exists())
        self.assertEqual(self.backups(), [])

    def test_newer_index_refuses_writes_reads_work(self):
        db = mindex.connect(self.idx)
        mindex.update(self.cfg, db)
        db.execute("UPDATE meta SET v='99' WHERE k='schema_version'"); db.commit(); db.close()
        before = self.idx.read_bytes()
        hits = mindex.recall(self.cfg, "alpha office network", db=mindex.connect(self.idx))
        self.assertTrue(hits)
        res = self.by_store(mversion.migrate(self.cfg))["index"]
        self.assertEqual(res["action"], "newer")
        out = io.StringIO()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), mock.patch.object(mindex, "embedder_from_config",
                                                                                                 return_value=None), \
                mock.patch.object(mindex, "update", side_effect=AssertionError("wrote")), redirect_stdout(out), \
                self.assertRaises(SystemExit) as cm:
            mind.main(["index"])
        self.assertEqual(cm.exception.code, 1)  # B20 (c): not refreshed -> exit 1
        self.assertIn("newer", out.getvalue())
        self.assertEqual(str(meta_version(self.idx)), "99")
        mem(self.g / "beta.md", "beta", "beta note about the office printer")
        st = mindex.recall_hook(self.cfg, {"prompt": "tell me about the office printer setup please", "session_id": "s1"},
                                embedder=None, state_dir=str(self.state))
        self.assertNotIn("beta", str(db_paths(self.idx)))  # the hook did not write the newer index
        self.assertIsInstance(st, str)

    def test_mind_index_migrates_first(self):
        self.v0_index()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), \
                mock.patch.object(mindex, "embedder_from_config", return_value=None), redirect_stdout(io.StringIO()):
            mind.main(["index"])
        self.assertEqual(str(meta_version(self.idx)), "1")
        self.assertIn("doc_mtime", cols(self.idx, "vec"))


def db_paths(path):
    db = sqlite3.connect(str(path))
    try:
        return [r[0] for r in db.execute("SELECT path FROM docs")]
    finally:
        db.close()


class TestInbox(Base):
    def test_v0_read_and_backed_up_before_first_write(self):
        items = self.v0_inbox()
        box = mcapture.Inbox(self.inbox_path)
        self.assertEqual([i["id"] for i in box.pending()], ["1"])
        box.add({"claim": "second", "op": "ADD", "type": "user"})
        data = json.loads(self.inbox_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual([i["id"] for i in data["items"]], ["1", "2"])
        b = self.backups("inbox")
        self.assertEqual(len(b), 1)
        self.assertRegex(b[0], r"^inbox-v0-\d{8}-\d{6}Z\.json$")
        self.assertEqual(json.loads((self.state / "backups" / b[0]).read_text(encoding="utf-8")), items)
        box.set_status("2", "rejected")
        self.assertEqual(len(self.backups("inbox")), 1)  # only the first write of a v0 file backs up

    def test_migrate_inbox(self):
        self.v0_inbox()
        res = self.by_store(mversion.migrate(self.cfg))["inbox"]
        self.assertEqual((res["action"], res["from"], res["to"]), ("migrated", 0, 1))
        self.assertEqual(json.loads(self.inbox_path.read_text(encoding="utf-8"))["schema_version"], 1)
        self.assertEqual(len(self.backups("inbox")), 1)
        self.assertEqual(self.by_store(mversion.migrate(self.cfg))["inbox"]["action"], "current")
        self.assertEqual(len(self.backups("inbox")), 1)

    def test_inbox_migration_failure_leaves_file(self):
        self.v0_inbox()
        before = self.inbox_path.read_bytes()
        with mock.patch.object(mcapture, "_atomic_json", side_effect=OSError("disk full")):
            res = self.by_store(mversion.migrate(self.cfg))["inbox"]
        self.assertEqual(res["action"], "failed")
        self.assertEqual(self.inbox_path.read_bytes(), before)
        self.assertEqual(len(self.backups("inbox")), 1)

    def newer(self):
        self.inbox_path.write_bytes(json.dumps({"schema_version": 7, "items": [
            {"id": "1", "status": "pending", "claim": "c", "op": "ADD", "type": "user", "scope": "global",
             "created": "2000-01-01 00:00", "order": 1}]}).encode())
        return mcapture.Inbox(self.inbox_path)

    def test_newer_reads_work_writes_refused(self):
        box = self.newer()
        before = self.inbox_path.read_bytes()
        self.assertEqual([i["id"] for i in box.pending()], ["1"])
        self.assertEqual(box.get("1")["claim"], "c")
        for fn in (lambda: box.add({"claim": "x", "op": "ADD", "type": "user"}), lambda: box.set_status("1", "rejected"),
                   lambda: box.expire()):
            with self.assertRaises(mversion.Refused) as cm:
                fn()
            self.assertIn("newer", str(cm.exception))
        self.assertEqual(self.inbox_path.read_bytes(), before)
        self.assertEqual(self.by_store(mversion.migrate(self.cfg))["inbox"]["action"], "newer")

    def test_newer_capture_skips_and_logs(self):
        self.newer()
        before = self.inbox_path.read_bytes()
        tp = self.tmp / "t.jsonl"; tp.write_bytes("".encode())
        llm = mock.Mock(side_effect=AssertionError("model called"))
        with mock.patch.object(mcapture, "_capture_dir", return_value=self.state / "capture"):
            n = mcapture.capture(self.cfg, tp, "sess-1", llm=llm, inbox=mcapture.Inbox(self.inbox_path))
        self.assertEqual(n, 0)
        llm.assert_not_called()
        self.assertEqual(self.inbox_path.read_bytes(), before)
        self.assertTrue(any("capture" in m for _, k, m in mstate.recent_events(1)))

    def test_newer_decisions_refuse_cleanly(self):
        box = self.newer()
        before = self.inbox_path.read_bytes()
        confirm = mock.Mock(side_effect=AssertionError("dialog shown"))
        out = mcapture.prompt_decision(self.cfg, box, "memory accept 1", confirm=confirm)
        self.assertIn("newer", out)
        out = mcapture.prompt_decision(self.cfg, box, "memory reject 1", confirm=confirm)
        self.assertIn("newer", out)
        out = mcapture.prompt_decision(self.cfg, box, "memory scope 1 global", confirm=confirm)
        self.assertIn("newer", out)
        for fn in (lambda: mcapture.accept(self.cfg, box, "1", confirm=confirm),
                   lambda: mcapture.reject_checked(self.cfg, box, "1"),
                   lambda: mcapture.accept_batch(self.cfg, box, ["1"], confirm=confirm, state_dir=str(self.state)),
                   lambda: mcapture.reject_batch(self.cfg, box, ["1"], confirm=confirm, state_dir=str(self.state))):
            with self.assertRaises(mversion.Refused):
                fn()
        confirm.assert_not_called()
        self.assertEqual(self.inbox_path.read_bytes(), before)
        self.assertFalse(any(self.g.glob("user_*.md")))  # no note written

    def test_newer_session_start_line_survives(self):
        self.newer()
        with mock.patch.object(mind, "doctor", return_value=[]):
            lines = mind.session_start_lines(self.cfg, {"cwd": str(self.tmp)})
        self.assertTrue(any("1 memory candidate" in l for l in lines))
        self.assertFalse(any("session-start line" in m for _, _, m in mstate.recent_events(1)))


class TestState(Base):
    def test_v0_state_backed_up_then_marked(self):
        self.state.mkdir(parents=True)
        (self.state / "muted.json").write_bytes('["/x"]'.encode())
        (self.state / "injections.jsonl").write_bytes('{"a": 1}\n'.encode())
        (self.state / "capture").mkdir(); (self.state / "capture/capture-state.json").write_bytes("{}".encode())
        res = self.by_store(mversion.migrate(self.cfg))["state"]
        self.assertEqual((res["action"], res["from"], res["to"]), ("migrated", 0, 1))
        b = self.backups("state")
        self.assertEqual(len(b), 1)
        self.assertRegex(b[0], r"^state-v0-\d{8}-\d{6}Z$")
        bd = self.state / "backups" / b[0]
        self.assertEqual((bd / "muted.json").read_text(encoding="utf-8"), '["/x"]')
        self.assertTrue((bd / "injections.jsonl").exists())
        self.assertTrue((bd / "capture/capture-state.json").exists())
        self.assertEqual(json.loads((self.state / "schema.json").read_text(encoding="utf-8"))["schema_version"], 1)  # (+ the approval baseline date, B6c)
        self.assertEqual(self.by_store(mversion.migrate(self.cfg))["state"]["action"], "current")
        self.assertEqual(len(self.backups("state")), 1)


class TestBackups(Base):
    def test_retention_three_newest_per_store(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        for ts in ("20260101-000000", "20260102-000000", "20260103-000000", "20260104-000000"):
            (d / f"index-v0-{ts}.db").write_bytes("x".encode())
        (d / "inbox-v0-20250101-000000.json").write_bytes("[]".encode())
        (d / "state-v0-20250101-000000").mkdir()
        mversion.prune_backups("index", self.state)
        self.assertEqual(self.backups("index"), ["index-v0-20260102-000000.db", "index-v0-20260103-000000.db",
                                                 "index-v0-20260104-000000.db"])
        self.assertEqual(len(self.backups("inbox")), 1)
        self.assertEqual(len(self.backups("state")), 1)
        for i in range(4):
            (d / f"state-v0-2026010{i + 1}-000000").mkdir()
        mversion.prune_backups("state", self.state)
        self.assertEqual(self.backups("state"), [f"state-v0-2026010{i}-000000" for i in (2, 3, 4)])

    def test_names_are_windows_safe_and_unique(self):
        src = self.tmp / "f.json"; src.write_bytes("[]".encode())
        with mock.patch.object(time, "strftime", return_value="20260101-000000"):
            a = mversion.backup_file("inbox", src, 0, self.state)
            b = mversion.backup_file("inbox", src, 0, self.state)
        self.assertNotEqual(a, b)
        for p in (a, b):
            self.assertFalse(set(p.name) & set(':<>"|?*\\'), p.name)


class TestDoctor(Base):
    def test_levels(self):
        self.v0_index()
        self.inbox_path.write_bytes(json.dumps({"schema_version": 9, "items": []}).encode())
        self.state.mkdir(parents=True); (self.state / "schema.json").write_bytes('{"schema_version": "x"}'.encode())
        issues = mversion.doctor_issues(self.cfg)
        by = {}
        for level, msg in issues:
            for s in ("index", "inbox", "state"):
                if msg.startswith(s):
                    by[s] = (level, msg)
        self.assertEqual(by["index"][0], "warn"); self.assertIn("mind migrate", by["index"][1])
        self.assertEqual(by["inbox"][0], "error"); self.assertIn("newer", by["inbox"][1])
        self.assertEqual(by["state"][0], "error"); self.assertIn("unreadable", by["state"][1])
        with mock.patch.object(mstate, "doctor_issues", return_value=[]):
            self.assertTrue(any(m.startswith("inbox") for _, m in mind.doctor(self.cfg)))

    def test_newer_names_backup(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "inbox-v0-20260101-000000.json").write_bytes("[]".encode())
        self.inbox_path.write_bytes(json.dumps({"schema_version": 9, "items": []}).encode())
        msg = [m for _, m in mversion.doctor_issues(self.cfg) if m.startswith("inbox")][0]
        self.assertIn("inbox-v0-20260101-000000.json", msg)

    def test_unreadable_index(self):
        db = mindex.connect(self.idx); db.execute("UPDATE meta SET v='abc' WHERE k='schema_version'"); db.commit(); db.close()
        lv = [l for l, m in mversion.doctor_issues(self.cfg) if m.startswith("index")]
        self.assertEqual(lv, ["error"])
        self.assertEqual(self.by_store(mversion.migrate(self.cfg))["index"]["action"], "unreadable")

    def test_current_is_quiet(self):
        mversion.migrate(self.cfg)
        db = mindex.connect(self.idx); db.close()
        mcapture.Inbox(self.inbox_path).add({"claim": "x", "op": "ADD", "type": "user"})
        self.assertEqual(mversion.doctor_issues(self.cfg), [])


class TestCli(Base):
    def run_hook(self, **patches):
        out = io.StringIO()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), mock.patch.object(mind, "sync", return_value=[]), \
                mock.patch.object(mind, "session_start_lines", return_value=[]), mock.patch.object(mind, "_spawn_index"), \
                mock.patch.object(mind, "_stdin_json", return_value={}), redirect_stdout(out):
            mind.main(["sync", "--hook"])
        return out.getvalue()

    def test_sync_hook_migrates_silently(self):
        self.v0_index(); self.v0_inbox()
        self.assertEqual(self.run_hook(), "")
        self.assertEqual(str(meta_version(self.idx)), "1")
        self.assertEqual(json.loads(self.inbox_path.read_text(encoding="utf-8"))["schema_version"], 1)
        self.assertTrue((self.state / "schema.json").exists())

    def test_sync_hook_prints_on_failure(self):
        self.v0_index()
        with mock.patch.dict(mversion.STEPS["index"], {0: mock.Mock(side_effect=RuntimeError("bad"))}):
            out = self.run_hook()
        self.assertIn("migrat", out)
        self.assertIn("mind doctor", out)
        self.assertEqual(out.count("\n"), 1)

    def test_migrate_command(self):
        self.v0_index()
        out = io.StringIO()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), redirect_stdout(out):
            mind.main(["migrate", "--dry-run"])
        self.assertIn("index", out.getvalue()); self.assertIn("v0", out.getvalue())
        self.assertIsNone(meta_version(self.idx))
        out = io.StringIO()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), redirect_stdout(out):
            mind.main(["migrate"])
        self.assertEqual(str(meta_version(self.idx)), "1")
        self.assertIn("backup", out.getvalue())


class TestPruneState(Base):
    """I1: mindex.prune_state (30-day cleanup of state/*.json) must never drop the version marker or touch backups/."""
    def age(self, p, days=31):
        old = time.time() - days * 86400
        os.utime(p, (old, old))

    def test_aged_marker_survives_prune(self):
        self.state.mkdir(parents=True); (self.state / "x.json").write_bytes("{}".encode())
        mversion.migrate(self.cfg)
        m = self.state / mversion.MARKER
        self.age(m)
        mindex.prune_state(mstate.root())
        self.assertTrue(m.exists())
        self.assertEqual(mversion.state_version(), 1)
        self.assertEqual(mversion.doctor_issues(self.cfg), [])

    def test_aged_newer_marker_stays_newer(self):
        self.state.mkdir(parents=True)
        m = self.state / mversion.MARKER
        m.write_bytes(json.dumps({"schema_version": 9}).encode())
        self.age(m)
        mindex.prune_state(mstate.root())
        self.assertEqual(mversion.state_version(), 9)
        self.assertEqual(self.by_store(mversion.migrate(self.cfg))["state"]["action"], "newer")
        self.assertEqual(json.loads(m.read_text(encoding="utf-8"))["schema_version"], 9)

    def test_backups_untouched(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        b = d / "inbox-v0-20250101-000000.json"; b.write_bytes("[]".encode()); self.age(b, 400)
        s = d / "state-v0-20250101-000000"; s.mkdir(); (s / "a.json").write_bytes("{}".encode()); self.age(s / "a.json", 400)
        self.age(s, 400); self.age(d, 400)
        mindex.prune_state(mstate.root())
        self.assertTrue(b.exists()); self.assertTrue((s / "a.json").exists())


class TestUnmigratedIndex(Base):
    """I2: a v0 index that missed its migration (lock busy, backups unwritable, disk full) must not crash `mind index`
    nor be written by the recall hook (update() needs v1 columns)."""
    def run_index(self, **patches):
        out = io.StringIO()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), \
                mock.patch.object(mindex, "embedder_from_config", return_value=None), redirect_stdout(out), \
                self.assertRaises(SystemExit) as cm:
            mind.main(["index"])
        self.assertEqual(cm.exception.code, 1)  # B20 (c): not refreshed -> exit 1
        return out.getvalue()

    def test_mind_index_after_failed_migration(self):
        self.v0_index()
        with mock.patch.dict(mversion.STEPS["index"], {0: mock.Mock(side_effect=RuntimeError("disk full"))}):
            out = self.run_index()
        self.assertIn("not migrated", out)
        self.assertIn("mind doctor", out)
        self.assertEqual(out.count("\n"), 1)
        self.assertIsNone(meta_version(self.idx))
        self.assertNotIn("doc_mtime", cols(self.idx, "vec"))

    def test_mind_index_when_migration_busy(self):
        self.v0_index()
        with mock.patch.object(mversion, "migrate", return_value=[{"store": s, "action": "busy"} for s in mversion.STORES]):
            out = self.run_index()
        self.assertIn("not migrated", out)
        self.assertIsNone(meta_version(self.idx))

    def test_recall_hook_does_not_update_unmigrated_index(self):
        self.v0_index()
        changed = mock.Mock()
        with mock.patch.object(mindex, "update", wraps=mindex.update) as up:
            out = mindex.recall_hook(self.cfg, {"prompt": "tell me about the office network setup please", "session_id": "s1"},
                                     embedder=None, state_dir=str(self.state), on_change=changed)
        up.assert_not_called()
        changed.assert_not_called()
        self.assertIsInstance(out, str)
        self.assertIsNone(meta_version(self.idx))


class TestReReview(Base):
    """B3 re-review: durable state survives the 30-day prune; backup order across name formats; advice; v0 dict inbox."""
    def age(self, p, days=31):
        old = time.time() - days * 86400
        os.utime(p, (old, old))

    def test_mutes_and_pauses_survive_prune(self):
        self.state.mkdir(parents=True)
        mu, pa, sess = self.state / "muted.json", self.state / "pause.json", self.state / "0b1c-session.json"
        mu.write_bytes(json.dumps(["/x/note.md"]).encode()); pa.write_bytes(json.dumps([{"scope": "all"}]).encode()); sess.write_bytes("{}".encode())
        for f in (mu, pa, sess):
            self.age(f)
        mindex.prune_state(mstate.root())
        self.assertEqual(mstate.muted(), {"/x/note.md"})
        self.assertTrue(pa.exists())
        self.assertFalse(sess.exists())  # per-session files are still pruned

    def test_old_local_names_sort_before_utc_names(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        names = ["index-v0-20261124-193011.db", "index-v1-20261124-180000Z.db", "index-v1-20261124-183000Z.db",
                 "index-v1-20261124-190000Z.db"]
        for n in names:
            (d / n).write_bytes("x".encode())
        self.assertEqual([p.name for p in mversion.backups("index")], names)
        mversion.prune_backups("index")
        self.assertEqual(sorted(p.name for p in d.iterdir()), sorted(names[1:]))

    def test_state_advice_says_delete_marker(self):
        self.state.mkdir(parents=True)
        (self.state / mversion.MARKER).write_bytes(json.dumps({"schema_version": 9}).encode())
        b = self.state / "backups" / "state-v0-20261124-180000Z"; b.mkdir(parents=True)
        msg = " ".join(m for _, m in mversion.doctor_issues(self.cfg))
        self.assertIn("schema.json", msg)

    def test_inbox_advice_skips_unreadable_copy(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "inbox-v0-20261124-180000Z.json").write_bytes("[]".encode())
        (d / "inbox-vx-20261124-190000Z.json").write_bytes("not json".encode())
        self.inbox_path.write_bytes(json.dumps({"schema_version": 9, "items": []}).encode())
        msg = " ".join(m for _, m in mversion.doctor_issues(self.cfg))
        self.assertIn("inbox-v0-20261124-180000Z", msg)
        self.assertNotIn("inbox-vx-", msg)

    def test_v0_dict_inbox_not_nested(self):
        items = [{"id": "1", "status": "pending", "claim": "c"}]
        for v in (0, "0"):
            self.inbox_path.write_bytes(json.dumps({"schema_version": v, "items": items}).encode())
            mversion.migrate(self.cfg)
            data = json.loads(self.inbox_path.read_text(encoding="utf-8"))
            self.assertEqual(data, {"schema_version": 1, "items": items})


class TestFinalMinors(Base):
    def test_unreadable_copies_do_not_push_out_real_backups(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "inbox-v0-20261124-170000Z.json").write_bytes("[]".encode())
        for h in ("18", "19", "20", "21"):
            (d / f"inbox-vx-20261124-{h}0000Z.json").write_bytes("bad".encode())
        mversion.prune_backups("inbox")
        names = sorted(p.name for p in d.iterdir())
        self.assertIn("inbox-v0-20261124-170000Z.json", names)
        self.assertEqual(len([n for n in names if "-vx-" in n]), 3)

    def test_state_advice_without_backup(self):
        self.state.mkdir(parents=True)
        (self.state / mversion.MARKER).write_bytes(json.dumps({"schema_version": 9}).encode())
        msg = " ".join(m for _, m in mversion.doctor_issues(self.cfg))
        self.assertIn("schema.json", msg)


class TestReviewMinors(Base):
    """M1-M7 from the B3 review."""
    def age(self, p, secs):
        old = time.time() - secs
        os.utime(p, (old, old))

    # M1
    def test_index_version_reads_meta_even_without_docs(self):
        db = sqlite3.connect(str(self.idx))
        db.executescript("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT); INSERT INTO meta VALUES ('schema_version', '2');")
        db.commit()
        self.assertEqual(mversion.index_version(db), 2)
        self.assertFalse(mversion.index_writable(db))
        db.close()
        mindex.connect(self.idx).close()
        self.assertEqual(str(meta_version(self.idx)), "2")  # not re-stamped v1
        self.assertNotIn("docs", {r[0] for r in sqlite3.connect(str(self.idx)).execute("SELECT name FROM sqlite_master")})

    def test_index_version_none_only_when_empty(self):
        db = sqlite3.connect(":memory:")
        self.assertIsNone(mversion.index_version(db))
        db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
        self.assertEqual(mversion.index_version(db), 0)

    def test_meta_only_index_migrates(self):
        db = sqlite3.connect(str(self.idx)); db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)"); db.commit(); db.close()
        self.assertEqual(self.by_store(mversion.migrate(self.cfg))["index"]["action"], "migrated")
        db = mindex.connect(self.idx); mindex.update(self.cfg, db); db.close()
        self.assertEqual(str(meta_version(self.idx)), "1")

    # M2
    def test_forget_leaves_newer_index_rows(self):
        db = mindex.connect(self.idx); mindex.update(self.cfg, db)
        db.execute("UPDATE meta SET v='99' WHERE k='schema_version'"); db.commit()
        note = self.g / "alpha.md"
        t = mcapture.forget(self.cfg, note, confirm=lambda info: True, db=db, state_dir=self.state)
        self.assertFalse(note.exists())
        self.assertTrue(t)
        self.assertIn(str(note), db_paths(self.idx))  # the next `mind index` (after an upgrade) reconciles
        db.close()

    def test_forget_still_deletes_rows_of_current_index(self):
        db = mindex.connect(self.idx); mindex.update(self.cfg, db)
        note = self.g / "alpha.md"
        mcapture.forget(self.cfg, note, confirm=lambda info: True, db=db, state_dir=self.state)
        self.assertNotIn(str(note), db_paths(self.idx))
        db.close()

    # M3
    def test_doctor_newer_index_says_delete_and_rebuild(self):
        db = mindex.connect(self.idx); db.execute("UPDATE meta SET v='99' WHERE k='schema_version'"); db.commit(); db.close()
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "index-v0-20260101-000000Z.db").write_bytes("x".encode())
        msg = [m for _, m in mversion.doctor_issues(self.cfg) if m.startswith("index")][0]
        self.assertIn("delete", msg); self.assertIn("-wal", msg); self.assertIn("-shm", msg)
        self.assertIn("`mind index` rebuilds it", msg)

    def test_doctor_newer_inbox_warns_of_loss(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "inbox-v0-20260101-000000Z.json").write_bytes("[]".encode())
        self.inbox_path.write_bytes(json.dumps({"schema_version": 9, "items": []}).encode())
        msg = [m for _, m in mversion.doctor_issues(self.cfg) if m.startswith("inbox")][0]
        self.assertIn("inbox-v0-20260101-000000Z.json", msg)
        self.assertIn("since", msg); self.assertIn("lose", msg)

    def test_doctor_newer_state_names_folder(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "state-v0-20260101-000000Z").mkdir()
        (self.state / "schema.json").write_bytes('{"schema_version": 9}'.encode())
        msg = [m for _, m in mversion.doctor_issues(self.cfg) if m.startswith("state")][0]
        self.assertIn("state-v0-20260101-000000Z", msg); self.assertIn("folder", msg); self.assertIn("copy", msg)

    # M4
    def hook_out(self):
        out = io.StringIO()
        with mock.patch.object(mind, "default_config", return_value=self.cfg), mock.patch.object(mind, "sync", return_value=[]), \
                mock.patch.object(mind, "session_start_lines", return_value=[]), mock.patch.object(mind, "_spawn_index"), \
                mock.patch.object(mind, "_stdin_json", return_value={}), redirect_stdout(out):
            mind.main(["sync", "--hook"])
        return out.getvalue()

    def test_session_line_without_backup(self):
        self.v0_index()
        with mock.patch.object(mversion, "_backup_sqlite", side_effect=OSError("disk full")):
            out = self.hook_out()
        self.assertIn("index", out); self.assertNotIn("backup kept", out); self.assertIn("no backup", out)

    def test_session_line_with_backup(self):
        self.v0_index()
        with mock.patch.dict(mversion.STEPS["index"], {0: mock.Mock(side_effect=RuntimeError("bad"))}):
            out = self.hook_out()
        self.assertIn("backup kept", out)

    # M5
    def test_stale_tmp_entries_pruned(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        old_f = d / ".tmp-abc"; old_f.write_bytes("x".encode()); self.age(old_f, 7200)
        old_d = d / ".tmp-dir"; old_d.mkdir(); (old_d / "a.json").write_bytes("{}".encode()); self.age(old_d, 7200)
        new_f = d / ".tmp-new"; new_f.write_bytes("x".encode())
        mversion.prune_backups("index", self.state)
        self.assertFalse(old_f.exists()); self.assertFalse(old_d.exists()); self.assertTrue(new_f.exists())

    # M6
    def test_backup_names_use_utc(self):
        if not hasattr(time, "tzset"):
            self.skipTest("no tzset")
        old = os.environ.get("TZ")
        os.environ["TZ"] = "Pacific/Kiritimati"; time.tzset()  # UTC+14: local and UTC names differ
        try:
            src = self.tmp / "f.json"; src.write_bytes("[]".encode())
            p = mversion.backup_file("inbox", src, 0, self.state)
            utc = time.strftime("%Y%m%d-%H%M", time.gmtime())
        finally:
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()
        self.assertIn(utc, p.name)
        self.assertRegex(p.name, r"^inbox-v0-\d{8}-\d{6}Z\.json$")
        self.assertEqual(mversion.backups("inbox", self.state), [p])

    def test_mixed_old_and_utc_names_are_listed(self):
        d = self.state / "backups"; d.mkdir(parents=True)
        (d / "index-v0-20260101-000000.db").write_bytes("x".encode())
        (d / "index-v0-20260102-000000Z.db").write_bytes("x".encode())
        self.assertEqual([p.name for p in mversion.backups("index", self.state)],
                         ["index-v0-20260101-000000.db", "index-v0-20260102-000000Z.db"])

    # M7
    def test_non_json_inbox_backed_up_before_overwrite(self):
        self.inbox_path.write_bytes("not json {".encode())
        mcapture.Inbox(self.inbox_path).add({"claim": "x", "op": "ADD", "type": "user"})
        names = self.backups("inbox")
        self.assertEqual(len(names), 1)
        self.assertEqual((self.state / "backups" / names[0]).read_text(encoding="utf-8"), "not json {")
        self.assertEqual(json.loads(self.inbox_path.read_text(encoding="utf-8"))["schema_version"], 1)

    def test_missing_inbox_needs_no_backup(self):
        mcapture.Inbox(self.inbox_path).add({"claim": "x", "op": "ADD", "type": "user"})
        self.assertEqual(self.backups("inbox"), [])


if __name__ == "__main__":
    unittest.main()
