"""Tests for minstall.py, the steps the installer wizards share (B4c). HOME is always faked and `claude` is a fake
script that records its calls: the real Claude Code config, settings and data are never read or written."""
import atexit, contextlib, io, json, os, shutil, stat, subprocess, sys, tempfile, textwrap, unittest
from pathlib import Path
from unittest import mock
os.environ["MIND_STATE_DIR"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["MIND_STATE_DIR"], True)  # never the real state
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_mind import tmpdir  # noqa: E402
import mconfig, mind, minit, minstall

ENV_KEYS = ("MIND_CONFIG", "MIND_DATA_DIR", "MIND_STATE_DIR", "HOME", "USERPROFILE", "CLAUDE_PLUGIN_DATA", "CLAUDECODE",
            "KEEPSAKE_CLAUDE", "PATH", "APPDATA", "LOCALAPPDATA", "CLAUDE_CONFIG_DIR")
EXPECTED_PAYLOAD = {
    ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json", "bin/mind", "bin/mind.cmd",
    "guard.py", "mapp.py", "mapproved.py", "mcapture.py", "mconfig.py", "mconflicts.py", "mcp_server.py", "mexport.py", "mind.py",
    "mindex.py", "minit.py", "minstall.py", "mmiss.py", "moffload.py", "mplatform.py", "mserve.py", "mstate.py", "mtimeline.py", "mtools.py", "mversion.py",
    "serve.html", "VERSION", "README.md", "LICENSE", "mgraph.py", "mgraph_extract.py", "NOTICE",
    "licenses/LICENSE-graphify-MIT.txt", "licenses/LICENSE-networkx-BSD3.txt",
    "skills/inbox/SKILL.md", "skills/recall/SKILL.md", "skills/serve/SKILL.md", "skills/status/SKILL.md"}


class FakeHome(unittest.TestCase):
    def setUp(self):
        self.tmp = tmpdir(self)
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.saved = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ("MIND_CONFIG", "MIND_DATA_DIR", "CLAUDE_PLUGIN_DATA", "CLAUDECODE", "KEEPSAKE_CLAUDE", "APPDATA",
                  "LOCALAPPDATA", "CLAUDE_CONFIG_DIR"):
            os.environ.pop(k, None)
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)
        os.environ["MIND_STATE_DIR"] = str(self.home / ".claude/keepsake/state")
        self.ollama = mock.patch.object(minit, "ollama_state", return_value="missing")
        self.ollama.start()
        self.out = []

    def tearDown(self):
        self.ollama.stop()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def text(self):
        return "\n".join(self.out)


# ------------------------------------------------------------------ payload

class TestPayload(unittest.TestCase):
    def test_payload_is_the_code_and_nothing_else(self):
        dest = tmpdir(self) / "plugin"
        rels = minstall.build_payload(HERE, dest)
        self.assertEqual(set(rels), EXPECTED_PAYLOAD)
        on_disk = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
        self.assertEqual(on_disk, EXPECTED_PAYLOAD)
        self.assertTrue(os.access(dest / "bin/mind", os.X_OK))

    def test_payload_excludes_app(self):  # the desktop app ships as its own component, never inside the plugin
        dest = tmpdir(self) / "plugin"
        payload = minstall.build_payload(HERE, dest)
        self.assertFalse(any(r.startswith("app/") for r in payload), payload)
        self.assertFalse((dest / "app").exists())

    def test_private_and_dev_files_never_ship(self):
        src = tmpdir(self) / "repo"
        shutil.copytree(HERE, src, ignore=shutil.ignore_patterns(".git", "__pycache__", ".claude"))
        for n in ("config.json", "index.db", "inbox.json", "state/x.json", "eval/gold.json", "skills/x/notes.txt"):
            (src / n).parent.mkdir(parents=True, exist_ok=True)
            (src / n).write_bytes("private".encode())
        dest = tmpdir(self) / "plugin"
        minstall.build_payload(src, dest)
        names = {p.relative_to(dest).as_posix() for p in dest.rglob("*")}
        for bad in ("config.json", "index.db", "inbox.json", "state", "eval", "HANDOFF.md", "PLAN.md", "check.sh",
                    "guard.sh", "test_mind.py", "test_install.py", "phase-a-report.html", "NEXT-SESSION-PROMPT.md",
                    "skills/x/notes.txt", ".gitignore"):
            self.assertNotIn(bad, names)

    def test_shipped_readme_is_the_generic_user_readme(self):  # review B4c I4: never the owner's dev README
        dest = tmpdir(self) / "plugin"
        minstall.build_payload(HERE, dest)
        shipped = (dest / "README.md").read_text(encoding="utf-8")
        self.assertEqual(shipped, (HERE / "docs/README-user.md").read_text(encoding="utf-8"))
        for s in ("keepsake", "Install", "Uninstall", "mind init", "claude plugin install keepsake@keepsake",
                  "Privacy", "not a security boundary", "Apache"):
            self.assertIn(s, shipped)

    def test_no_owner_name_or_private_paths_ship(self):  # review B4c I4
        import re
        dest = tmpdir(self) / "plugin"
        minstall.build_payload(HERE, dest)
        sys.path.insert(0, str(HERE / "bench"))
        import benchlib  # the owner's names and paths live only in the git-ignored denylist (B7b); generic paths always
        # a term that starts with punctuation is a path piece: it must not follow a word character (`cfg.x` is code)
        terms = [("" if t[:1].isalnum() else r"(?<!\w)") + re.escape(t) for t in benchlib.private_terms()]
        bad = re.compile("|".join([benchlib.GENERIC_PRIVATE.pattern] + terms), re.I)
        allowed = set()  # (file, matched text) pairs a reviewer explicitly accepted; none expected
        hits = []
        for f in sorted(dest.rglob("*")):
            if f.is_file():
                for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    for m in bad.finditer(line):
                        if (f.relative_to(dest).as_posix(), m.group(0)) not in allowed:
                            hits.append(f"{f.relative_to(dest).as_posix()}:{n}: {line.strip()[:100]}")
        self.assertEqual(hits, [])
        import mcapture
        self.assertTrue(issubclass(mcapture.NeedsUser, PermissionError))
        self.assertEqual([n for n in dir(mcapture) if n.startswith("Needs") and n != "NeedsUser"], [])  # no old name

    def test_no_owner_name_or_private_paths_in_the_installers_or_the_app_bundle(self):  # desktop app T9
        import re
        sys.path.insert(0, str(HERE / "bench"))
        import benchlib
        terms = [("" if t[:1].isalnum() else r"(?<!\w)") + re.escape(t) for t in benchlib.private_terms()]
        bad = re.compile("|".join([benchlib.GENERIC_PRIVATE.pattern] + terms), re.I)
        conf = json.loads((HERE / "app/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))
        shipped = [f for f in sorted((HERE / "installer").rglob("*")) if f.is_file() and "__pycache__" not in f.parts]
        shipped += [HERE / "app/src-tauri/tauri.conf.json"]
        shipped += [(HERE / "app/src-tauri" / src).resolve() for src in conf["bundle"]["resources"]]
        shipped += [HERE / "app/src-tauri" / src for src in conf["bundle"]["linux"]["deb"]["files"].values()]
        # the placeholder users of example paths (make_public's list: C:\\Users\\you\\code in the wizard) are not anyone's
        sys.path.insert(0, str(HERE / "scripts"))
        import make_public
        placeholder = re.compile(r"(?:/users/|/home/|\b[a-z]:\\users\\)(?:%s)(?=[/\\])"
                                 % "|".join(map(re.escape, make_public.PLACEHOLDER_USERS)), re.I)
        hits = []
        for f in shipped:
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if bad.search(placeholder.sub("", line)):
                    hits.append(f"{f.relative_to(HERE).as_posix()}:{n}: {line.strip()[:100]}")
        self.assertGreater(len(shipped), 10)
        self.assertEqual(hits, [])

    def test_refuses_a_non_empty_destination(self):
        dest = tmpdir(self)
        (dest / "old.txt").write_bytes("x".encode())
        with self.assertRaises(SystemExit):
            minstall.build_payload(HERE, dest)

    def test_a_missing_file_breaks_the_build(self):
        src = tmpdir(self)
        with self.assertRaises(SystemExit) as e:
            minstall.payload_files(src)
        self.assertIn("mind.py", str(e.exception))

    def test_license_is_apache_2(self):
        text = (HERE / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("Apache License", text); self.assertIn("Version 2.0, January 2004", text)

    def test_every_imported_repo_module_ships(self):  # review 2026-11-25 C1: mcp_server.py and 3 modules were left out
        import ast
        repo = {p.stem for p in HERE.glob("*.py")}
        shipped = {Path(r).stem for r in minstall.payload_files(HERE) if r.endswith(".py")}
        for name in sorted(shipped):
            for node in ast.walk(ast.parse((HERE / f"{name}.py").read_text(encoding="utf-8"))):
                mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                        else [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                for m in mods:
                    if m.split(".")[0] in repo:
                        self.assertIn(m.split(".")[0], shipped, f"{name}.py imports {m}, which is not in the payload")

    def test_payload_runs_on_its_own(self):  # every module the hooks import is in it
        dest = tmpdir(self) / "plugin"
        minstall.build_payload(HERE, dest)
        home = tmpdir(self)
        env = {"HOME": str(home), "USERPROFILE": str(home), "PATH": os.environ.get("PATH", "")}
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "SystemRoot") if k in os.environ})  # Windows: Python 3.9
        # cannot start without it ("_Py_HashRandomization_Init: failed to get random numbers")
        for argv in (["mind.py", "--help"], ["minstall.py", "check"], ["mind.py", "init", "--dry-run", "--yes"]):
            r = subprocess.run([sys.executable, "-I", str(dest / argv[0]), *argv[1:]], capture_output=True, text=True,
                               timeout=60, env=env, cwd=str(home), encoding="utf-8")
            self.assertEqual(r.returncode, 0, (argv, r.stdout, r.stderr))
        r = subprocess.run([sys.executable, "-I", str(dest / "guard.py")], input="{}", capture_output=True, text=True,
                           timeout=30, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((home / ".claude/keepsake/config.json").exists())  # dry run

    @unittest.skipUnless(shutil.which("claude"), "claude CLI not installed")
    def test_payload_is_a_valid_plugin_and_marketplace(self):
        dest = tmpdir(self) / "plugin"
        minstall.build_payload(HERE, dest)
        home = tmpdir(self)
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_CONFIG_DIR": str(home / ".claude")}
        env.pop("CLAUDECODE", None)
        r = subprocess.run(["claude", "plugin", "validate", str(dest)], capture_output=True, text=True, timeout=120,
                           env=env, stdin=subprocess.DEVNULL, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


# ------------------------------------------------------------------ python check

class TestPython(unittest.TestCase):
    def test_this_python_is_fine(self):
        self.assertIsNone(minstall.python_problem())

    def test_old_python_is_refused(self):
        self.assertIn("3.9", minstall.python_problem((3, 8)))

    def test_check_command(self):
        r = subprocess.run([sys.executable, "-I", str(HERE / "minstall.py"), "check"], capture_output=True, text=True,
                           timeout=30, encoding="utf-8")
        self.assertEqual(r.returncode, 0); self.assertIn("FTS5", r.stdout)


# ------------------------------------------------------------------ answers + init

class TestAnswers(FakeHome):
    def answers(self, text):
        f = self.tmp / "answers.txt"
        f.write_bytes(text.encode("utf-8-sig"))
        return minstall.read_answers(f)

    def test_parses_lines(self):
        v = self.answers("name=Layla Haddad\npronoun=she\nroot=C:\\Users\\l\\code\\\nroot=/home/l/src\n"
                         "vault=\nollama=1\nbogus=x\nno equals sign\n")
        self.assertEqual(v, {"name": "Layla Haddad", "pronoun": "she", "roots": ["C:\\Users\\l\\code\\", "/home/l/src"],
                             "vault": None, "ollama": True})

    def test_no_file_means_defaults(self):
        self.assertEqual(minstall.read_answers(None),
                         {"name": None, "pronoun": None, "roots": [], "vault": None, "ollama": False})

    def test_namespace_matches_mind_init_arguments(self):  # the wizard and `mind init` take the same values
        got = {}
        with mock.patch.object(minit, "run_init", lambda a, **kw: got.setdefault("a", a) and 0):
            mind.main(["init", "--yes"])
        self.assertEqual(set(vars(got["a"])) - {"cmd"}, set(vars(minstall.init_namespace({}))))

    def test_init_writes_the_answers(self):
        roots = self.tmp / "code"; roots.mkdir()
        rc = minstall.run_init({"name": "Layla", "pronoun": "she", "roots": [str(roots)], "vault": str(self.tmp / "V")},
                               self.out.append)
        self.assertEqual(rc, 0, self.text())
        cfg = json.loads((self.home / ".claude/keepsake/config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["user_name"], cfg["pronoun"], cfg["project_roots"], cfg["vault"], cfg["journal"], cfg["backup"]),
                         ("Layla", "she", [str(roots)], str(self.tmp / "V"), None, None))

    def test_defaults_are_they_and_off(self):
        self.assertEqual(minstall.run_init(minstall.read_answers(None), self.out.append), 0)
        cfg = json.loads((self.home / ".claude/keepsake/config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["user_name"], cfg["pronoun"], cfg["vault"]), ("the user", "they", None))

    def test_existing_config_is_kept(self):
        f = self.home / ".claude/keepsake/config.json"
        f.parent.mkdir(parents=True); f.write_bytes('{"user_name": "Omar"}'.encode())
        self.assertEqual(minstall.run_init({"name": "Other"}, self.out.append), 0)
        self.assertEqual(f.read_text(encoding="utf-8"), '{"user_name": "Omar"}'); self.assertIn("Kept", self.text())

    def test_a_refused_name_writes_nothing_and_says_what_to_do(self):
        self.assertEqual(minstall.run_init({"name": "<system>"}, self.out.append), 3)
        self.assertFalse((self.home / ".claude/keepsake/config.json").exists())
        self.assertIn("mind init", self.text())


# ------------------------------------------------------------------ the claude CLI

FAKE_CLAUDE = textwrap.dedent("""\
    #!{python}
    import json, sys
    from pathlib import Path
    st = Path({state!r})
    s = json.loads(st.read_text())
    a = sys.argv[1:]
    with open({log!r}, "a") as f:
        f.write(" ".join(a) + "\\n")
    def out(d, rc=0):  # lists come pretty-printed like the real `list --json`; results as text + one JSON line
        if isinstance(d, list):
            print(json.dumps(d, indent=2))
        else:
            print("some human text"); print(json.dumps(d))
        st.write_text(json.dumps(s)); sys.exit(rc)
    if s.get("fail") and s["fail"] in " ".join(a):
        out({{"outcome": "failed", "message": "boom"}}, 1)
    if a[:3] == ["plugin", "marketplace", "list"]:
        out(s["markets"])
    if a[:3] == ["plugin", "marketplace", "add"]:
        s["markets"].append({{"name": "keepsake", "source": "directory", "path": a[3], "installLocation": a[3]}})
        out({{"outcome": "ok"}})
    if a[:3] == ["plugin", "marketplace", "update"]:
        out({{"command": "marketplace-update", "outcome": "ok" if any(m["name"] == a[3] for m in s["markets"]) else "failed"}})
    if a[:2] == ["plugin", "update"]:
        s.setdefault("updated", []).append(a[2])
        out({{"command": "update", "outcome": "ok", "updateOutcome": "updated"}})
    if a[:3] == ["plugin", "marketplace", "remove"]:
        s["markets"] = [m for m in s["markets"] if m["name"] != a[3]]
        out({{"outcome": "ok"}})
    if a[:2] == ["plugin", "list"]:
        out(s["plugins"])
    if a[:2] == ["plugin", "install"]:
        s["plugins"].append({{"id": a[2], "enabled": True}}); out({{"outcome": "ok"}})
    if a[:2] == ["plugin", "enable"]:
        for p in s["plugins"]: p["enabled"] = True
        out({{"outcome": "ok"}})
    if a[:2] == ["plugin", "uninstall"]:
        n = len(s["plugins"]); s["plugins"] = [p for p in s["plugins"] if p["id"] != a[2]]
        out({{"outcome": "ok" if n != len(s["plugins"]) else "failed"}}, 0 if n != len(s["plugins"]) else 1)
    out({{"outcome": "failed"}}, 2)
""")


class ClaudeBase(FakeHome):
    def setUp(self):
        super().setUp()
        self.source = self.tmp / "app" / "plugin"; self.source.mkdir(parents=True)
        self.state, self.log = self.tmp / "claude-state.json", self.tmp / "claude.log"
        self.set_state()
        self.claude = self.tmp / "bin" / "claude"; self.claude.parent.mkdir()
        self.claude.write_bytes(FAKE_CLAUDE.format(python=sys.executable, state=str(self.state), log=str(self.log)).encode())
        self.claude.chmod(0o755)
        if os.name == "nt":  # Windows runs no #! script: the real claude there is an .exe or npm's claude.cmd
            script, self.claude = self.claude, self.claude.with_suffix(".cmd")
            self.claude.write_bytes(f'@"{sys.executable}" "{script}" %*\r\n'.encode())

    def set_state(self, markets=(), plugins=(), fail=None):
        self.state.write_bytes(json.dumps({"markets": list(markets), "plugins": list(plugins), "fail": fail}).encode())

    def calls(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def cstate(self):
        return json.loads(self.state.read_text(encoding="utf-8"))


class TestFindClaude(FakeHome):
    def test_explicit_and_env(self):
        f = self.tmp / "c"; f.write_bytes("".encode())
        self.assertEqual(minstall.find_claude(str(f)), str(f))
        self.assertIsNone(minstall.find_claude(str(self.tmp / "missing")))
        os.environ["KEEPSAKE_CLAUDE"] = str(f)
        self.assertEqual(minstall.find_claude(), str(f))

    def test_usual_places_when_path_is_minimal(self):  # a .pkg postinstall has PATH=/usr/bin:/bin:/usr/sbin:/sbin
        os.environ["PATH"] = str(self.tmp / "empty")
        f = self.home / ".local/bin/claude"; f.parent.mkdir(parents=True); f.write_bytes("".encode())
        self.assertEqual(minstall.find_claude(platform="darwin"), str(f))

    def test_nvm_newest_first(self):
        c = minstall.claude_candidates(self.home, env={}, platform="linux")
        for v in ("v18.0.0", "v22.1.0"):
            p = self.home / f".nvm/versions/node/{v}/bin/claude"; p.parent.mkdir(parents=True); p.write_bytes("".encode())
        c = minstall.claude_candidates(self.home, env={}, platform="linux")
        nvm = [str(p) for p in c if ".nvm" in str(p)]
        self.assertIn("v22.1.0", nvm[0])

    def test_windows_places(self):
        c = [str(p).replace("\\", "/") for p in minstall.claude_candidates(
            self.home, env={"APPDATA": "C:/Users/l/AppData/Roaming"}, platform="win32")]
        self.assertIn(str(self.home / ".local/bin/claude.exe").replace("\\", "/"), c)
        self.assertIn("C:/Users/l/AppData/Roaming/npm/claude.cmd", c)

    def test_claude_env_puts_its_folder_first_and_drops_claudecode(self):
        os.environ["CLAUDECODE"] = "1"
        env = minstall._claude_env("/x/nvm/bin/claude")
        self.assertTrue(env["PATH"].startswith("/x/nvm/bin")); self.assertNotIn("CLAUDECODE", env)


class TestRegister(ClaudeBase):
    def register(self):
        return minstall.register(self.source, str(self.claude), self.out.append)

    def test_fresh_machine(self):
        self.assertEqual(self.register(), 0, self.text())
        src = str(self.source.resolve())
        self.assertEqual(self.calls(), ["plugin marketplace list --json", "plugin list --json",
                                        f"plugin marketplace add {src} --json", "plugin install keepsake@keepsake --json"])
        self.assertIn("Restart Claude Code", self.text())

    def test_upgrade_refreshes_the_cached_copy(self):  # review B4c I3: Claude Code runs a copy in plugins/cache
        src = str(self.source.resolve())
        self.set_state([{"name": "keepsake", "path": src}], [{"id": "keepsake@keepsake", "enabled": True}])
        self.assertEqual(self.register(), 0, self.text())
        self.assertEqual(self.calls(), ["plugin marketplace list --json", "plugin list --json",
                                        "plugin marketplace update keepsake --json",
                                        "plugin update keepsake@keepsake --json"])
        self.assertNotIn("in place", self.text()); self.assertIn("Updated the Claude Code plugin", self.text())

    def test_failed_refresh_prints_the_commands(self):
        src = str(self.source.resolve())
        self.set_state([{"name": "keepsake", "path": src}], [{"id": "keepsake@keepsake", "enabled": True}], fail="update")
        self.assertEqual(self.register(), 3)
        self.assertIn("claude plugin marketplace update keepsake", self.text())
        self.assertIn("claude plugin update keepsake@keepsake", self.text())

    def test_disabled_plugin_is_refreshed_and_enabled(self):
        self.set_state([{"name": "keepsake", "path": str(self.source.resolve())}], [{"id": "keepsake@keepsake", "enabled": False}])
        self.assertEqual(self.register(), 0)
        self.assertIn("plugin update keepsake@keepsake --json", self.calls())
        self.assertIn("plugin enable keepsake@keepsake --json", self.calls())

    def test_development_copy_enabled_refuses(self):  # scripts/dev-install.sh: two copies would run every hook twice
        self.set_state(plugins=[{"id": "keepsake@keepsake-dev", "enabled": True}])
        self.assertEqual(self.register(), 3)
        self.assertEqual(self.calls(), ["plugin marketplace list --json", "plugin list --json"])
        t = self.text()
        self.assertIn("keepsake@keepsake-dev", t); self.assertIn("twice", t)
        self.assertIn("claude plugin uninstall keepsake@keepsake-dev", t)

    def test_development_copy_disabled_is_only_mentioned(self):
        self.set_state(plugins=[{"id": "keepsake@keepsake-dev", "enabled": False}])
        self.assertEqual(self.register(), 0, self.text())
        self.assertIn("plugin install keepsake@keepsake --json", self.calls())
        self.assertIn("keepsake@keepsake-dev", self.text())

    def test_a_marketplace_from_elsewhere_is_kept(self):
        self.set_state([{"name": "keepsake", "source": "github", "repo": "someone/keepsake"}])
        self.assertEqual(self.register(), 0)
        self.assertFalse(any("marketplace add" in c or "update" in c for c in self.calls()))
        self.assertEqual(self.cstate()["markets"][0]["repo"], "someone/keepsake")
        self.assertIn("someone/keepsake", self.text())

    def test_failure_prints_the_commands(self):
        self.set_state(fail="install")
        self.assertEqual(self.register(), 3)
        self.assertIn(f"claude plugin marketplace add {self.source.resolve()}", self.text())
        self.assertIn("claude plugin install keepsake@keepsake", self.text())

    def test_no_claude_says_so_and_prints_the_commands(self):
        os.environ["PATH"] = str(self.tmp / "empty")
        with mock.patch.object(minstall, "claude_candidates", return_value=[]):
            self.assertEqual(minstall.register(self.source, None, self.out.append), 3)
        t = self.text()
        self.assertIn("was not found", t); self.assertIn("claude plugin install keepsake@keepsake", t)
        self.assertIn(str(self.source.resolve()), t)

    LEGACY = {"hooks": {"SessionStart": [{"hooks": [
        {"type": "command", "command": "python3 -I /Users/u/.claude/mind/mind.py sync --hook"}]}]}, "model": "x"}

    def test_legacy_settings_hooks_are_reported_not_changed(self):  # minor 4 (re-review B4): they would run twice
        settings = self.home / ".claude/settings.json"
        settings.write_bytes(json.dumps(self.LEGACY).encode())
        before = settings.read_bytes()
        self.assertEqual(self.register(), 3, self.text())
        self.assertIn("plugin install keepsake@keepsake --json", self.calls())  # registered all the same
        t = self.text()
        self.assertIn("twice", t); self.assertIn("init --adopt-plugin", t); self.assertIn("settings.json", t)
        self.assertEqual(settings.read_bytes(), before)
        self.assertEqual(list(settings.parent.glob("settings.json.bak*")), [])

    def test_legacy_hooks_under_claude_config_dir_count(self):  # the config dir Claude Code actually uses
        cfg = self.tmp / "other-config"; cfg.mkdir()
        (cfg / "settings.local.json").write_bytes(json.dumps(self.LEGACY).encode())
        os.environ["CLAUDE_CONFIG_DIR"] = str(cfg)
        self.assertEqual(self.register(), 3, self.text())
        t = self.text()
        self.assertIn(str(cfg / "settings.local.json"), t); self.assertIn("by hand", t)
        # review M3: the adopt command edits only ~/.claude (and checks the plugin there), so it is not offered here
        self.assertNotIn("adopt-plugin", t)

    def test_no_legacy_hooks_no_warning(self):
        (self.home / ".claude/settings.json").write_bytes(json.dumps({"hooks": {}, "model": "x"}).encode())
        self.assertEqual(self.register(), 0, self.text())
        self.assertNotIn("adopt-plugin", self.text())

    def test_paths_with_spaces_are_quoted_in_the_commands(self):
        self.assertEqual(minstall.manual_commands("C:\\Program Files\\keepsake")[0],
                         'claude plugin marketplace add "C:\\Program Files\\keepsake"')


class TestUnregister(ClaudeBase):
    def test_removes_ours_and_old_hooks_keeps_data(self):
        src = str(self.source.resolve())
        self.set_state([{"name": "keepsake", "path": src}], [{"id": "keepsake@keepsake", "enabled": True}])
        settings = self.home / ".claude/settings.json"
        settings.write_bytes(json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": "python3 -I /Users/u/.claude/mind/mind.py sync --hook"}]}]}, "model": "x"}).encode())
        data = self.home / ".claude/keepsake"; data.mkdir(parents=True); (data / "config.json").write_bytes("{}".encode())
        self.assertEqual(minstall.unregister(self.source, str(self.claude), self.out.append), 0, self.text())
        self.assertEqual(self.cstate(), {"markets": [], "plugins": [], "fail": None})
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["hooks"], {})
        self.assertTrue((data / "config.json").exists()); self.assertIn("Your data stays", self.text())

    def test_a_marketplace_from_elsewhere_is_left_alone(self):
        self.set_state([{"name": "keepsake", "repo": "someone/keepsake"}], [{"id": "keepsake@keepsake", "enabled": True}])
        minstall.unregister(self.source, str(self.claude), self.out.append)
        self.assertEqual(len(self.cstate()["plugins"]), 1); self.assertEqual(len(self.cstate()["markets"]), 1)

    def test_no_claude_prints_the_commands(self):
        os.environ["PATH"] = str(self.tmp / "empty")
        with mock.patch.object(minstall, "claude_candidates", return_value=[]):
            self.assertEqual(minstall.unregister(self.source, None, self.out.append), 3)
        self.assertIn("claude plugin uninstall keepsake@keepsake", self.text())

    def test_refused_inside_claude_code(self):  # review B4c I1: it switches the hooks (and the Bash guard) off
        src = str(self.source.resolve())
        self.set_state([{"name": "keepsake", "path": src}], [{"id": "keepsake@keepsake", "enabled": True}])
        settings = self.home / ".claude/settings.json"
        before = json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "python3 -I /Users/u/.claude/mind/guard.py"}]}]}})
        settings.write_bytes(before.encode())
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(minstall.unregister(self.source, str(self.claude), self.out.append), 1)
        self.assertEqual(self.calls(), []); self.assertEqual(settings.read_text(encoding="utf-8"), before)
        self.assertEqual(len(self.cstate()["plugins"]), 1)
        self.assertIn("refused", self.text()); self.assertIn("own terminal", self.text())
        r = subprocess.run([sys.executable, "-I", str(HERE / "minstall.py"), "unregister", "--source", str(self.source),
                            "--claude", str(self.claude)], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "CLAUDECODE": "1"}, encoding="utf-8")
        self.assertEqual(r.returncode, 1, r.stdout); self.assertEqual(settings.read_text(encoding="utf-8"), before)

    def test_register_and_setup_refused_inside_claude_code(self):  # they install / switch the plugin's hooks
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(minstall.register(self.source, str(self.claude), self.out.append), 1)
        with mock.patch.object(minstall, "run_init") as init:
            self.assertEqual(minstall.setup(self.source, {}, self.out.append, str(self.claude)), 1)
        init.assert_not_called(); self.assertEqual(self.calls(), [])
        self.assertFalse(mconfig.config_path().exists())

    def test_setup_gui_refuses_before_any_dialog(self):  # minor 8 (re-review B4): no question asked, then refused
        os.environ["CLAUDECODE"] = "1"
        with mock.patch.object(minstall, "mac_dialogs") as dialogs, mock.patch.object(minstall, "_osa") as osa, \
                mock.patch.object(minstall, "_watchdog") as dog, mock.patch.object(minstall, "run_init") as init, \
                contextlib.redirect_stdout(io.StringIO()) as said:
            rc = minstall.main(["setup", "--source", str(self.source), "--claude", str(self.claude), "--gui",
                                "--budget", "60"])
        self.assertEqual(rc, 1); self.assertIn("refused", said.getvalue())
        dialogs.assert_not_called(); osa.assert_not_called(); dog.assert_not_called(); init.assert_not_called()
        self.assertEqual(self.calls(), [])

    def test_every_settings_hook_remover_refuses_inside_claude_code(self):
        """Audit (review B4c I1): every caller of minit.remove_legacy is behind a CLAUDECODE refusal."""
        import ast
        callers = []
        for name in ("minit.py", "minstall.py", "mind.py", "mcapture.py", "mindex.py", "mserve.py", "mversion.py"):
            tree = ast.parse((HERE / name).read_text(encoding="utf-8"))
            for fn in ast.walk(tree):
                if isinstance(fn, ast.FunctionDef) and fn.name != "remove_legacy":
                    src = ast.get_source_segment((HERE / name).read_text(encoding="utf-8"), fn)
                    calls = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and
                             getattr(c.func, "id", getattr(c.func, "attr", None)) == "remove_legacy"]
                    if calls:
                        callers.append(f"{name}:{fn.name}")
                        self.assertTrue("_refuse_in_claude_code" in src or 'environ.get("CLAUDECODE")' in src, fn.name)
        self.assertEqual(sorted(callers), ["minit.py:run_init", "minit.py:run_uninstall", "minstall.py:unregister"])


# ------------------------------------------------------------------ Windows: which python3 the hooks use (B4c I5)

class TestPythonPlan(FakeHome):
    """The Windows wizard puts its private Python on the user PATH only when the user's own `python3` is missing or
    is the Microsoft Store alias; a working python3 of their own (Scoop, pyenv-win, conda, python.org) is left first."""
    def setUp(self):
        super().setUp()
        self.private = self.tmp / "app" / "python"; self.private.mkdir(parents=True)
        (self.private / "python3.exe").write_bytes("".encode())
        self.ran = []

    def tool(self, folder, name="python3.exe"):
        d = self.tmp / folder; d.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes("".encode()); return d

    def plan(self, dirs, rc=0):
        def runner(argv, **kw):
            self.ran.append(argv); return subprocess.CompletedProcess(argv, rc, "", "")
        path = os.pathsep.join(str(d) for d in dirs)
        return minstall.python_plan(self.private, path=path, runner=runner, platform="win32", report=self.out.append)

    def test_no_python3_prepends(self):
        self.assertEqual(self.plan([self.tmp / "empty"]), "prepend"); self.assertEqual(self.ran, [])

    def test_store_alias_prepends(self):
        alias = self.tool("Users/u/AppData/Local/Microsoft/WindowsApps")
        self.assertEqual(self.plan([alias]), "prepend"); self.assertEqual(self.ran, [])
        self.assertIn("Microsoft Store", self.text())

    def test_a_working_python3_of_the_users_is_left_first(self):
        scoop = self.tool("scoop/shims")
        alias = self.tool("Microsoft/WindowsApps")
        self.assertEqual(self.plan([scoop, alias], rc=0), "leave")
        self.assertEqual(self.ran[0][0], str(scoop / "python3.exe"))
        self.assertEqual(self.ran[0][1:3], ["-I", str(Path(minstall.__file__).resolve())])
        self.assertEqual(self.ran[0][3], "check")
        self.assertIn(str(scoop / "python3.exe"), self.text())

    def test_a_python3_that_cannot_run_keepsake_appends_and_says_so(self):
        old = self.tool("Python38")
        self.assertEqual(self.plan([old], rc=1), "append")
        t = self.text()
        self.assertIn(str(old / "python3.exe"), t); self.assertIn("3.9", t); self.assertIn("end of your PATH", t)

    def test_the_private_folder_itself_is_ignored(self):  # an upgrade from a version that put it first
        self.assertEqual(self.plan([self.private, self.tmp / "empty"]), "prepend"); self.assertEqual(self.ran, [])
        scoop = self.tool("scoop/shims")
        self.assertEqual(self.plan([self.private, scoop], rc=0), "leave")

    def test_pyenv_win_bat_shim_counts(self):
        pyenv = self.tool("pyenv-win/shims", "python3.bat")
        self.assertEqual(self.plan([pyenv], rc=0), "leave")
        self.assertEqual(self.ran[0][0], str(pyenv / "python3.bat"))

    def test_cli_exit_codes(self):
        env = {**os.environ, "PATH": str(self.tmp / "empty")}
        r = subprocess.run([sys.executable, "-I", str(HERE / "minstall.py"), "python-plan", "--private",
                            str(self.private)], capture_output=True, text=True, timeout=60, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, minstall.PLAN_CODES["prepend"], r.stdout + r.stderr)
        self.assertEqual(minstall.PLAN_CODES, {"leave": 20, "prepend": 21, "append": 22})


# ------------------------------------------------------------------ data, asked in a dialog

class TestPurgeDialog(FakeHome):
    def setUp(self):
        super().setUp()
        self.data = self.home / ".claude/keepsake"
        (self.data / "state").mkdir(parents=True)
        for n in ("config.json", "index.db", "inbox.json", "state/schema.json"):
            (self.data / n).write_bytes("{}".encode())
        self.mem = self.home / ".claude/projects/-x/memory"; self.mem.mkdir(parents=True)
        (self.mem / "MEMORY.md").write_bytes("- [x](x.md)".encode())
        self.shown = []

    def confirm(self, answer):
        def f(title, text, ok, timeout):
            self.shown.append((title, text, ok))
            return answer
        return f

    def test_cancel_keeps_everything(self):
        self.assertEqual(minstall.purge_dialog(self.out.append, self.confirm(False)), 0)
        self.assertTrue((self.data / "index.db").exists()); self.assertIn("Kept", self.text())
        title, text, ok = self.shown[0]
        self.assertIn("index.db", text); self.assertIn("memory notes", text); self.assertNotIn("MEMORY.md", text)
        self.assertEqual(ok, "Delete them")
        import mplatform
        self.assertEqual(mplatform._refusal(text), "")  # the real dialog would show it
        self.assertTrue(mplatform._LABEL.fullmatch(title) and mplatform._LABEL.fullmatch(ok))

    def test_click_deletes_only_keepsakes_files(self):
        (self.data / "mine.txt").write_bytes("mine".encode())
        self.assertEqual(minstall.purge_dialog(self.out.append, self.confirm(True)), 0)
        self.assertEqual([p.name for p in self.data.iterdir()], ["mine.txt"])
        self.assertTrue((self.mem / "MEMORY.md").exists())

    def test_a_shared_state_dir_keeps_foreign_backups(self):  # minor 7 (re-review B4): backups/ is a generic name
        ext = self.tmp / "shared"; (ext / "backups").mkdir(parents=True)
        (ext / "backups/index-v1-20261124-101010Z.db").write_bytes("x".encode()); (ext / "backups/taxes-2025.zip").write_bytes("x".encode())
        (ext / "mind.log").write_bytes("x".encode())
        os.environ["MIND_STATE_DIR"] = str(ext)
        self.assertEqual(minstall.purge_dialog(self.out.append, self.confirm(True)), 0)
        self.assertEqual(sorted(p.name for p in (ext / "backups").iterdir()), ["taxes-2025.zip"])
        self.assertFalse((ext / "mind.log").exists())

    def test_emptied_folder_goes(self):
        minstall.purge_dialog(self.out.append, self.confirm(True))
        self.assertFalse(self.data.exists())

    def test_an_external_state_dir_is_asked_about_and_purged_too(self):  # like `mind uninstall --purge`
        ext = self.tmp / "elsewhere-state"; (ext / "trash").mkdir(parents=True)
        for n in ("mind.log", "injections.jsonl", "trash/t-20261124-101010-ab12.md"):
            (ext / n).write_bytes("x".encode())
        (ext / "notes-of-mine.txt").write_bytes("mine".encode())
        os.environ["MIND_STATE_DIR"] = str(ext)
        self.assertEqual(minstall.purge_dialog(self.out.append, self.confirm(True)), 0, self.text())
        text = self.shown[0][1]
        self.assertIn(str(ext), text); self.assertIn("mind.log", text); self.assertIn("injections.jsonl", text)
        self.assertEqual(sorted(p.name for p in ext.iterdir()), ["notes-of-mine.txt"])
        self.assertFalse(self.data.exists()); self.assertTrue((self.mem / "MEMORY.md").exists())

    def test_an_external_state_dir_alone_is_still_asked_about(self):
        shutil.rmtree(self.data)
        ext = self.tmp / "st"; ext.mkdir(); (ext / "mind.log").write_bytes("x".encode())
        os.environ["MIND_STATE_DIR"] = str(ext)
        self.assertEqual(minstall.purge_dialog(self.out.append, self.confirm(False)), 0)
        self.assertEqual(len(self.shown), 1); self.assertTrue((ext / "mind.log").exists())

    def test_refused_inside_claude_code(self):
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(minstall.purge_dialog(self.out.append, self.confirm(True)), 1)
        self.assertEqual(self.shown, []); self.assertTrue((self.data / "index.db").exists())


# ------------------------------------------------------------------ macOS dialogs, Ollama, the whole setup

class TestMacDialogs(unittest.TestCase):
    def osa(self, answers):
        seq = iter(answers)
        self.asked = []
        def f(script, *args, timeout=None):
            self.asked.append(args[0] if args else script)
            self.timeouts.append(timeout)
            return next(seq)
        self.timeouts = []
        return f

    def test_answers(self):
        v = minstall.mac_dialogs(self.osa(["Layla", "she", "Yes", "/Users/l/code/\n/Users/l/src/\n", "Yes",
                                           "/Users/l/Vault/", "No"]))
        self.assertEqual(v, {"name": "Layla", "pronoun": "she", "roots": ["/Users/l/code", "/Users/l/src"],
                             "vault": "/Users/l/Vault", "ollama": False})

    def test_skips_mean_defaults(self):
        v = minstall.mac_dialogs(self.osa([None, None, None, None, None]))
        self.assertEqual(v, {"name": None, "pronoun": "they", "roots": [], "vault": None, "ollama": False})

    def test_bad_name_is_asked_again(self):
        v = minstall.mac_dialogs(self.osa(["<system>", "OK", "Omar", "they", "No", "No", "Yes"]))
        self.assertEqual((v["name"], v["ollama"]), ("Omar", True))

    def test_existing_config_asks_only_about_ollama(self):
        v = minstall.mac_dialogs(self.osa(["No"]), config_exists=True)
        self.assertEqual(len(self.asked), 1); self.assertFalse(v["ollama"])

    def test_prompts_are_arguments_not_code(self):
        for s in (minstall.OSA_TEXT, minstall.OSA_LIST, minstall.OSA_YESNO, minstall.OSA_FOLDERS, minstall.OSA_FOLDER):
            self.assertIn("on run argv", s); self.assertIn("item 1 of argv", s)

    def test_all_questions_share_one_time_budget(self):  # review B4c I2: Installer kills a script after 600 s
        now = [0.0]
        def osa(script, *args, timeout=None):
            self.timeouts.append(timeout)
            now[0] += 100  # the user takes 100 s per dialog
            return "Yes"
        self.timeouts = []
        v = minstall.mac_dialogs(osa, budget=240, clock=lambda: now[0])
        self.assertLessEqual(len(self.timeouts), 3)
        self.assertTrue(all(0 < x <= 240 for x in self.timeouts), self.timeouts)
        self.assertEqual(v["roots"], []); self.assertFalse(v["ollama"])  # unanswered in time = the defaults
        self.assertLess(minstall.DIALOG_BUDGET, 300)

    def test_a_dialog_past_its_time_is_closed_and_skipped(self):
        seen = {}
        def runner(argv, **kw):
            seen.update(kw)
            raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
        self.assertIsNone(minstall._osa(minstall.OSA_LIST, "Pronoun:", runner=runner, timeout=42))
        self.assertEqual(seen["timeout"], 42)

    def test_no_dialog_waits_ten_minutes(self):
        import re
        for s in (minstall.OSA_TEXT, minstall.OSA_YESNO):
            secs = [int(x) for x in re.findall(r"giving up after (\d+)", s)]
            self.assertTrue(secs and max(secs) <= 120, s)


class TestOllama(FakeHome):
    def test_ready_does_nothing(self):
        self.ollama.stop()
        with mock.patch.object(minit, "ollama_state", return_value="ok"):
            run = mock.Mock()
            self.assertEqual(minstall.ensure_ollama(self.out.append, "win32", runner=run), 0)
            run.assert_not_called()
        self.ollama.start()

    def test_missing_without_a_package_manager_prints_where_to_get_it(self):
        with mock.patch.object(minstall, "package_manager_install", return_value=None):
            self.assertEqual(minstall.ensure_ollama(self.out.append, "win32", runner=mock.Mock()), 3)
        self.assertIn("https://ollama.com/download", self.text()); self.assertIn("ollama pull embeddinggemma", self.text())

    def test_installs_with_the_package_manager_then_pulls(self):
        states = iter(["missing", "stopped", "no-model", "no-model", "ok", "ok"])
        self.ollama.stop()
        ran = []
        def runner(argv, timeout=None):
            ran.append(argv); return subprocess.CompletedProcess(argv, 0)
        with mock.patch.object(minit, "ollama_state", side_effect=lambda: next(states)), \
                mock.patch.object(minstall, "package_manager_install", return_value=["winget", "install", "--id", "Ollama.Ollama"]), \
                mock.patch.object(minstall, "find_ollama", return_value="C:/O/ollama.exe"), \
                mock.patch("mplatform.spawn_detached") as spawn:
            self.assertEqual(minstall.ensure_ollama(self.out.append, "win32", wait=1, runner=runner), 0, self.text())
        self.ollama.start()
        self.assertEqual(ran, [["winget", "install", "--id", "Ollama.Ollama"], ["C:/O/ollama.exe", "pull", "embeddinggemma"]])
        spawn.assert_called_once_with(["C:/O/ollama.exe", "serve"])

    def test_package_manager_argv(self):
        with mock.patch("mplatform.path_tool", return_value="C:/W/winget.exe"):
            argv = minstall.package_manager_install("win32")
        self.assertEqual(argv[:4], ["C:/W/winget.exe", "install", "--id", "Ollama.Ollama"])
        self.assertIn("--exact", argv)
        self.assertIsNone(minstall.package_manager_install("linux"))


class TestSetup(FakeHome):
    def test_order_is_ollama_then_init_then_register(self):
        order = []
        with mock.patch.object(minstall, "ensure_ollama", lambda *a, **k: order.append("ollama") or 0), \
                mock.patch.object(minstall, "run_init", lambda *a, **k: order.append("init") or 0), \
                mock.patch.object(minstall, "register", lambda *a, **k: order.append("register") or 3):
            rc = minstall.setup("/x", {"ollama": True}, self.out.append)
        self.assertEqual((order, rc), (["ollama", "init", "register"], 3))

    def test_no_ollama_unless_asked(self):
        with mock.patch.object(minstall, "ensure_ollama") as o, \
                mock.patch.object(minstall, "run_init", return_value=0), mock.patch.object(minstall, "register", return_value=0):
            self.assertEqual(minstall.setup("/x", {}, self.out.append), 0)
        o.assert_not_called()

    def test_later_defers_ollama_to_the_background_job(self):  # the macOS postinstall must end well within 600 s
        later = self.tmp / "later.txt"
        with mock.patch.object(minstall, "ensure_ollama") as o, \
                mock.patch.object(minstall, "register", return_value=3):
            rc = minstall.setup("/x", {"ollama": True}, self.out.append, later=later)
        o.assert_not_called()
        self.assertEqual(rc, 3)
        vals = minstall.read_later(later)
        self.assertEqual((vals["ollama"], vals["rc"], vals["wrote_config"]), (True, 3, True))
        self.assertIn("background", self.text())

    def test_later_records_a_kept_config(self):
        mconfig.config_path().parent.mkdir(parents=True, exist_ok=True)
        mconfig.config_path().write_bytes('{"user_name": "Omar"}'.encode())
        later = self.tmp / "later.txt"
        with mock.patch.object(minstall, "register", return_value=0):
            minstall.setup("/x", {}, self.out.append, later=later)
        self.assertEqual(minstall.read_later(later), {"ollama": False, "rc": 0, "wrote_config": False})

    def test_deadline_reaches_the_claude_calls(self):
        got = {}
        with mock.patch.object(minstall, "run_init", return_value=0), \
                mock.patch.object(minstall, "register", side_effect=lambda *a, **k: got.update(k) or 0):
            minstall.setup("/x", {}, self.out.append, deadline=123.0)
        self.assertEqual(got.get("deadline"), 123.0)

    def test_report_file_gets_every_line(self):
        f = self.tmp / "report.txt"
        r = minstall.Report(f, out=self.out.append)
        r("one"); r("two")
        self.assertEqual(f.read_text(encoding="utf-8"), "one\ntwo\n"); self.assertEqual(self.out, ["one", "two"])
        g = self.tmp / "win.txt"
        w = minstall.Report(g, out=self.out.append, bom=True)
        w("Layla ليلى"); w("two")
        self.assertEqual(g.read_bytes(), "\ufeffLayla ليلى\ntwo\n".encode("utf-8"))

class TestFinish(FakeHome):
    """`minstall finish`: what the macOS postinstall hands to a detached job (Ollama, the last dialog)."""
    def later(self, **kw):
        f = self.tmp / "later.txt"
        minstall.write_later(f, **kw)
        return f

    def test_ollama_then_embed_model_then_notice(self):
        f = self.later(ollama=True, rc=0, wrote_config=True)
        path = mconfig.config_path(); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(json.dumps({"user_name": "Layla", "pronoun": "she"}).encode())
        shown = []
        with mock.patch.object(minstall, "ensure_ollama", return_value=0) as o:
            rc = minstall.finish(f, self.out.append, gui=True, notice=shown.append)
        o.assert_called_once()
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["embed_model"], minit.EMBED_MODEL)
        self.assertEqual(len(shown), 1); self.assertIn("Restart Claude Code", shown[0])
        self.assertFalse(f.exists())

    def test_a_kept_config_is_not_edited(self):
        f = self.later(ollama=True, rc=0, wrote_config=False)
        path = mconfig.config_path(); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes('{"user_name": "Omar"}'.encode())
        with mock.patch.object(minstall, "ensure_ollama", return_value=0):
            minstall.finish(f, self.out.append, gui=False, notice=self.fail)
        self.assertEqual(path.read_text(encoding="utf-8"), '{"user_name": "Omar"}')

    def test_a_step_left_says_where_the_commands_are(self):
        f = self.later(ollama=False, rc=3, wrote_config=True)
        shown = []
        with mock.patch.object(minstall, "ensure_ollama") as o:
            self.assertEqual(minstall.finish(f, self.out.append, gui=True, notice=shown.append), 3)
        o.assert_not_called()
        self.assertIn("keepsake-install.log", shown[0])

    def test_nothing_to_do_without_gui_or_ollama(self):
        f = self.later(ollama=False, rc=0, wrote_config=True)
        with mock.patch.object(minstall, "ensure_ollama") as o:
            self.assertEqual(minstall.finish(f, self.out.append, gui=False, notice=self.fail), 0)
        o.assert_not_called(); self.assertEqual(self.out, [])

    def test_missing_later_file_says_setup_did_not_complete(self):  # minor 5 (re-review B4): setup died before it
        self.assertEqual(minstall.finish(self.tmp / "nope", self.out.append, gui=False, notice=self.fail), 1)
        t = self.text()
        self.assertIn("did not complete", t)
        here = Path(minstall.__file__).resolve()
        self.assertIn(f"python3 -I {minstall._q(here)} setup --source {minstall._q(here.parent)} --gui", t)
        shown = []
        self.assertEqual(minstall.finish(self.tmp / "nope", self.out.append, gui=True, notice=shown.append), 1)
        self.assertEqual(len(shown), 1); self.assertIn("keepsake-install.log", shown[0])


class TestDeadline(ClaudeBase):
    def test_each_claude_call_gets_at_most_the_time_left(self):
        import time as _t
        seen = []
        real = minstall.run_claude
        def spy(exe, *args, timeout=minstall.CLAUDE_TIMEOUT):
            seen.append(timeout); return real(exe, *args, timeout=timeout)
        with mock.patch.object(minstall, "run_claude", spy):
            self.assertEqual(minstall.register(self.source, str(self.claude), self.out.append,
                                               deadline=_t.monotonic() + 50), 0, self.text())
        self.assertTrue(seen and all(0 < x <= 50 + 1e-6 for x in seen), seen)  # Windows clock: 50.00000000000003

    def test_no_time_left_prints_the_commands(self):
        import time as _t
        self.assertEqual(minstall.register(self.source, str(self.claude), self.out.append,
                                           deadline=_t.monotonic() - 1), 3)
        self.assertEqual(self.calls(), [])
        self.assertIn("claude plugin install keepsake@keepsake", self.text())
        # nothing was listed, so it cannot tell a first install from an upgrade: both pairs, each named
        self.assertIn("claude plugin marketplace update keepsake", self.text())
        self.assertIn("upgrade", self.text())

    def out_of_time_after(self, n):
        """register() whose clock runs out after n claude calls."""
        import time as _t
        real, seen = minstall.run_claude, []
        def spy(exe, *args, timeout=minstall.CLAUDE_TIMEOUT):
            seen.append(args); return real(exe, *args, timeout=timeout)
        clock = mock.Mock(monotonic=lambda: 0.0 if len(seen) < n else 1000.0, strftime=_t.strftime, sleep=_t.sleep)
        with mock.patch.object(minstall, "run_claude", spy), mock.patch.object(minstall, "time", clock):
            return minstall.register(self.source, str(self.claude), self.out.append, deadline=100.0)

    def test_out_of_time_on_an_upgrade_prints_the_refresh_commands(self):  # minor 1 (re-review B4)
        self.set_state([{"name": "keepsake", "path": str(self.source.resolve())}],
                       [{"id": "keepsake@keepsake", "enabled": True}])
        self.assertEqual(self.out_of_time_after(2), 3)
        self.assertEqual(self.calls(), ["plugin marketplace list --json", "plugin list --json"])
        t = self.text()
        self.assertIn("claude plugin marketplace update keepsake", t); self.assertIn("claude plugin update keepsake@keepsake", t)
        self.assertNotIn("marketplace add", t); self.assertNotIn("claude plugin install", t)

    def test_out_of_time_with_our_marketplace_but_no_plugin_is_not_an_upgrade(self):  # review M2
        """A run that added the marketplace, then ran out of time before `plugin install`: the plugin is missing, so
        `plugin update` would fail; the next run's out-of-time message gives the install command."""
        self.set_state([{"name": "keepsake", "path": str(self.source.resolve())}], [])
        self.assertEqual(self.out_of_time_after(2), 3)
        t = self.text()
        self.assertIn("claude plugin install keepsake@keepsake", t); self.assertNotIn("claude plugin update", t)

    def test_out_of_time_on_a_fresh_install_prints_add_and_install(self):
        self.assertEqual(self.out_of_time_after(2), 3)
        t = self.text()
        self.assertIn(f"claude plugin marketplace add {self.source.resolve()}", t)
        self.assertIn("claude plugin install keepsake@keepsake", t); self.assertNotIn("marketplace update", t)


class TestSetupCli(ClaudeBase):
    def test_cli_setup_end_to_end_with_a_fake_claude(self):  # what the wizards run, as a separate process
        ans = self.tmp / "a.txt"; ans.write_bytes("name=Layla\npronoun=she\n".encode())
        rep = self.tmp / "r.txt"
        env = {k: v for k, v in os.environ.items() if k not in ("MIND_DATA_DIR", "MIND_STATE_DIR")}
        r = subprocess.run([sys.executable, "-I", str(HERE / "minstall.py"), "setup", "--source", str(self.source),
                            "--answers", str(ans), "--claude", str(self.claude), "--report", str(rep)],
                           capture_output=True, text=True, timeout=120, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = json.loads((self.home / ".claude/keepsake/config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["user_name"], cfg["pronoun"]), ("Layla", "she"))
        self.assertIn("Installed the Claude Code plugin", rep.read_text(encoding="utf-8"))
        self.assertIn(f"plugin marketplace add {self.source.resolve()} --json", self.calls())

    def test_cli_setup_prints_an_arabic_name_through_a_non_utf8_pipe(self):  # Windows: a pipe is cp1252 below 3.15
        ans = self.tmp / "a.txt"; ans.write_bytes("name=\u0644\u064a\u0644\u0649\npronoun=she\n".encode())
        env = {k: v for k, v in os.environ.items() if k not in ("MIND_DATA_DIR", "MIND_STATE_DIR")}
        env.update(LC_ALL="en_US.ISO8859-1", LANG="en_US.ISO8859-1")  # a non-UTF-8 stdout where the system has one
        r = subprocess.run([sys.executable, "-X", "utf8=0", "-I", str(HERE / "minstall.py"), "setup", "--source",
                            str(self.source), "--answers", str(ans), "--claude", str(self.claude)],
                           capture_output=True, timeout=120, env=env)
        self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace"))
        self.assertIn('"user_name": "\u0644\u064a\u0644\u0649"', r.stdout.decode("utf-8"))

    def test_cli_setup_later_then_finish(self):  # the macOS postinstall's two commands, as separate processes
        rep, later = self.tmp / "r.txt", self.tmp / "later.txt"
        env = {k: v for k, v in os.environ.items() if k not in ("MIND_DATA_DIR", "MIND_STATE_DIR")}
        base = [sys.executable, "-I", str(HERE / "minstall.py")]
        r = subprocess.run(base + ["setup", "--source", str(self.source), "--claude", str(self.claude), "--report",
                                   str(rep), "--later", str(later), "--budget", "60", "--ollama"],
                           capture_output=True, text=True, timeout=120, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(minstall.read_later(later), {"ollama": True, "rc": 0, "wrote_config": True})
        self.assertIn("background", rep.read_text(encoding="utf-8"))
        minstall.write_later(later, ollama=False, rc=3, wrote_config=True)  # never a real Ollama install in a test
        r = subprocess.run(base + ["finish", "--later", str(later), "--report", str(rep)],
                           capture_output=True, text=True, timeout=120, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertFalse(later.exists())


# ------------------------------------------------------------------ the wizard files (built and run only in CI)

class TestInstallerFiles(unittest.TestCase):
    def read(self, rel):
        return (HERE / rel).read_text(encoding="utf-8")

    def test_inno_script(self):
        t = self.read("installer/windows/keepsake.iss")
        for s in ("PrivilegesRequired=lowest", "LicenseFile={#RepoDir}\\LICENSE", "DisableWelcomePage=no",
                  "ChangesEnvironment=yes", "python-plan --private", "'Install Ollama and download embeddinggemma'",
                  "PronounPage.Add('they')", "PronounPage.SelectedValueIndex := 0",
                  "'No vault'", "setup --source", "--answers", "unregister --source", "purge-dialog",
                  "not UninstallSilent()", "SaveStringsToUTF8File"):
            self.assertIn(s, t)
        self.assertNotIn("PrivilegesRequired=admin", t)
        self.assertNotIn("{olddata}", t)  # review B4c I5: PATH is changed by code, only as python_plan says
        for code, mode in (("20", "0"), ("22", "2")):
            self.assertRegex(t, code + r": SetUserPath\(Dir, " + mode + r"\)")
        self.assertIn("SetUserPath(Dir, 1)", t)  # anything else (the plan could not run): first, as before
        self.assertIn("SetUserPath(ExpandConstant('{app}\\python'), 0)", t)  # uninstall removes it wherever it is
        self.assertIn("OptionsPage.Values[0] := False", t)  # Ollama (a big download) is opt-in
        # review B4c minor: an upgrade replaces python3.exe and the plugin files, which a running hook may hold
        for s in ("CloseApplications=yes", "CloseApplicationsFilter=*.exe,*.dll,*.pyd,*.py", "RestartApplications=no"):
            self.assertIn(s, t)

    def test_project_folders_may_stay_empty(self):  # v0.2.0 CI: an input DIR page refuses empty boxes
        t = self.read("installer/windows/keepsake.iss")
        self.assertIn("RootsPage := CreateInputQueryPage(PronounPage.ID", t)
        self.assertIn("RootsPage: TInputQueryWizardPage;", t)
        self.assertNotIn("CreateInputDirPage(PronounPage.ID", t)
        self.assertIn("RootProblem(RootsPage.Values[I])", t)  # a filled box must be a full path

    def test_installer_workflow_finds_one_pkg_and_publishes_assets(self):
        t = self.read(".github/workflows/installers.yml")
        self.assertNotIn("ls build/macos/keepsake-*.pkg", t)  # also matched keepsake-component.pkg
        self.assertNotIn("-pkg build/macos/keepsake-*.pkg", t)
        self.assertIn("keepsake-[0-9]*.pkg", t)
        self.assertIn("gh release upload", t)
        self.assertIn("startsWith(github.ref, 'refs/tags/v')", t)
        self.assertIn("contents: write", t)

    def test_windows_build_pins_downloads(self):
        t = self.read("installer/windows/build.ps1")
        import re
        self.assertRegex(t, r"\$PythonSha256 = '[0-9a-f]{64}'"); self.assertRegex(t, r"\$InnoSha256 = '[0-9a-f]{64}'")
        urls = re.findall(r"https://[^\s'\"]+", t)
        self.assertTrue(urls and all(u.startswith(("https://www.python.org/ftp/python/", "https://github.com/jrsoftware/"))
                                     for u in urls), urls)
        self.assertIn("Get-FileHash", t); self.assertIn("python3.exe", t)
        self.assertIn("Remove-Item (Join-Path $py 'python.exe')", t)  # only python3 goes on PATH

    def test_mac_postinstall_runs_user_steps_as_the_user(self):
        t = self.read("installer/macos/postinstall")
        self.assertIn("stat -f%Su /dev/console", t)
        self.assertIn('launchctl asuser "$uid" /usr/bin/sudo -u "$user" -H', t)
        self.assertIn("COMMAND_LINE_INSTALL", t); self.assertIn("xcode-select -p", t)
        for line in t.splitlines():  # every command that touches HOME goes through as_user
            if "$home" in line and not line.lstrip().startswith(("#", "home=", "report=", "later=")):
                self.assertIn("as_user", line, line)
        self.assertTrue(os.access(HERE / "installer/macos/postinstall", os.X_OK))
        r = subprocess.run(["sh", "-n", str(HERE / "installer/macos/postinstall")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_mac_postinstall_ends_quickly(self):  # review B4c I2: Installer kills a script after 600 s
        t = self.read("installer/macos/postinstall")
        self.assertNotIn("dialog() {", t)  # the old foreground OK dialogs (up to 900 s each) are gone
        self.assertIn("--budget", t); self.assertIn("--later", t)
        self.assertRegex(t, r'as_user /usr/bin/nohup "\$py" -I "\$SRC/minstall.py" finish .*&\n')
        for line in t.splitlines():  # every dialog the script shows runs in the background
            if "osascript" in line and not line.lstrip().startswith("#"):
                self.assertTrue(line.rstrip().endswith("&") or line.rstrip().endswith("\\"), line)
        import re
        budget = int(re.search(r"--budget (\d+)", t).group(1))
        self.assertLessEqual(budget, 450)

    def test_mac_pkg_identifier_is_reverse_dns_everywhere(self):  # review B4c minor (a placeholder domain)
        for rel in ("installer/macos/build.sh", "installer/macos/distribution.xml", "installer/macos/uninstall.sh",
                    ".github/workflows/installers.yml", "README.md"):
            t = self.read(rel)
            self.assertIn("io.github.keepsake.pkg", t, rel)
            self.assertNotRegex(t, r"(?<![\w.])keepsake\.pkg\b", rel)

    def test_mac_pkg_layout(self):
        t = self.read("installer/macos/build.sh")
        self.assertIn('--install-location "/Library/Application Support/keepsake"', t)
        self.assertIn("minstall.py\" payload", t)
        d = self.read("installer/macos/distribution.xml")
        self.assertIn('<license file="LICENSE.txt"', d); self.assertIn("@VERSION@", d)

    def test_workflow_uses_hosted_runners_only_in_a_public_repo(self):
        t = self.read(".github/workflows/installers.yml")
        self.assertIn("runs-on: windows-latest", t); self.assertIn("runs-on: macos-latest", t)
        self.assertIn("runs-on: ubuntu-24.04", t)
        self.assertEqual(t.count("if: ${{ !github.event.repository.private }}"), 3)  # windows, macos, linux
        self.assertEqual(t.count("persist-credentials: false"), t.count("uses: actions/checkout@"))
        self.assertIn("permissions:\n  contents: read", t)
        self.assertNotIn("secrets.", t)
        import re  # review B4c minor: every action pinned by commit SHA, with the tag it was taken from
        uses = re.findall(r"uses: (\S+)(.*)", t)
        self.assertTrue(uses)
        for ref, rest in uses:
            self.assertRegex(ref, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", ref)
            self.assertRegex(rest, r"# v\d+\.\d+\.\d+", ref)

    def test_mac_pkg_ships_the_app(self):  # desktop app T9: a second component at /Applications
        t = self.read("installer/macos/build.sh")
        for s in ("rustup target add aarch64-apple-darwin x86_64-apple-darwin", "npm ci",
                  "npx tauri build --target universal-apple-darwin --bundles app", "keepsake-app-component.pkg",
                  "--identifier io.github.keepsake.app.pkg", '--install-location "/Applications"',
                  "BundleIsRelocatable", '"mainBinaryName": "keepsake"'):
            self.assertIn(s, t)
        d = self.read("installer/macos/distribution.xml")
        self.assertIn(">keepsake-app-component.pkg</pkg-ref>", d); self.assertIn(">keepsake-component.pkg</pkg-ref>", d)
        # the app is installed first: the plugin's postinstall opens it once
        self.assertLess(d.index('<line choice="io.github.keepsake.app.pkg"/>'), d.index('<line choice="io.github.keepsake.pkg"/>'))
        p = self.read("installer/macos/postinstall")
        self.assertRegex(p, r'if \[ -n "\$gui" \] .*\n\s+as_user /usr/bin/open -g -a "\$APPBUNDLE" --args --hidden')
        u = self.read("installer/macos/uninstall.sh")
        self.assertIn('"$APPBUNDLE/Contents/MacOS/keepsake" --disable-autostart', u)
        self.assertIn("Library/LaunchAgents/keepsake.plist", u)
        self.assertIn('\\"$APPBUNDLE\\" && sudo pkgutil', u)
        self.assertIn("pkgutil --forget io.github.keepsake.app.pkg", u)

    def test_windows_installer_ships_the_app(self):  # desktop app T9
        b = self.read("installer/windows/build.ps1")
        self.assertIn("npx tauri build --no-bundle", b); self.assertIn("'keepsake.exe'", b)
        self.assertIn("mainBinaryName", b)
        t = self.read("installer/windows/keepsake.iss")
        self.assertIn('Source: "{#BuildDir}\\app\\*"; DestDir: "{app}\\app"', t)
        self.assertRegex(t, r'\[Icons\]\nName: "\{autoprograms\}\\keepsake"; Filename: "\{app\}\\app\\keepsake.exe"')
        self.assertRegex(t, r'\[Run\]\nFilename: "\{app\}\\app\\keepsake.exe"; Parameters: "--hidden"; .*Flags: nowait postinstall skipifsilent')
        run = t[t.index("[UninstallRun]"):]
        self.assertLess(run.index("--disable-autostart"), run.index("Stop-Process"))
        # Microsoft's documented WebView2 Runtime keys (pv); a missing runtime adds a report line, never blocks
        self.assertIn("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", t)
        self.assertIn("HKLM32", t); self.assertIn("HKCU", t); self.assertIn("'0.0.0.0'", t)
        self.assertNotRegex(t, r"(?i)webview2[^\n]*Abort")

    def test_linux_deb_config(self):  # desktop app T9 (owner Q3: .deb only)
        c = json.loads(self.read("app/src-tauri/tauri.conf.json"))
        deb = c["bundle"]["linux"]["deb"]
        self.assertEqual(deb["depends"], ["python3"])
        self.assertEqual(deb["files"], {"/usr/share/polkit-1/actions/io.github.keepsake.app.policy":
                                        "polkit/io.github.keepsake.app.policy"})
        self.assertNotIn("appimage", c["bundle"]["linux"])
        pol = self.read("app/src-tauri/polkit/io.github.keepsake.app.policy")
        self.assertIn('<action id="io.github.keepsake.app.approve">', pol)
        self.assertIn('POLKIT_ACTION: &str = "io.github.keepsake.app.approve"', self.read("app/src-tauri/src/gate/mod.rs"))
        res = c["bundle"]["resources"]  # the fonts' licence and the NOTICE travel inside the app
        self.assertEqual(set(res), {"../src/fonts/OFL.txt", "../../NOTICE", "../../LICENSE"})
        for src in res:
            self.assertTrue((HERE / "app/src-tauri" / src).resolve().is_file(), src)
        b = self.read("installer/linux/build.sh")
        self.assertIn("--bundles deb", b); self.assertIn('"mainBinaryName": "keepsake"', b)
        r = self.read("installer/linux/README.md")
        for s in ("claude plugin install keepsake@keepsake", "sudo apt install ./keepsake_", "polkit", "--disable-autostart"):
            self.assertIn(s, r)

    def test_installer_workflow_smoke_tests_the_app_everywhere(self):  # desktop app T9
        t = self.read(".github/workflows/installers.yml")
        self.assertIn("keepsake.app/Contents/MacOS/keepsake", t)
        self.assertIn('/Applications/keepsake.app/Contents/MacOS/keepsake" --self-test', t)
        self.assertIn('Test-Path "$app\\app\\keepsake.exe"', t)
        self.assertIn("sudo apt-get install -y ./build/linux/keepsake_", t)
        self.assertIn("xvfb-run -a keepsake --self-test", t)
        self.assertIn("installed_plugins.json", t)
        self.assertIn("/usr/share/polkit-1/actions/io.github.keepsake.app.policy", t)
        self.assertEqual(t.count("installer/check_self_test.py") + t.count("installer\\check_self_test.py"), 3)
        self.assertIn('dist/keepsake_${v}_amd64.deb', t)
        self.assertIn("needs: [windows, macos, linux]", t)

    def test_self_test_checker(self):  # installer/check_self_test.py, what every installer job runs on the output
        sys.path.insert(0, str(HERE / "installer"))
        import check_self_test as c
        ok = '{"keepsake":"0.2.1","contract":1,"counts":{"rules":0,"changed":0,"inbox":0,"notes":0}}\n'
        self.assertEqual(c.problems("noise\n" + ok, "0.2.1"), [])
        for text, want in ((ok, "want '9.9.9'"), (ok.replace('"contract":1', '"contract":2'), "contract 2"),
                           (ok.replace('"contract":1', '"contract":true'), "contract True"),
                           ('{"error":{"code":"not_found_keepsake"}}', "could not ask"), ("", "printed nothing"),
                           ("hello", "not JSON"), ('{"keepsake":"9.9.9","contract":1}', "counts")):
            with self.subTest(want=want):
                got = "; ".join(c.problems(text, "9.9.9" if want != "contract 2" and want != "contract True" else "0.2.1"))
                self.assertIn(want, got)
        r = subprocess.run([sys.executable, "-I", str(HERE / "installer/check_self_test.py"), "0.2.1"], input=ok.encode(),
                           capture_output=True)
        self.assertEqual(r.returncode, 0, r.stdout)
        r = subprocess.run([sys.executable, "-I", str(HERE / "installer/check_self_test.py"), "0.2.2"], input=ok.encode(),
                           capture_output=True)
        self.assertEqual(r.returncode, 1, r.stdout)

    def test_readme_explains_the_wizards(self):
        t = self.read("README.md")
        for s in ("Install with the wizard", "More info", "Run anyway", "Open", "keepsake-setup-", ".pkg",
                  "uninstall.sh", "Add or remove programs"):
            self.assertIn(s, t)


FAKE_MINSTALL = """import os, sys
with open({pids!r}, "a") as f:
    f.write(str(os.getpid()) + "\\n")
with open({log!r}, "a") as f:
    f.write("minstall " + " ".join(sys.argv[1:]) + "\\n")
sys.exit(0 if sys.argv[1] == "check" else int(os.environ.get("FAKE_SETUP_RC", "0")))
"""


@unittest.skipIf(os.name == "nt", "the .pkg postinstall is a POSIX sh script")
class TestMacPostinstall(unittest.TestCase):
    """installer/macos/postinstall run for real with sh (re-review B4 minor 2). Only what needs root or a Mac is
    swapped, in a temp copy: the console user (a file), `id -u`, `as_user` (logs, then runs the command as this user
    with HOME = a temp folder), the install folder (temp) and the Python candidates (one shim for this Python); the
    payload's minstall.py is a fake that logs its arguments. Installer passes $1 package, $2 location, $3 volume."""
    def setUp(self):
        self.tmp = tmpdir(self)
        self.addCleanup(self.cleanup)
        self.home = self.tmp / "home"; self.home.mkdir()
        self.app = self.tmp / "app"; (self.app / "plugin").mkdir(parents=True)
        self.log = self.tmp / "calls.log"
        (self.app / "plugin/minstall.py").write_bytes(FAKE_MINSTALL.format(log=str(self.log),
                                                                          pids=str(self.tmp / "pids")).encode())
        self.py = self.tmp / "py"
        self.py.write_bytes(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'.encode()); self.py.chmod(0o755)
        self.console = self.tmp / "console"
        t = (HERE / "installer/macos/postinstall").read_text(encoding="utf-8")
        import re
        for old, new in (('APP="/Library/Application Support/keepsake"', f'APP="{self.app}"'),
                         ("/usr/bin/stat -f%Su /dev/console", f'/bin/cat "{self.console}"'),
                         ('/usr/bin/id -u "$user"', "echo 501"),
                         ('APPBUNDLE="/Applications/keepsake.app"', f'APPBUNDLE="{self.tmp}/keepsake.app"'),
                         ("as_user /usr/bin/open ", "as_user /bin/echo open "),
                         ('as_user() { /bin/launchctl asuser "$uid" /usr/bin/sudo -u "$user" -H "$@"; }',
                          f'as_user() {{ echo "as_user $uid $user: $*" >> "{self.log}"; "$@"; }}')):
            self.assertEqual(t.count(old), 1, old)
            t = t.replace(old, new)
        t, n = re.subn(r"for c in /opt/homebrew/bin/python3 [^;]*; do", f'for c in "{self.py}"; do', t)
        self.assertEqual(n, 1)
        self.script = self.tmp / "postinstall"; self.script.write_bytes(t.encode())

    def cleanup(self):
        """The detached `finish` stub ends at once; wait for it, kill one still running (only if it is this test's
        fake, checked by its command line), then remove the temp folder (review M5)."""
        import signal, time as _t
        pids = self.tmp / "pids"
        started = [int(x) for x in pids.read_text(encoding="utf-8").split()] if pids.exists() else []
        end = _t.monotonic() + 10
        for pid in started:
            while True:
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
                if _t.monotonic() >= end:
                    cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8").stdout
                    if str(self.app) in cmd:
                        os.kill(pid, signal.SIGKILL)
                    break
                _t.sleep(0.05)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_pkg(self, console="layla", target="/", **env):
        self.console.write_bytes((console + "\n").encode())
        e = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.home), "USERPROFILE": str(self.home), **env}
        r = subprocess.run(["sh", str(self.script), "/tmp/keepsake.pkg", str(self.app), target, "/"],
                           capture_output=True, text=True, timeout=60, env=e, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def calls(self, wait_for=None):
        import time as _t
        end = _t.monotonic() + 20  # the detached finish job
        while wait_for and _t.monotonic() < end and wait_for not in (self.log.read_text(encoding="utf-8") if self.log.exists() else ""):
            _t.sleep(0.1)
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def assert_skipped(self, out, *words):
        self.assertEqual(self.calls(), [])  # nothing ran as anyone
        self.assertIn("setup skipped", out)
        self.assertIn(f'python3 -I "{self.app}/plugin/minstall.py" setup --source "{self.app}/plugin" --gui', out)
        for w in words:
            self.assertIn(w, out)
        self.assertFalse((self.home / "Library").exists())

    def test_another_volume_skips_setup(self):
        self.assert_skipped(self.run_pkg(target="/Volumes/Spare"), "/Volumes/Spare")

    def test_sudo_by_another_account_skips_setup(self):
        self.assert_skipped(self.run_pkg(COMMAND_LINE_INSTALL="1", SUDO_USER="admin"), "admin", "layla")

    def test_command_line_install_without_sudo_user_runs_the_console_users_setup(self):
        """Review I1: Installer may not pass SUDO_USER on to the script, so an empty one is not evidence of another
        account: `sudo installer` by the console user must still get their setup (as master did), without dialogs."""
        self.run_pkg(COMMAND_LINE_INSTALL="1")
        setup = [c for c in self.calls(wait_for="minstall finish") if c.startswith("minstall setup")]
        self.assertEqual(len(setup), 1); self.assertNotIn("--gui", setup[0])

    def test_no_console_user_skips_setup(self):
        for who in ("root", "loginwindow", ""):
            out = self.run_pkg(console=who)
            self.assertEqual(self.calls(), []); self.assertIn("no user is logged in", out)

    def test_console_user_gets_setup_with_dialogs_then_the_detached_finish(self):
        out = self.run_pkg()
        rep, later = self.home / "Library/Logs/keepsake-install.log", self.home / "Library/Logs/keepsake-install.later"
        src = f"{self.app}/plugin"
        calls = self.calls(wait_for="minstall finish")
        self.assertIn(f"minstall setup --source {src} --gui --report {rep} --later {later} --budget 420", calls)
        self.assertIn(f"minstall finish --later {later} --report {rep} --gui", calls)
        self.assertTrue(all(c.startswith(("as_user 501 layla: ", "minstall ")) for c in calls), calls)
        self.assertTrue((self.home / "Library/Logs").is_dir())
        self.assertIn("running setup as layla", out)

    def test_the_app_is_opened_once_hidden_only_with_dialogs(self):  # desktop app T9
        exe = self.tmp / "keepsake.app/Contents/MacOS/keepsake"
        exe.parent.mkdir(parents=True); exe.write_bytes(b"#!/bin/sh\n"); exe.chmod(0o755)
        self.run_pkg()
        opened = [c for c in self.calls(wait_for="minstall finish") if " open " in c]
        self.assertEqual(opened, [f"as_user 501 layla: /bin/echo open -g -a {self.tmp}/keepsake.app --args --hidden"])
        self.log.unlink()
        self.run_pkg(COMMAND_LINE_INSTALL="1")  # a command-line install opens nothing
        self.assertEqual([c for c in self.calls(wait_for="minstall finish") if " open " in c], [])

    def test_sudo_by_the_console_user_runs_setup_without_dialogs(self):
        self.run_pkg(COMMAND_LINE_INSTALL="1", SUDO_USER="layla")
        calls = self.calls(wait_for="minstall finish")
        setup = [c for c in calls if c.startswith("minstall setup")]
        self.assertEqual(len(setup), 1); self.assertNotIn("--gui", setup[0]); self.assertIn("--budget 420", setup[0])

    def test_cleanup_leaves_no_folder_and_no_finish_job(self):  # review M5: the detached stub must not outlive a test
        self.run_pkg()
        self.calls(wait_for="minstall finish")
        tmp, pids = self.tmp, self.tmp / "pids"
        self.assertTrue(pids.exists())
        started = [int(x) for x in pids.read_text(encoding="utf-8").split()]
        self.doCleanups()
        self.assertFalse(tmp.exists())
        for pid in started:
            try:
                os.kill(pid, 0); alive = True
            except OSError:
                alive = False
            self.assertFalse(alive, pid)

    def test_watchdog_ends_the_process_with_exit_3_and_the_command(self):  # minor 2: it really fires
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import minstall; "
                "minstall._watchdog(0.5, minstall.Report(sys.argv[2])); time.sleep(30); print('not stopped')")
        import time as _t
        rep = self.tmp / "report.log"
        t0 = _t.monotonic()
        r = subprocess.run([sys.executable, "-I", "-c", code, str(HERE), str(rep)], capture_output=True, text=True,
                           timeout=60, encoding="utf-8")
        self.assertLess(_t.monotonic() - t0, 15)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        for said in (rep.read_text(encoding="utf-8"), r.stdout):  # the install log, and stdout even when it is a pipe
            self.assertIn("Setup stopped after 0.5 s", said); self.assertNotIn("not stopped", said)
            self.assertIn(minstall.setup_command(), said)


if __name__ == "__main__":
    unittest.main()
