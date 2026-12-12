"""Tests for the keepsake plugin packaging (Phase B4 a/b): data dir resolution, hook entry hardening, plugin files,
`mind init`, `mind init --adopt-plugin` and `mind uninstall`. HOME is always faked; the real settings and data are
never read or written."""
import atexit, contextlib, io, json, os, re, shlex, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
os.environ["MIND_STATE_DIR"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["MIND_STATE_DIR"], True)  # never the real state
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_mind import tmpdir  # noqa: E402
import mconfig, mind

ENV_KEYS = ("MIND_CONFIG", "MIND_DATA_DIR", "MIND_STATE_DIR", "HOME", "USERPROFILE", "CLAUDE_PLUGIN_DATA", "CLAUDECODE")


class FakeHome(unittest.TestCase):
    """A temp HOME with no mind env: what a stranger's machine looks like."""
    def setUp(self):
        self.tmp = tmpdir(self)
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.saved = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ("MIND_CONFIG", "MIND_DATA_DIR", "CLAUDE_PLUGIN_DATA", "CLAUDECODE"):
            os.environ.pop(k, None)
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(self.home)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def legacy(self, marker="config.json", content="{}"):
        d = self.home / ".claude/mind"
        d.mkdir(parents=True, exist_ok=True)
        (d / marker).write_bytes(content.encode())
        return d


class TestDataDir(FakeHome):
    def test_new_install_uses_keepsake_dir(self):
        self.assertEqual(mconfig.data_dir(), self.home / ".claude/keepsake")
        self.assertEqual(mconfig.config_path(), self.home / ".claude/keepsake/config.json")
        os.environ.pop("MIND_STATE_DIR")
        try:
            self.assertEqual(mconfig.state_dir(), self.home / ".claude/keepsake/state")
        finally:
            os.environ["MIND_STATE_DIR"] = self.saved["MIND_STATE_DIR"]

    def test_legacy_dir_with_config_is_kept(self):
        d = self.legacy("config.json", json.dumps({"user_name": "Omar"}))
        self.assertEqual(mconfig.data_dir(), d)
        self.assertEqual(mconfig.config_path(), d / "config.json")
        self.assertEqual(mconfig.user_name(), "Omar")

    def test_legacy_dir_with_index_only_is_kept(self):
        d = self.legacy("index.db", "")
        self.assertEqual(mconfig.data_dir(), d)

    def test_legacy_code_folder_without_data_is_not_a_data_dir(self):
        d = self.home / ".claude/mind"; d.mkdir()
        (d / "mind.py").write_bytes("".encode())  # a clone of the code, no data yet
        self.assertEqual(mconfig.data_dir(), self.home / ".claude/keepsake")

    def test_env_beats_legacy(self):
        self.legacy()
        os.environ["MIND_DATA_DIR"] = str(self.tmp / "custom")
        self.assertEqual(mconfig.data_dir(), self.tmp / "custom")
        self.assertEqual(mconfig.config_path(), self.tmp / "custom/config.json")

    def test_plugin_data_dir_is_never_used(self):  # it is deleted when the plugin is uninstalled
        os.environ["CLAUDE_PLUGIN_DATA"] = str(self.tmp / "plugin-data")
        self.assertEqual(mconfig.data_dir(), self.home / ".claude/keepsake")
        self.legacy()
        self.assertEqual(mconfig.data_dir(), self.home / ".claude/mind")

    def test_new_install_gets_generic_defaults(self):
        s = mconfig.settings()
        self.assertEqual((s["user_name"], s["project_roots"], s["vault"], s["journal"], s["backup"], s["example_project"]),
                         ("the user", [], None, None, None, "my-app"))
        cfg = mind.load_config()
        self.assertEqual((cfg.vault, cfg.remember, cfg.backup, cfg.roots), (None, None, None, []))
        self.assertEqual(cfg.data_dir, self.home / ".claude/keepsake")

    def test_legacy_install_values_come_from_its_config(self):
        self.legacy()  # an empty config: generic defaults, only the data dir is kept
        s = mconfig.settings()
        self.assertEqual((s["user_name"], s["vault"]), ("the user", None))
        self.assertEqual(s["data_dir"], self.home / ".claude/mind")
        self.legacy(content=json.dumps({"user_name": "Nadia", "vault": "~/Nadia's Vault"}))
        s = mconfig.settings()
        self.assertEqual((s["user_name"], s["vault"]), ("Nadia", self.home / "Nadia's Vault"))

    def test_explicit_env_gets_generic_defaults(self):  # a stranger with MIND_DATA_DIR gets no owner vault or backup
        for k, v in (("MIND_CONFIG", str(self.tmp / "missing.json")), ("MIND_DATA_DIR", str(self.tmp / "d"))):
            os.environ[k] = v
            s = mconfig.settings()
            self.assertEqual((s["user_name"], s["vault"], s["journal"], s["backup"], s["project_roots"]),
                             ("the user", None, None, None, []), k)
            os.environ.pop(k)

    def test_config_show_names_the_rule(self):
        self.assertEqual(mconfig.show()["sources"]["data_dir"], "default (new install: ~/.claude/keepsake)")
        self.legacy()
        self.assertEqual(mconfig.show()["sources"]["data_dir"], "default (existing ~/.claude/mind data)")


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    if os.name != "nt":  # an exited process its parent has not reaped yet (a zombie) is not running (B12 review M4)
        try:
            st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=5, encoding="utf-8").stdout
        except (OSError, subprocess.SubprocessError):
            return True
        return not st.strip().startswith("Z") and bool(st.strip())
    return True


def run_hook(args, stdin="", env=None, script="mind.py"):
    return subprocess.run([sys.executable, "-I", str(HERE / script), *args], input=stdin, capture_output=True,
                          text=True, timeout=60, env=env, encoding="utf-8")


class TestHookEntry(FakeHome):
    """Plugin hook commands are plain `python3 -I "${CLAUDE_PLUGIN_ROOT}/mind.py" <mode>`: no `2>>` and no `|| true`
    (PowerShell 5.1 has neither), so the script itself sends stderr to <state>/hooks.err and always exits 0."""
    def env(self):
        state = self.tmp / "state"
        return {**os.environ, "MIND_DATA_DIR": str(self.tmp / "data"), "MIND_STATE_DIR": str(state)}, state

    def test_bad_arguments_exit_0_and_stderr_goes_to_hooks_err(self):
        env, state = self.env()
        r = run_hook(["capture", "--hook", "--no-such-flag"], env=env)
        self.assertEqual((r.returncode, r.stderr, r.stdout), (0, "", ""))
        self.assertIn("usage", (state / "hooks.err").read_text(encoding="utf-8"))

    def test_every_hook_mode_exits_0_quietly_on_odd_input(self):
        env, state = self.env()
        for args in (["sync", "--hook"], ["recall", "--hook"], ["capture", "--hook"], ["subagent-start"],
                     ["agent-prompt"]):
            for stdin in ("", "not json", "[]", '{"prompt": 3, "session_id": []}'):
                r = run_hook(args, stdin, env=env)
                self.assertEqual((r.returncode, r.stderr), (0, ""), (args, stdin))

    def test_a_crash_is_logged_not_raised(self):
        env, state = self.env()
        (self.tmp / "data").mkdir()
        env["MIND_CONFIG"] = str(self.tmp / "data")  # a folder, not a file: every read fails
        r = run_hook(["recall", "--hook"], '{"prompt": "how do we deploy the app to the server", "session_id": "s"}', env=env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    @unittest.skipIf(os.name == "nt", "the fake claude CLI is a POSIX shell script")
    def test_capture_hook_returns_fast(self):  # SessionEnd's shared budget is 1.5 s; plugin timeouts do not raise it
        """The real path: capture on, a transcript with typed words, so the hook spawns the detached job. The only
        `claude` on PATH is a fake that records its call, so no real `claude -p` ever runs."""
        env, state = self.env()
        tp = self.tmp / "t.jsonl"
        tp.write_bytes("".join(json.dumps({"type": "user", "message": {"role": "user", "content": t}}) + "\n" for t in
                              ("from now on always keep replies short and plain please",
                               "and never push to main without asking me first")).encode())  # MIN_USER_TURNS
        payload = json.dumps({"transcript_path": str(tp), "session_id": "s1", "cwd": str(self.tmp)})
        env["MIND_CONFIG"] = str(self.tmp / "cfg.json")
        (self.tmp / "cfg.json").write_bytes('{"capture": true}'.encode())
        fake = self.tmp / "fakebin"; fake.mkdir()
        marker = self.tmp / "claude-called"
        # it answers slowly (after the marker), as a loaded machine does: the job is still running when the marker shows
        (fake / "claude").write_bytes(f"#!/bin/sh\necho $PPID > '{marker}.pid'\necho \"$@\" > '{marker}'\nsleep 0.5\nexit 1\n".encode())
        os.chmod(fake / "claude", 0o755)
        env["PATH"] = f"{fake}{os.pathsep}/usr/bin{os.pathsep}/bin"
        t0 = time.monotonic()
        r = run_hook(["capture", "--hook"], payload, env=env)
        elapsed = time.monotonic() - t0
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertLess(elapsed, 1.0)
        deadline = time.monotonic() + 30  # the detached job really ran, and reached only the fake claude
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(marker.exists(), "the detached capture job never ran")
        self.assertIn("-p", marker.read_text(encoding="utf-8").split())
        # B12: the job outlived the test and wrote into its deleted temp folder (~1 run in 15): wait for it, bounded
        job = int(Path(f"{marker}.pid").read_text(encoding="utf-8"))  # the fake claude's parent: the detached `mind capture` job
        self.wait_for_capture_job(state / "capture" / "capture-state.json", "s1", job)
        self.assertFalse(alive(job), "the detached capture job is still running when the test ends")

    def wait_for_capture_job(self, state_file, sid, pid, limit=30):
        """Bounded wait for the detached capture job to finish: its state file records the failed call, its session
        lock is free again, and the process is gone. Past `limit` seconds the test goes on (and the assert above it
        fails) rather than hanging."""
        import mplatform
        end = time.monotonic() + limit
        def recorded():
            try:
                return json.loads(state_file.read_text(encoding="utf-8")).get(sid, {}).get("fails", 0) >= 1
            except (OSError, ValueError, AttributeError):
                return False
        while time.monotonic() < end and not recorded():
            time.sleep(0.05)
        lock = state_file.with_name(f"{state_file.name}.{sid}.lock")
        if lock.exists():
            with mplatform.lock(lock, timeout=max(end - time.monotonic(), 0)):
                pass  # released by the job (held or not, the wait is over)
        while time.monotonic() < end and alive(pid):
            time.sleep(0.05)

    @unittest.skipIf(os.name == "nt", "ps and zombies are POSIX")
    def test_a_zombie_counts_as_gone(self):  # B12 review M4: an exited, not yet reaped process is not running
        child = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
        self.addCleanup(child.wait)
        end = time.monotonic() + 10
        while time.monotonic() < end and alive(child.pid):
            time.sleep(0.05)
        self.assertFalse(alive(child.pid))
        self.assertIsNone(child.returncode)  # never reaped: it is a zombie, which os.kill(pid, 0) still finds

    def test_cli_modes_still_report_errors(self):  # only hook modes are silenced
        env, _ = self.env()
        r = run_hook(["no-such-command"], env=env)
        self.assertNotEqual(r.returncode, 0); self.assertIn("usage", r.stderr)


M = "mind"
class TestGuardPowerShell(unittest.TestCase):
    """The guard's matcher is Bash|PowerShell: on Windows without Git Bash the tool is PowerShell, whose input is the
    same tool_input.command."""
    DENY = [f"{M} inbox accept 1", f"python {M}.py inbox reject 2", f"& python3 C:\\Users\\x\\keepsake\\{M}.py forget x",
            f'& "C:\\Program Files\\keepsake\\{M}.py" decide 3', f"& py -3 C:\\k\\{M}.py inbox accept 1",
            f"{M}.cmd forget x", f'& "$env:USERPROFILE\\.claude\\plugins\\keepsake\\bin\\{M}.cmd" decide 3',
            f"C:\\k\\bin\\{M}.cmd inbox reject 1", f"{M}.bat decide 2", f".\\{M}.ps1 forget x",
            f"python.exe {M}.py forget x", f"iex '{M} decide 3'", f'Invoke-Expression "{M} forget x"',
            f"{M} de`cide 3", f"{M} inbox ac`cept 1", f"Get-Content p.json | python {M}.py recall --hook",
            f'powershell -Command "{M}.cmd decide 3"', f"pwsh -c '{M} forget x'", f"cmd /c {M}.cmd decide 3",
            f"Write-Host hi; {M} forget x"]
    ALLOW = [f"{M} inbox", f"{M}.cmd inbox", f"{M}.cmd status", f"Select-String -Pattern '{M} forget' README.md",
             f'git commit -m "docs: {M} decide on Windows"', f"Write-Output '{M} decide 3'", f"{M} recall hygrolog",
             f"& python3 C:\\k\\{M}.py status", "Get-ChildItem C:\\mind"]

    def test_powershell_forms(self):
        import guard as g
        for cmd in self.DENY:
            self.assertTrue(g.denied(g.command(json.dumps({"tool_name": "PowerShell", "tool_input": {"command": cmd}}))), cmd)
        for cmd in self.ALLOW:
            self.assertFalse(g.denied(g.command(json.dumps({"tool_name": "PowerShell", "tool_input": {"command": cmd}}))), cmd)

    def test_guard_never_exits_nonzero(self):
        for raw in ("", "x", json.dumps({"tool_input": {"command": f"{M} forget x"}}), "{" * 5000):
            r = run_hook([], raw, script="guard.py")
            self.assertEqual((r.returncode, r.stderr), (0, ""), raw[:40])


def cp1252_stdin(data):
    """A hook's stdin as Windows gives it below Python 3.15: a real pipe behind an ANSI-code-page text wrapper."""
    r, w = os.pipe()
    os.write(w, data.encode("utf-8")); os.close(w)
    return io.TextIOWrapper(open(r, "rb"), encoding="cp1252")


class TestWindowsCodePage(unittest.TestCase):
    """On Windows, text-mode stdin/stdout in a pipe use the ANSI code page and -I ignores PYTHONUTF8: hooks must
    read and write UTF-8 bytes themselves."""
    ARABIC = "\u0645\u0644\u0641"  # bytes D9 85 D9 84 D9 81: 0x81 is undefined in cp1252

    def setUp(self):
        self.saved = sys.stdin, sys.stdout, sys.stderr
        self.out = io.BytesIO()
        sys.stdout = io.TextIOWrapper(self.out, encoding="cp1252", newline="\r\n")  # as Windows: "\n" -> "\r\n"
        self.env = mock.patch.dict(os.environ, {})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        sys.stdin, sys.stdout, sys.stderr = self.saved

    def test_guard_denies_and_names_an_arabic_user(self):
        import guard
        cfg = tmpdir(self) / "config.json"
        cfg.write_bytes(json.dumps({"user_name": "\u0633\u0645\u064a\u0631"}).encode())
        os.environ["MIND_CONFIG"] = str(cfg)
        sys.stdin = cp1252_stdin(json.dumps({"tool_input": {"command": f"mind forget x # {self.ARABIC}"}},
                                            ensure_ascii=False))
        guard.main()
        sys.stdout.flush()
        out = json.loads(self.out.getvalue().decode("utf-8"))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("\u0633\u0645\u064a\u0631", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_hook_stdin_is_read_as_utf8(self):
        sys.stdin = cp1252_stdin(json.dumps({"prompt": f"{self.ARABIC} deploy", "session_id": "s"}, ensure_ascii=False))
        self.assertEqual(mind._stdin_json()["prompt"], f"{self.ARABIC} deploy")

    def test_hook_output_is_utf8(self):
        def fake_main(argv=None):
            print(f"session note {self.ARABIC}")
        with mock.patch.object(mind, "_hook_stderr", lambda: None), mock.patch.object(mind, "main", fake_main):
            with self.assertRaises(SystemExit) as cm:
                mind.hook_main()
        self.assertEqual(cm.exception.code, 0)
        sys.stdout.flush()
        self.assertEqual(self.out.getvalue().decode("utf-8"), f"session note {self.ARABIC}\n")  # LF, as on POSIX

    def test_cli_output_is_utf8(self):  # `mind recall ... | ...`, the tests' own pipes: Arabic must not raise
        def fake_main(argv=None):
            print(f"note {self.ARABIC}")
        with mock.patch.object(mind, "main", fake_main):
            mind.cli([])
        sys.stdout.flush()
        self.assertEqual(self.out.getvalue().decode("utf-8").replace("\r\n", "\n"), f"note {self.ARABIC}\n")


HOOKS = {  # event -> [(matcher or None, mode args or "guard", timeout seconds)]: exactly the owner's live hooks
    "PreToolUse": [("Agent", ["agent-prompt"], 5), ("Bash|PowerShell", "guard", 5),
                   ("Write|Edit|MultiEdit|NotebookEdit", "guard", 5)],  # B6c: the approval ledger files
    "SessionStart": [(None, ["sync", "--hook"], 10)],
    "PreCompact": [(None, ["capture", "--hook"], 10)],
    "UserPromptSubmit": [(None, ["recall", "--hook"], 60)],  # plugin default is 30 s; the typed decision path needs more
    "SessionEnd": [(None, ["capture", "--hook"], 5)],
    "SubagentStart": [(None, ["subagent-start"], 5)],
    "PostToolUse": [("Read|Bash", "miss", 5)],  # B18: a memory note Claude opened by hand that recall had not shown
}


class TestPluginFiles(unittest.TestCase):
    def load(self, rel):
        return json.loads((HERE / rel).read_text(encoding="utf-8"))

    def test_payload_has_mapp(self):  # B27: `mind app` runs from the installed plugin
        import minstall
        root = tmpdir(self) / "plugin"
        minstall.build_payload(HERE, root)
        self.assertEqual((root / "mapp.py").read_bytes(), (HERE / "mapp.py").read_bytes())
        self.assertFalse((root / "test_app.py").exists())

    def test_manifest(self):
        m = self.load(".claude-plugin/plugin.json")
        self.assertEqual((m["name"], m["license"], m["author"]),
                         ("keepsake", "Apache-2.0", {"name": "keepsake contributors"}))
        # no version pin: with one, `claude plugin update` ignores new commits from a git source; the release
        # version lives in VERSION (installers read it)
        self.assertNotIn("version", m)
        self.assertRegex((HERE / "VERSION").read_text(encoding="utf-8").strip(), r"^\d+\.\d+\.\d+$")
        self.assertTrue(m["description"]); self.assertIsInstance(m["keywords"], list)
        self.assertNotIn("hooks", m)  # hooks/hooks.json is loaded by convention; naming it again loads it twice

    def test_marketplace(self):
        m = self.load(".claude-plugin/marketplace.json")
        self.assertEqual(m["name"], "keepsake"); self.assertTrue(m["owner"]["name"])
        self.assertEqual([(p["name"], p["source"]) for p in m["plugins"]], [("keepsake", "./")])

    def test_hooks_cover_exactly_the_live_hooks(self):
        h = self.load("hooks/hooks.json")
        self.assertTrue(h["description"])
        self.assertEqual(set(h["hooks"]), set(HOOKS))
        for event, want in HOOKS.items():
            groups = h["hooks"][event]
            self.assertEqual(len(groups), len(want), event)
            for g, (matcher, mode, timeout) in zip(groups, want):
                self.assertEqual(g.get("matcher"), matcher, event)
                self.assertEqual(len(g["hooks"]), 1, event)
                hk = g["hooks"][0]
                self.assertEqual((hk["type"], hk["timeout"]), ("command", timeout), event)
                cmd = hk["command"]
                self.assertNotIn("2>", cmd); self.assertNotIn("||", cmd); self.assertNotIn("~", cmd)
                argv = shlex.split(cmd.replace("${CLAUDE_PLUGIN_ROOT}", HERE.as_posix()))  # shlex: no backslashes
                script = {"guard": "guard.py", "miss": "mmiss.py"}.get(mode, "mind.py") if isinstance(mode, str) else "mind.py"
                self.assertEqual(argv[:3], ["python3", "-I", (HERE / script).as_posix()], cmd)
                self.assertTrue(Path(argv[2]).is_file(), cmd)
                self.assertEqual(argv[3:], [] if isinstance(mode, str) else mode, cmd)
                self.assertIn('"${CLAUDE_PLUGIN_ROOT}/', cmd)  # quoted: the plugin path may contain spaces

    def test_manifest_mcp_server_starts_read_only(self):  # the owner's choice 2026-11-25: "1 Every session"
        # inline in plugin.json, not a root .mcp.json: Claude Code also reads a root .mcp.json as the PROJECT config of
        # whoever opens this repo, where ${CLAUDE_PLUGIN_ROOT} is unset (seen live: "Missing environment variables")
        self.assertFalse((HERE / ".mcp.json").exists())
        m = self.load(".claude-plugin/plugin.json")["mcpServers"]
        self.assertEqual(list(m), ["keepsake"])
        srv = m["keepsake"]
        self.assertEqual(srv, {"command": "python3", "args": ["-I", "${CLAUDE_PLUGIN_ROOT}/mind.py", "mcp"]})
        import minstall  # run what gets installed, not this checkout (review 2026-11-25 I2)
        root = tmpdir(self) / "plugin"
        minstall.build_payload(HERE, root)
        argv = [srv["command"]] + [a.replace("${CLAUDE_PLUGIN_ROOT}", str(root)) for a in srv["args"]]
        home = tmpdir(self)
        env = {k: v for k, v in os.environ.items() if not k.startswith("MIND_")}
        env.update(HOME=str(home), USERPROFILE=str(home))
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
                 "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        r = subprocess.run(argv, input="".join(json.dumps(x) + "\n" for x in msgs), capture_output=True,
                           text=True, env=env, timeout=30, cwd=str(home), encoding="utf-8")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        out = r.stdout
        replies = {r["id"]: r for r in map(json.loads, out.splitlines())}
        self.assertEqual(replies[1]["result"]["serverInfo"]["name"], "keepsake")
        self.assertEqual(replies[1]["result"]["serverInfo"]["version"], (HERE / "VERSION").read_text(encoding="utf-8").strip())
        names = sorted(t["name"] for t in replies[2]["result"]["tools"])
        self.assertEqual(names, ["brief", "conflicts", "graph_explain", "graph_path", "graph_report", "recall", "search",
                                 "timeline", "tools"])
        self.assertEqual(sorted(p.name for p in home.rglob("*")), [])  # read-only: a fresh HOME stays empty

    def test_every_hook_mode_is_a_hook_mode(self):  # so it gets the exit-0 + hooks.err treatment
        for want in HOOKS.values():
            for _, mode, _ in want:
                if not isinstance(mode, str):  # guard.py and mmiss.py exit 0 on their own (their own tests)
                    self.assertTrue(any(x in mode for x in mind.HOOK_MODES), mode)

    def test_code_parses_on_the_oldest_supported_python(self):  # Apple's /usr/bin/python3 is 3.9
        old = [p for p in ("/usr/bin/python3", "/usr/local/bin/python3.9", "/usr/bin/python3.9") if os.path.isfile(p)]
        old = [p for p in old if subprocess.run([p, "-I", "-c", "import sys; sys.exit(sys.version_info >= (3, 12))"],
                                                capture_output=True, timeout=30).returncode == 0]
        if not old:
            self.skipTest("no Python older than 3.12 here")
        files = [str(p) for p in sorted(HERE.glob("*.py")) if not p.name.startswith("test_")]
        code = "import ast, sys\nfor f in sys.argv[1:]:\n    ast.parse(open(f, encoding='utf-8').read(), f)"
        r = subprocess.run([old[0], "-I", "-c", code, *files], capture_output=True, text=True, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipIf(os.name == "nt", "bin/mind is the POSIX sh launcher; Windows runs bin/mind.cmd (tested below)")
    def test_bin_mind_posix(self):
        f = HERE / "bin/mind"
        self.assertTrue(os.access(f, os.X_OK))
        text = f.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/bin/sh\n")); self.assertNotIn("\r", text)
        self.assertIn("exec python3 -I", text)
        r = subprocess.run(["sh", str(f), "--help"], capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(r.returncode, 0); self.assertIn("usage: mind", r.stdout)
        cwd = str(tmpdir(self))  # works from any folder, and through a symlink to it
        link = Path(cwd) / "mind"; os.symlink(f, link)
        r = subprocess.run([str(link), "--help"], capture_output=True, text=True, timeout=30, cwd=cwd, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("usage: mind", r.stdout)

    def test_bin_mind_cmd_windows(self):
        raw = (HERE / "bin/mind.cmd").read_bytes()
        self.assertIn(b"\r\n", raw); self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))  # CRLF only
        text = raw.decode("ascii")
        i, j, k = text.index("py -3 -I"), text.index("python3 -I"), text.index("python -I")
        self.assertLess(i, j); self.assertLess(j, k)  # py -3 first, then python3, then python
        # review B4c minor: the Windows installer's private Python (known to run keepsake) comes before all of them,
        # beside the payload or, for Claude Code's cached copy of the plugin, at the installer's fixed folder
        for priv in ("%~dp0..\\..\\python\\python3.exe", "%LOCALAPPDATA%\\Programs\\keepsake\\python\\python3.exe"):
            self.assertIn(f'if exist "{priv}"', text); self.assertLess(text.index(priv), i)
        self.assertIn("%~dp0..\\mind.py", text); self.assertIn("%*", text)
        self.assertIn(".gitattributes", [p.name for p in HERE.iterdir()])
        rules = [l.split() for l in (HERE / ".gitattributes").read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.startswith("#")]
        self.assertEqual(rules[0], ["*", "text=auto", "eol=lf"])  # a Windows checkout (core.autocrlf) keeps LF
        self.assertIn(["*.cmd", "text", "eol=crlf"], rules[1:])  # later lines win: cmd.exe needs CRLF

    def test_skills(self):
        for name, cmd in (("status", "mind status"), ("recall", "mind recall"), ("inbox", "mind inbox"),
                          ("serve", "mind serve")):
            text = (HERE / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), name)
            front = text.split("---\n")[1]
            self.assertIn(f"name: {name}\n", front); self.assertIn("description: ", front)
            self.assertIn(cmd, text, name)
        inbox = (HERE / "skills/inbox/SKILL.md").read_text(encoding="utf-8")
        low = inbox.lower()
        for bad in ("inbox accept", "inbox reject", "mind decide", "mind forget"):
            self.assertNotIn(bad, low)  # never tells Claude how to decide
        self.assertIn("never", low); self.assertIn("save", low)

    def test_readme_documents_the_plugin(self):
        text = (HERE / "README.md").read_text(encoding="utf-8")
        for s in ("claude plugin marketplace add", "claude plugin install keepsake@keepsake", "mind init",
                  "mind init --adopt-plugin", "mind uninstall", "claude plugin uninstall keepsake@keepsake",
                  "python3", "py -3"):
            self.assertIn(s, text)


class TestPython39(unittest.TestCase):
    """README promises Python 3.9+ (macOS system python3 is 3.9, Ubuntu 22.04 3.10, Debian 12 3.11). A module that
    only parses on 3.12+ makes every hook silently do nothing there."""
    def tracked(self):
        r = subprocess.run(["git", "-C", str(HERE), "ls-files", "*.py"], capture_output=True, text=True, encoding="utf-8")
        files = [HERE / f for f in r.stdout.split()] if r.returncode == 0 and r.stdout.strip() else \
            sorted(HERE.glob("*.py")) + sorted(HERE.glob("eval/*.py"))
        self.assertGreater(len(files), 10)
        return files

    def test_every_module_parses_as_python_3_9(self):
        import ast
        for f in self.tracked():
            src = f.read_text(encoding="utf-8")
            tree = ast.parse(src, str(f), feature_version=(3, 9))  # best effort: newer grammar is not all refused
            for node in ast.walk(tree):  # PEP 701 (3.12): backslashes / reused quotes inside f-string expressions
                if isinstance(node, ast.FormattedValue):
                    seg = ast.get_source_segment(src, node.value) or ""
                    self.assertNotIn("\\", seg, f"{f.name}:{node.lineno}: backslash in an f-string expression")

    def test_old_interpreters_compile_every_module(self):
        """py_compile with every Python 3.9-3.11 found (/usr/bin/python3 on macOS is 3.9)."""
        import shutil
        found = {}
        for exe in ("/usr/bin/python3", shutil.which("python3.9"), shutil.which("python3.10"), shutil.which("python3.11")):
            if not exe or not os.path.exists(exe):
                continue
            v = subprocess.run([exe, "-c", "import sys; print(sys.version_info[:2] < (3, 12))"], capture_output=True,
                               text=True, timeout=30, encoding="utf-8").stdout.strip()
            if v == "True":
                found[os.path.realpath(exe)] = exe
        if not found:
            self.skipTest("no Python 3.9-3.11 on this machine")
        code = "import sys\nfor f in sys.argv[1:]:\n    compile(open(f, encoding='utf-8').read(), f, 'exec')"  # no .pyc written
        for exe in found.values():
            r = subprocess.run([exe, "-I", "-c", code, *map(str, self.tracked())], capture_output=True, text=True,
                               timeout=60, encoding="utf-8")
            self.assertEqual(r.returncode, 0, f"{exe}: {r.stderr[-600:]}")


MIND_DIR = "/Users/u/.claude/mind"
ERR = f"2>>{MIND_DIR}/state/hooks.err || true"
SETTINGS_FIXTURE = {  # a realistic ~/.claude/settings.json: this tool's 7 hooks among other tools' hooks and keys
    "$schema": "https://json.schemastore.org/claude-code-settings.json",
    "env": {"DISABLE_TELEMETRY": "1"},
    "permissions": {"allow": ["Bash(git status)", "Read(~/.claude/mind/**)"], "deny": ["Bash(rm -rf /)"]},
    "hooks": {
        "PreToolUse": [
            {"matcher": "Agent", "hooks": [{"type": "command", "command": f"python3 -I {MIND_DIR}/mind.py agent-prompt {ERR}", "timeout": 5}]},
            {"matcher": "Bash", "hooks": [
                {"type": "command", "command": "~/.claude/hooks/block-force-push.sh"},
                {"type": "command", "command": f"python3 -I {MIND_DIR}/guard.py", "timeout": 5}]},
            {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "npx prettier --check \"$FILE\""}]},
        ],
        "SessionStart": [{"hooks": [
            {"type": "command", "command": f"python3 -I {MIND_DIR}/mind.py sync --hook {ERR}", "timeout": 10},
            {"type": "command", "command": "bash ~/.claude/statusline/session-start.sh"}]}],
        "PreCompact": [{"hooks": [{"type": "command", "command": f"python3 -I {MIND_DIR}/mind.py capture --hook {ERR}", "timeout": 10}]}],
        "UserPromptSubmit": [{"hooks": [{"type": "command", "command": f"python3 -I {MIND_DIR}/mind.py recall --hook {ERR}", "timeout": 60}]}],
        "SessionEnd": [{"hooks": [{"type": "command", "command": f"python3 -I {MIND_DIR}/mind.py capture --hook {ERR}", "timeout": 5}]}],
        "SubagentStart": [{"hooks": [{"type": "command", "command": f"python3 -I {MIND_DIR}/mind.py subagent-start {ERR}", "timeout": 5}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "afplay /System/Library/Sounds/Glass.aiff"}]}],
        "Notification": [],
    },
    "statusLine": {"type": "command", "command": "~/.claude/statusline.sh", "padding": 0},
    "enabledPlugins": {"keepsake@keepsake": True, "context7@claude-plugins-official": True},
    "model": "opus",
    "alwaysThinkingEnabled": True,
    "feedbackSurveyRate": 0.05,
    "note": "héllo — عربي",
}
EXPECTED_AFTER = {**SETTINGS_FIXTURE, "hooks": {
    "PreToolUse": [
        {"matcher": "Bash", "hooks": [{"type": "command", "command": "~/.claude/hooks/block-force-push.sh"}]},
        {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "npx prettier --check \"$FILE\""}]},
    ],
    "SessionStart": [{"hooks": [{"type": "command", "command": "bash ~/.claude/statusline/session-start.sh"}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "afplay /System/Library/Sounds/Glass.aiff"}]}],
    "Notification": [],
}}


def init_args(*argv):
    ns = mind_parser_args(["init", *argv])
    return ns


def mind_parser_args(argv):
    """Parse like `mind` does, without running anything."""
    import minit
    captured = {}
    def fake_init(a, **kw):
        captured["a"] = a
        return 0
    with mock.patch.object(minit, "run_init", fake_init):
        mind.main(argv)
    return captured["a"]


class InitBase(FakeHome):
    def setUp(self):
        super().setUp()
        self.out = []
        self.state = mock.patch.dict(os.environ, {"MIND_STATE_DIR": str(self.home / ".claude/keepsake/state")})
        self.state.start()
        import minit
        self.minit = minit
        self.ollama = mock.patch.object(minit, "ollama_state", return_value="missing")
        self.ollama.start()
        self.no_proc = mock.patch("subprocess.run", side_effect=AssertionError("init never runs a program")), \
            mock.patch("subprocess.Popen", side_effect=AssertionError("init never starts a program"))
        for m in self.no_proc:
            m.start()

    def tearDown(self):
        for m in self.no_proc:
            m.stop()
        self.ollama.stop(); self.state.stop()
        super().tearDown()

    def init(self, *argv, tty=False, answers=()):
        a = init_args(*argv)
        it = iter(answers)
        return self.minit.run_init(a, out=self.out.append, ask=lambda q: (self.out.append(q), next(it))[1], tty=tty)

    def text(self):
        return "\n".join(self.out)

    def settings(self, data=SETTINGS_FIXTURE, name="settings.json"):
        f = self.home / ".claude" / name
        f.write_bytes(json.dumps(data, indent=2, ensure_ascii=False).encode())
        return f


class TestInit(InitBase):
    def cfg_path(self):
        return self.home / ".claude/keepsake/config.json"

    def test_refuses_without_terminal_or_yes(self):
        self.assertEqual(self.init("--name", "Lina"), 1)
        self.assertFalse(self.cfg_path().exists())
        self.assertIn("--yes", self.text())

    def test_flags_write_every_key(self):
        root = self.tmp / "code"; root.mkdir()
        rc = self.init("--yes", "--name", "Lina", "--project-root", str(root), "--project-root", str(root),
                       "--vault", "~/vault", "--no-journal")  # a repeated root is kept once
        self.assertEqual(rc, 0, self.text())
        cfg = json.loads(self.cfg_path().read_text(encoding="utf-8"))
        self.assertEqual(cfg, {"user_name": "Lina", "pronoun": "they", "example_project": "my-app",
                               "memory_root": "~/.claude/projects", "project_roots": [str(root)],
                               "vault": str(self.home / "vault"), "journal": None, "backup": None,
                               "auto_memory_off": "follow"})  # B21: --yes without the flag writes follow
        s = mconfig.settings()
        self.assertEqual((s["user_name"], s["project_roots"], s["vault"], s["backup"]), ("Lina", [root], self.home / "vault", None))

    def test_defaults_are_neutral_and_off(self):
        self.assertEqual(self.init("--yes"), 0)
        cfg = json.loads(self.cfg_path().read_text(encoding="utf-8"))
        self.assertEqual((cfg["user_name"], cfg["pronoun"], cfg["project_roots"], cfg["vault"], cfg["journal"], cfg["backup"]),
                         ("the user", "they", [], None, None, None))

    def test_relative_root_becomes_absolute(self):
        with mock.patch("os.getcwd", return_value=str(self.tmp)):
            self.assertEqual(self.init("--yes", "--project-root", "projects"), 0)
        self.assertEqual(json.loads(self.cfg_path().read_text(encoding="utf-8"))["project_roots"], [str(self.tmp / "projects")])
        self.assertIn("does not exist", self.text())

    def test_bad_values_write_nothing(self):
        for argv in (("--name", 'Lina"; rm'), ("--name", "assistant"), ("--name", "x" * 60)):
            self.assertEqual(self.init("--yes", *argv), 2, argv)
        self.assertFalse(self.cfg_path().exists())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            init_args("--vault", "x", "--no-vault")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            init_args("--pronoun", "it")

    def test_existing_config_needs_force_and_is_backed_up(self):
        p = self.cfg_path(); p.parent.mkdir(parents=True)
        p.write_bytes('{"user_name": "Old"}'.encode())
        self.assertEqual(self.init("--yes", "--name", "New"), 1)
        self.assertEqual(p.read_text(encoding="utf-8"), '{"user_name": "Old"}')
        self.assertIn("--force", self.text())
        self.assertEqual(self.init("--yes", "--name", "New", "--force"), 0)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["user_name"], "New")
        baks = list(p.parent.glob("config.json.bak-*"))
        self.assertEqual(len(baks), 1); self.assertEqual(baks[0].read_text(encoding="utf-8"), '{"user_name": "Old"}')

    def test_existing_first_install_is_untouched(self):  # the owner's ~/.claude/mind, not re-inited
        d = self.legacy("config.json", '{"user_name": "Nadia"}')
        self.assertEqual(self.init("--yes"), 1)
        self.assertEqual(self.init(tty=True, answers=()), 1)  # refused before any question
        self.assertEqual((d / "config.json").read_text(encoding="utf-8"), '{"user_name": "Nadia"}')
        self.assertFalse((self.home / ".claude/keepsake").exists())
        self.assertEqual(list(d.iterdir()), [d / "config.json"])

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.init("--name", "Lina", "--dry-run"), 0)
        self.assertFalse((self.home / ".claude/keepsake").exists())
        self.assertIn('"user_name": "Lina"', self.text())

    def test_runs_migrate(self):
        self.assertEqual(self.init("--yes"), 0)
        self.assertTrue((self.home / ".claude/keepsake/state/schema.json").is_file())
        self.assertIn("migrate:", self.text())

    def test_wizard_asks_what_no_flag_gave(self):
        root = self.tmp / "work"; root.mkdir()
        rc = self.init("--no-backup", tty=True, answers=["Lina", "she", str(root), "", "~/V", "", "", "y"])
        self.assertEqual(rc, 0, self.text())
        cfg = json.loads(self.cfg_path().read_text(encoding="utf-8"))
        self.assertEqual((cfg["user_name"], cfg["pronoun"], cfg["project_roots"], cfg["vault"], cfg["journal"], cfg["backup"]),
                         ("Lina", "she", [str(root)], str(self.home / "V"), None, None))
        self.assertNotIn("backup folder", self.text())  # --no-backup: not asked

    def test_wizard_reasks_bad_answers_and_can_cancel(self):
        rc = self.init(tty=True, answers=["<b>", "Lina", "it", "they", "", "", "", "", "", "n"])
        self.assertEqual(rc, 1)
        self.assertFalse(self.cfg_path().exists())
        self.assertIn("not allowed", self.text()); self.assertIn("type he, she or they", self.text())

    def test_auto_memory_question_flag_and_default(self):
        """B21: the wizard asks once (after the backup question), re-asks a bad answer, Enter keeps follow; the flag
        skips the question; --yes without the flag writes follow."""
        rc = self.init("--name", "Lina", "--pronoun", "she", "--project-root", str(self.tmp), "--no-vault",
                       "--no-journal", "--no-backup", tty=True, answers=["maybe", "ignore", "y"])
        self.assertEqual(rc, 0, self.text())
        self.assertEqual(json.loads(self.cfg_path().read_text(encoding="utf-8"))["auto_memory_off"], "ignore")
        self.assertIn("CLAUDE_CODE_DISABLE_AUTO_MEMORY=1", self.text()); self.assertIn("follow / ignore [follow]", self.text())
        self.assertIn("type follow or ignore", self.text())
        self.out.clear()
        rc = self.init("--name", "Lina", "--pronoun", "she", "--project-root", str(self.tmp), "--no-vault",
                       "--no-journal", "--no-backup", "--force", tty=True, answers=["", "y"])
        self.assertEqual(rc, 0, self.text())
        self.assertEqual(json.loads(self.cfg_path().read_text(encoding="utf-8"))["auto_memory_off"], "follow")
        self.out.clear()
        rc = self.init("--name", "Lina", "--pronoun", "she", "--project-root", str(self.tmp), "--no-vault",
                       "--no-journal", "--no-backup", "--force", "--auto-memory-off", "ignore", tty=True, answers=["y"])
        self.assertEqual(rc, 0, self.text())
        self.assertNotIn("follow / ignore", self.text())
        self.assertEqual(json.loads(self.cfg_path().read_text(encoding="utf-8"))["auto_memory_off"], "ignore")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            init_args("--auto-memory-off", "sometimes")

    def test_auto_memory_flag_refused_inside_claude_code(self):
        """B21 R2 N2: `mind init --auto-memory-off` sets the user's own choice, so it is refused from Claude Code
        (an empty CLAUDECODE counts as unset, as everywhere else)."""
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.assertEqual(self.init("--yes", "--auto-memory-off", "ignore"), 1)
        self.assertFalse(self.cfg_path().exists())
        self.assertIn("own terminal", self.text())
        with mock.patch.dict(os.environ, {"CLAUDECODE": ""}):
            self.assertEqual(self.init("--yes", "--auto-memory-off", "ignore"), 0, self.text())
        self.assertEqual(json.loads(self.cfg_path().read_text(encoding="utf-8"))["auto_memory_off"], "ignore")

    def test_ollama_missing_prints_the_steps_and_installs_nothing(self):
        for plat, want in (("darwin", "https://ollama.com/download"), ("linux", "curl -fsSL https://ollama.com/install.sh | sh"),
                           ("win32", "https://ollama.com/download/windows")):
            lines = self.minit.ollama_advice("missing", plat)
            self.assertIn(want, lines[0]); self.assertIn("ollama pull embeddinggemma", lines[0])
            self.assertIn("recall works well on keywords alone", lines[0])  # B5: keyword-only is a supported mode
        self.assertIn("ollama pull embeddinggemma", self.minit.ollama_advice("no-model")[0])
        self.assertIn("ollama serve", self.minit.ollama_advice("stopped")[0])
        self.assertEqual(self.minit.ollama_advice("ok"), [])
        self.assertEqual(self.init("--yes"), 0)
        self.assertIn("ollama pull embeddinggemma", self.text())
        self.assertNotIn("embed_model", json.loads(self.cfg_path().read_text(encoding="utf-8")))

    def test_ollama_ready_sets_the_model(self):
        self.ollama.stop()
        with mock.patch.object(self.minit, "ollama_state", return_value="ok"):
            self.assertEqual(self.init("--yes"), 0)
        self.ollama.start()
        self.assertEqual(json.loads(self.cfg_path().read_text(encoding="utf-8"))["embed_model"], "embeddinggemma")
        self.assertNotIn("ollama pull", self.text())

    def test_ollama_state_reads_the_local_api(self):
        self.ollama.stop()
        try:
            class R(io.BytesIO):
                def __enter__(self): return self
                def __exit__(self, *a): return False
            def opener(models):
                o = mock.Mock(); o.open.return_value = R(json.dumps({"models": [{"name": m} for m in models]}).encode())
                return o
            with mock.patch("urllib.request.build_opener", return_value=opener(["embeddinggemma:latest"])):
                self.assertEqual(self.minit.ollama_state(), "ok")
            with mock.patch("urllib.request.build_opener", return_value=opener(["llama3"])):
                self.assertEqual(self.minit.ollama_state(), "no-model")
            bad = mock.Mock(); bad.open.side_effect = OSError("refused")
            with mock.patch("urllib.request.build_opener", return_value=bad):
                with mock.patch("mplatform.find_tool", return_value=None):
                    self.assertEqual(self.minit.ollama_state(), "missing")
                with mock.patch("mplatform.find_tool", return_value="/usr/local/bin/ollama"):
                    self.assertEqual(self.minit.ollama_state(), "stopped")
        finally:
            self.ollama.start()

    def test_finds_legacy_hooks_in_both_settings_files(self):
        self.settings()
        self.settings({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python3 ~/keepsake/mind.py capture --hook"}]}]}},
                      "settings.local.json")
        before = (self.home / ".claude/settings.json").read_bytes()
        self.assertEqual(self.init("--yes"), 0)
        t = self.text()
        self.assertIn("Found 8 keepsake/mind hook(s)", t); self.assertIn("run twice", t)
        self.assertIn("mind init --adopt-plugin", t); self.assertIn("settings.local.json", t)
        self.assertEqual((self.home / ".claude/settings.json").read_bytes(), before)  # init itself changes nothing there


class TestConfigAutoMemoryOff(InitBase):
    """B21: `mind config --auto-memory-off {follow,ignore}` changes only that key (atomic write, backup first);
    refused inside Claude Code and for a config file it cannot read."""
    def cfg_path(self):
        return self.home / ".claude/keepsake/config.json"

    def run_cfg(self, *argv):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                mind.main(["config", *argv])
            rc = 0
        except SystemExit as e:
            rc = e.code
        return rc, buf.getvalue()

    def test_changes_only_that_key_with_a_backup(self):
        p = self.cfg_path(); p.parent.mkdir(parents=True)
        p.write_bytes(b'{"user_name": "Lina", "auto_memory_off": "follow", "recall": {"max_notes": 3}}')
        rc, out = self.run_cfg("--auto-memory-off", "ignore")
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")),
                         {"user_name": "Lina", "auto_memory_off": "ignore", "recall": {"max_notes": 3}})
        baks = list(p.parent.glob("config.json.bak-*"))
        self.assertEqual(len(baks), 1)
        self.assertEqual(json.loads(baks[0].read_text(encoding="utf-8"))["auto_memory_off"], "follow")
        self.assertIn("auto_memory_off: ignore", out)
        self.assertEqual(mconfig.auto_memory_mode(), "ignore")

    def test_no_config_file_yet_is_refused(self):
        """R1 M6: no one-key config file is created; `mind init` writes the first one."""
        rc, out = self.run_cfg("--auto-memory-off", "follow")
        self.assertEqual(rc, 1, out); self.assertIn("run `mind init` first; nothing changed", out)
        self.assertFalse(self.cfg_path().exists()); self.assertFalse(self.cfg_path().parent.exists())

    def test_symlinked_config_is_refused(self):
        """R1 M6: a symlinked config.json is never replaced by a regular file."""
        real = self.tmp / "elsewhere.json"; real.write_bytes(b'{"user_name": "Lina"}')
        p = self.cfg_path(); p.parent.mkdir(parents=True); os.symlink(real, p)
        rc, out = self.run_cfg("--auto-memory-off", "ignore")
        self.assertEqual(rc, 1, out); self.assertIn("symlink", out)
        self.assertTrue(p.is_symlink()); self.assertEqual(real.read_bytes(), b'{"user_name": "Lina"}')

    def test_refused_inside_claude_code(self):
        p = self.cfg_path(); p.parent.mkdir(parents=True); p.write_bytes(b'{"user_name": "Lina"}')
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            rc, out = self.run_cfg("--auto-memory-off", "ignore")
        self.assertEqual(rc, 1); self.assertIn("refused", out); self.assertIn("own terminal", out)
        self.assertEqual(p.read_text(encoding="utf-8"), '{"user_name": "Lina"}')
        self.assertEqual(list(p.parent.glob("config.json.bak-*")), [])

    def test_unreadable_config_is_left_alone(self):
        p = self.cfg_path(); p.parent.mkdir(parents=True); p.write_bytes(b"{not json")
        rc, out = self.run_cfg("--auto-memory-off", "ignore")
        self.assertEqual(rc, 1); self.assertIn("nothing changed", out)
        self.assertEqual(p.read_bytes(), b"{not json")

    def test_bad_value_and_show_unchanged(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            mind.main(["config", "--auto-memory-off", "sometimes"])
        rc, out = self.run_cfg()
        self.assertEqual(rc, 0); self.assertEqual(json.loads(out)["auto_memory_off"], "follow")
        self.assertFalse(self.cfg_path().exists())


class TestAdoptPlugin(InitBase):
    def test_legacy_command_rule(self):
        yes = [f"python3 -I {MIND_DIR}/mind.py recall --hook {ERR}", "~/.claude/mind/guard.sh",
               "python3 -I /Users/u/.claude/mind/guard.py", "python3 /opt/keepsake/mind.py sync --hook",
               "python3 /opt/keepsake-0.1.0/guard.py", r"py -3 C:\Users\u\.claude\mind\mind.py subagent-start",
               "$HOME/.claude/mind/mind.py capture --hook", "python3 -I ~/.claude/mind/mind.py recall --hook || true",
               "python3 -I ~/.claude/mind/mind.py recall --hook 2>> ~/x.err", '"/Users/u/.claude/mind/guard.sh"',
               'python3 -I "/Users/u/my files/keepsake/mind.py" sync --hook']
        no = ["python3 /x/minder/mind.py", "python3 ~/my-mind/guard.py", "python3 ~/.claude/mind/other.py",
              "~/.claude/hooks/block-force-push.sh", "mind recall --hook", 'python3 -I "${CLAUDE_PLUGIN_ROOT}/mind.py" sync --hook',
              "echo 'unbalanced", None, 3,
              # compound commands: only the user knows what the rest is for, so they are reported, not removed
              "python3 -I ~/.claude/mind/mind.py sync --hook; ~/bin/other.sh",
              "~/.claude/mind/guard.sh && ~/.claude/hooks/block-force-push.sh",
              "python3 ~/.claude/mind/mind.py recall --hook | tee /tmp/x",
              "cd ~/.claude/mind && python3 -I ~/.claude/mind/mind.py capture --hook",
              "python3 ~/.claude/mind/mind.py sync --hook $(curl -s x)", "bash -c '~/.claude/mind/guard.sh'",
              "python3 ~/.claude/mind/mind.py sync --hook > /tmp/out", "~/.claude/mind/guard.sh || ~/fallback.sh"]
        for c in yes:
            self.assertTrue(self.minit.is_legacy_command(c), c)
        for c in no:
            self.assertFalse(self.minit.is_legacy_command(c), c)

    def test_removes_only_this_tools_hooks(self):
        f = self.settings()
        os.chmod(f, 0o600)
        before = f.read_bytes()
        self.assertEqual(self.init("--adopt-plugin"), 0, self.text())
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), EXPECTED_AFTER)
        self.assertEqual(list(json.loads(f.read_text(encoding="utf-8"))), list(SETTINGS_FIXTURE))  # key order kept
        if os.name != "nt":  # Windows keeps no POSIX mode bits (chmod sets only the read-only flag)
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        baks = list(f.parent.glob("settings.json.bak-keepsake-*"))
        self.assertEqual(len(baks), 1); self.assertEqual(baks[0].read_bytes(), before)
        t = self.text()
        self.assertIn("removed 7 hook(s)", t); self.assertIn("SessionEnd: python3 -I", t); self.assertIn("backup:", t)
        self.out.clear()
        self.assertEqual(self.init("--adopt-plugin"), 0)  # idempotent
        self.assertIn("no keepsake/mind hooks", self.text())
        self.assertEqual(len(list(f.parent.glob("settings.json.bak-keepsake-*"))), 1)

    def test_compound_command_is_left_and_reported(self):
        compound = "python3 -I ~/.claude/mind/mind.py sync --hook; ~/bin/other.sh"
        data = json.loads(json.dumps(SETTINGS_FIXTURE))
        data["hooks"]["Stop"][0]["hooks"].append({"type": "command", "command": compound})
        f = self.settings(data)
        self.assertEqual(self.init("--adopt-plugin"), 0, self.text())
        after = json.loads(f.read_text(encoding="utf-8"))
        self.assertIn({"type": "command", "command": compound}, after["hooks"]["Stop"][0]["hooks"])
        self.assertEqual(after["hooks"]["SessionStart"], EXPECTED_AFTER["hooks"]["SessionStart"])  # the rest went
        t = self.text()
        self.assertIn("removed 7 hook(s)", t); self.assertIn("left", t); self.assertIn(compound, t)
        self.assertIn("by hand", t)
        self.out.clear()
        self.assertEqual(self.init("--adopt-plugin"), 0)  # only a compound one left: still reported
        self.assertIn(compound, self.text())

    def test_dry_run_changes_nothing(self):
        f = self.settings()
        before = f.read_bytes()
        self.assertEqual(self.init("--adopt-plugin", "--dry-run"), 0)
        self.assertEqual(f.read_bytes(), before)
        self.assertEqual(list(f.parent.glob("*.bak-*")), [])
        self.assertIn("would remove 7 hook(s)", self.text())

    def test_refuses_while_the_plugin_is_not_enabled(self):
        data = {**SETTINGS_FIXTURE, "enabledPlugins": {"keepsake@keepsake": False}}
        f = self.settings(data)
        before = f.read_bytes()
        self.assertEqual(self.init("--adopt-plugin"), 1)
        self.assertEqual(f.read_bytes(), before)
        self.assertIn("not enabled", self.text()); self.assertIn("would remove 7", self.text())
        self.assertEqual(self.init("--adopt-plugin", "--force"), 0)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["hooks"], EXPECTED_AFTER["hooks"])

    def test_plugin_enabled_in_local_settings_counts(self):
        f = self.settings({**SETTINGS_FIXTURE, "enabledPlugins": {}})
        self.settings({"enabledPlugins": {"keepsake@my-fork": True}}, "settings.local.json")
        self.assertEqual(self.init("--adopt-plugin"), 0, self.text())
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["hooks"], EXPECTED_AFTER["hooks"])

    def test_local_settings_are_cleaned_too(self):
        self.settings()
        loc = self.settings({"hooks": {"UserPromptSubmit": [{"hooks": [
            {"type": "command", "command": "python3 -I ~/.claude/mind/mind.py recall --hook"}]}]}, "other": 1},
            "settings.local.json")
        self.assertEqual(self.init("--adopt-plugin"), 0)
        self.assertEqual(json.loads(loc.read_text(encoding="utf-8")), {"hooks": {}, "other": 1})

    def test_invalid_json_is_refused(self):
        f = self.home / ".claude/settings.json"
        f.write_bytes('{"hooks": '.encode())
        self.assertEqual(self.init("--adopt-plugin", "--force"), 1)
        self.assertEqual(f.read_text(encoding="utf-8"), '{"hooks": ')
        self.assertIn("not valid JSON", self.text())

    def test_odd_shapes_are_left_alone(self):
        data = {"enabledPlugins": {"keepsake@keepsake": True},
                "hooks": {"A": "x", "B": [1, {"matcher": "m"}, {"hooks": "y"},
                                          {"hooks": [7, {"type": "command", "command": "python3 ~/.claude/mind/mind.py x"}]}]}}
        f = self.settings(data)
        self.assertEqual(self.init("--adopt-plugin"), 0)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["hooks"], {"A": "x", "B": [1, {"matcher": "m"}, {"hooks": "y"}, {"hooks": [7]}]})

    def test_refused_inside_claude_code(self):  # a model must not switch the hooks (and the guard) off in one call
        f = self.settings()
        before = f.read_bytes()
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(self.init("--adopt-plugin"), 1)
        self.assertEqual(self.init("--adopt-plugin", "--force"), 1)
        self.assertEqual(f.read_bytes(), before)
        t = self.text()
        self.assertIn("own terminal", t); self.assertIn("mind init --adopt-plugin", t)
        self.out.clear()
        self.assertEqual(self.init("--adopt-plugin", "--dry-run"), 0)  # only prints
        self.assertEqual(f.read_bytes(), before); self.assertIn("would remove 7", self.text())

    def test_symlinked_settings_stay_a_symlink(self):  # dotfiles repos link ~/.claude/settings.json
        real_dir = self.tmp / "dotfiles"; real_dir.mkdir()
        target = real_dir / "settings.json"
        target.write_bytes(json.dumps(SETTINGS_FIXTURE, indent=2, ensure_ascii=False).encode())
        before = target.read_bytes()
        link = self.home / ".claude/settings.json"
        os.symlink(target, link)
        for cmd in (("init", "--adopt-plugin"), ("uninstall",)):
            target.write_bytes(before)
            self.out.clear()
            if cmd[0] == "init":
                self.assertEqual(self.init(*cmd[1:]), 0, self.text())
            else:
                self.assertEqual(self.minit.run_uninstall(mind_parser_args_un(["uninstall"]), out=self.out.append), 0, self.text())
            self.assertTrue(link.is_symlink(), cmd)
            self.assertEqual(mind._readlink(link), str(target))  # Windows' readlink adds \\?\ (mind._readlink drops it)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), EXPECTED_AFTER)
            baks = sorted(real_dir.glob("settings.json.bak-keepsake-*"))
            self.assertTrue(baks and baks[-1].read_bytes() == before, cmd)  # the backup is next to the target
            self.assertEqual(list(link.parent.glob("settings.json.bak-*")), [])
            self.assertEqual([x.name for x in real_dir.iterdir() if x.name.endswith(".tmp")], [])
            for b in baks:
                b.unlink()

    def test_change_between_read_and_stat_is_not_overwritten(self):
        f = self.settings()
        real = self.minit._read_settings
        def read_then_race(path):
            out = real(path)
            Path(path).write_bytes(json.dumps({"changed": True, "hooks": SETTINGS_FIXTURE["hooks"]}).encode())
            return out
        with mock.patch.object(self.minit, "_read_settings", read_then_race):
            self.assertEqual(self.init("--adopt-plugin"), 1, self.text())
        self.assertTrue(json.loads(f.read_text(encoding="utf-8"))["changed"])
        self.assertIn("changed while", self.text())

    def test_file_changed_meanwhile_is_not_overwritten(self):
        f = self.settings()
        real = mind._atomic_write
        def racing(path, text, expect=None):
            Path(path).write_bytes(json.dumps({"changed": True}).encode())
            return real(path, text, expect)
        with mock.patch.object(mind, "_atomic_write", racing):
            self.assertEqual(self.init("--adopt-plugin"), 1)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8")), {"changed": True})
        self.assertIn("changed while", self.text())


class FakeTerminal:
    """mplatform.tty_confirm's terminal: records what was shown, answers with a fixed line."""
    def __init__(self, answer):
        self.answer, self.shown = answer, []

    def __call__(self):
        t = self
        class Ctx:
            def __enter__(self_):
                return t
            def __exit__(self_, *a):
                return False
        return Ctx()

    def write(self, s):
        self.shown.append(s)

    def readline(self, timeout):
        if self.answer is ECHO:  # a person reading the terminal types the code shown there
            return re.search(r"type this code exactly: (.*)\n", "".join(self.shown)).group(1) + "\n"
        return self.answer


ECHO = object()


class TestUninstall(InitBase):
    def setUp(self):
        super().setUp()
        self.data = self.home / ".claude/keepsake"
        (self.data / "state/capture").mkdir(parents=True)
        for n in ("config.json", "index.db", "index.db-wal", "inbox.json", "config.json.bak-20261124-000000Z"):
            (self.data / n).write_bytes(("{}" if n == "config.json" else "x").encode())
        (self.data / "state/schema.json").write_bytes("{}".encode())
        (self.data / "my-notes.txt").write_bytes("mine".encode())  # not keepsake's: never deleted
        self.mem = self.home / ".claude/projects/-home/memory"; self.mem.mkdir(parents=True)
        (self.mem / "MEMORY.md").write_bytes("- [x](x.md)".encode())
        self.vault = self.home / "Vault"; self.vault.mkdir()
        (self.data / "config.json").write_bytes(json.dumps({"vault": str(self.vault), "backup": str(self.home / "bk")}).encode())
        (self.home / "bk").mkdir()

    def uninstall(self, *argv, answer=None):
        a = mind_parser_args_un(["uninstall", *argv])
        term = FakeTerminal(answer) if answer is not None else (lambda: contextlib.nullcontext(None))
        self.term = term
        return self.minit.run_uninstall(a, out=self.out.append, terminal=term)

    def intact(self):
        return all((self.data / n).exists() for n in ("config.json", "index.db", "inbox.json", "state/schema.json"))

    def test_prints_the_plugin_step_and_removes_old_hooks(self):
        f = self.settings({**SETTINGS_FIXTURE, "enabledPlugins": {}})  # no plugin needed to switch hooks off
        self.assertEqual(self.uninstall(), 0)
        t = self.text()
        self.assertIn("claude plugin uninstall keepsake@keepsake", t)
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["hooks"], EXPECTED_AFTER["hooks"])
        self.assertTrue(self.intact()); self.assertIn("--purge", t)

    def test_dry_run_changes_nothing(self):
        f = self.settings()
        before = f.read_bytes()
        self.assertEqual(self.uninstall("--purge", "--dry-run", answer="keepsake"), 0)
        self.assertEqual(f.read_bytes(), before); self.assertTrue(self.intact())
        self.assertEqual(self.term.shown, [])

    def test_refused_inside_claude_code(self):
        f = self.settings()
        before = f.read_bytes()
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(self.uninstall(), 1)
        self.assertEqual(f.read_bytes(), before); self.assertTrue(self.intact())
        t = self.text()
        self.assertIn("own terminal", t); self.assertIn("mind uninstall", t)
        self.out.clear()
        self.assertEqual(self.uninstall("--dry-run"), 0)
        self.assertEqual(f.read_bytes(), before); self.assertIn("would remove 7", self.text())

    def test_purge_refused_inside_claude_code(self):
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(self.uninstall("--purge", answer="keepsake"), 1)
        self.assertTrue(self.intact()); self.assertIn("refused", self.text())
        self.assertEqual(self.term.shown, [])

    def test_purge_refused_without_a_terminal(self):
        self.assertEqual(self.uninstall("--purge"), 1)
        self.assertTrue(self.intact()); self.assertIn("Nothing deleted", self.text())

    def test_purge_needs_the_folder_name_typed(self):
        self.assertEqual(self.uninstall("--purge", answer="yes"), 1)
        self.assertTrue(self.intact())
        self.assertIn("keepsake", "".join(self.term.shown))

    def test_purge_needs_a_random_code_not_only_the_folder_name(self):  # the folder name alone is predictable
        self.assertEqual(self.uninstall("--purge", answer="keepsake"), 1)
        self.assertTrue(self.intact())
        codes = []
        for _ in range(2):
            self.uninstall("--purge", "--dry-run")  # no terminal involved
            self.assertEqual(self.uninstall("--purge", answer="no"), 1)
            codes.append(re.search(r"type this code exactly: (.*)\n", "".join(self.term.shown)).group(1))
        for c in codes:
            self.assertTrue(c.startswith("keepsake "), c); self.assertGreaterEqual(len(c.split()), 3, c)
        self.assertNotEqual(codes[0], codes[1])

    def test_purge_deletes_only_keepsakes_files(self):
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), ["my-notes.txt"])
        self.assertEqual((self.mem / "MEMORY.md").read_text(encoding="utf-8"), "- [x](x.md)")  # memory notes kept
        self.assertTrue(self.vault.is_dir()); self.assertTrue((self.home / "bk").is_dir())
        t = self.text()
        self.assertIn("1 other item(s) left", t); self.assertIn("Never deleted", t); self.assertIn("vault", t)

    def test_purge_removes_an_emptied_data_dir(self):
        (self.data / "my-notes.txt").unlink()
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0)
        self.assertFalse(self.data.exists())

    def test_first_install_purge_keeps_the_code(self):  # the owner's data dir is also the code folder
        os.environ["MIND_DATA_DIR"] = str(self.tmp / "mind")
        d = self.tmp / "mind"; (d / ".git").mkdir(parents=True)
        for n in ("mind.py", "guard.py", "README.md", "config.json", "index.db"):
            (d / n).write_bytes(("{}" if n == "config.json" else "x").encode())
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        self.assertEqual(sorted(p.name for p in d.iterdir()), [".git", "README.md", "guard.py", "mind.py"])

    def test_purge_includes_an_external_state_dir(self):  # MIND_STATE_DIR outside the data dir
        ext = self.tmp / "ext-state"; (ext / "capture").mkdir(parents=True); (ext / "backups").mkdir()
        sid = "00000000-0000-4000-8000-000000000001"
        ours = ("mind.log", "hooks.err", "injections.jsonl", "muted.json", "pause.json", "schema.json",
                "decisions.jsonl", ".decisions.lock", f"{sid}.json", "capture/capture-state.json",
                "backups/index-v1-20261124-101010Z.db")
        for n in ours:
            (ext / n).write_bytes("x".encode())
        (ext / "notes.txt").write_bytes("mine".encode()); (ext / "other.json").write_bytes("{}".encode())  # not keepsake's
        os.environ["MIND_STATE_DIR"] = str(ext)
        self.uninstall("--purge", "--dry-run")
        self.assertIn(str(ext / "hooks.err").replace(str(self.home), "~"), self.text())
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        self.assertEqual(sorted(p.name for p in ext.iterdir()), ["notes.txt", "other.json"])
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), ["my-notes.txt"])
        for n in ("notes.txt", "other.json"):
            (ext / n).unlink()
        (ext / "mind.log").write_bytes("x".encode())
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        self.assertFalse(ext.exists())  # emptied: removed like the data dir

    def test_shared_state_dir_keeps_foreign_files_in_generic_folders(self):  # minor 7 (re-review B4)
        """A MIND_STATE_DIR shared with other tools: backups/, capture/ and trash/ are generic names, so only the
        entries that carry keepsake's names go, and such a folder goes only when nothing else is in it."""
        ext = self.tmp / "shared"
        ours = ("backups/index-v1-20261124-101010Z.db", "backups/inbox-vx-20261124-101010Z-2.json",
                "backups/.tmp-abc123", "capture/capture-state.json", "capture/capture.lock",
                "capture/capture-daily.json", "capture/.capture-state.json.k3j2.tmp",
                "trash/t-20261124-101010-ab12.md", "trash/t-20261124-101010-ab12.json", "trash/e-20261124-101010-cd34.json",
                "trash/.lock")
        foreign = ("backups/photos-2025.tar", "capture/screen.png", "trash/old-report.pdf")
        for n in ours + foreign:
            (ext / n).parent.mkdir(parents=True, exist_ok=True); (ext / n).write_bytes("x".encode())
        (ext / "backups/state-v0-20261124-101010Z").mkdir(); (ext / "backups/state-v0-20261124-101010Z/m.json").write_bytes("{}".encode())
        (ext / "backups/website").mkdir(); (ext / "backups/website/index.html").write_bytes("<p>".encode())
        os.environ["MIND_STATE_DIR"] = str(ext)
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        for n in foreign + ("backups/website/index.html",):
            self.assertTrue((ext / n).exists(), n)
        for n in ours + ("backups/state-v0-20261124-101010Z",):
            self.assertFalse((ext / n).exists(), n)
        # a generic folder that holds only keepsake's entries goes whole
        for n in foreign + ("backups/website/index.html",):
            (ext / n).unlink()
        (ext / "backups/website").rmdir()
        (ext / "trash/t-20261124-111111-ef56.json").write_bytes("{}".encode()); (ext / "trash/.lock").write_bytes("".encode())
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        self.assertFalse(ext.exists())

    def test_symlinked_state_is_unlinked_not_followed(self):
        other = self.tmp / "elsewhere"; other.mkdir(); (other / "keep.txt").write_bytes("k".encode())
        import shutil as sh
        sh.rmtree(self.data / "state"); os.symlink(other, self.data / "state")
        self.assertEqual(self.uninstall("--purge", answer=ECHO), 0, self.text())
        self.assertTrue((other / "keep.txt").exists())
        self.assertFalse((self.data / "state").exists())


def mind_parser_args_un(argv):
    import minit
    captured = {}
    def fake(a, **kw):
        captured["a"] = a
        return 0
    with mock.patch.object(minit, "run_uninstall", fake):
        mind.main(argv)
    return captured["a"]


if __name__ == "__main__":
    unittest.main()
