"""guard.py (the Bash/PowerShell tripwire, the only guard hook): every test_guard.sh case, odd input, the exact deny
output. guard.sh, its shell predecessor, was retired in B17; the cases its parity sweep fed still run here."""
import atexit, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
os.environ["MIND_STATE_DIR"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["MIND_STATE_DIR"], True)  # never the real state
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_mind import tmpdir  # noqa: E402
import guard
from unittest import mock

CASES = [
    ("deny", "mind inbox accept 1"),
    ("deny", "python3 -I ~/.claude/mind/mind.py  inbox   accept 1"),
    ("deny", "mind inbox 'accept' 1"),
    ("deny", "echo {} | python3 -I mind.py  recall  --hook"),
    ("deny", "cd x && mind inbox reject 2"),
    ("deny", "echo hi\nmind inbox accept 1"),
    ("deny", "python3 -I mind.py recall --hook < p.json"),
    ("deny", "mind forget hygrolog-probe-layout"),
    ("deny", "python3 -I ~/.claude/mind/mind.py forget x"),
    ("deny", "cd /tmp && mind 'forget' x"),
    ("deny", "~/.claude/mind/mind.py forget x"),
    ("deny", "mind decide 3"),
    ("deny", "python3 -I mind.py 'decide' 3"),
    ("allow", 'grep -rn "mind forget" README.md'),
    ("allow", "git commit -m 'feat: mind forget <note> with a Mac dialog'"),
    ("allow", 'python3 -I -c "import mcapture; print(mcapture.forget.__doc__)"'),
    ("allow", "grep -n prompt_decision mcapture.py"),
    ("allow", "git commit -m 'docs: explain the inbox decisions'"),
    ("allow", "mind inbox"),
    ("allow", "python3 -I test_mcapture.py"),
    ("allow", "ls -la"),
    ("allow", 'grep -n "mind decide" README.md'),
    ("allow", "mind decider"),
    ("deny", "mind approve 1"),
    ("deny", "python3 -I ~/.claude/mind/mind.py approve 2"),
    ("deny", "mind rebaseline"),
    ("deny", "python3 -I ~/.claude/mind/mind.py rebaseline"),
    ("allow", "mind waiting"),
    ("allow", 'grep -n "mind approve" README.md'),
    ("deny", "mind tools approve tide-chart"),
    ("deny", "python3 -I ~/.claude/mind/mind.py tools approve x"),
    ("deny", "mind tools 'approve' x"),
    ("allow", "mind tools list"),
    ("allow", "mind tools add x --summary s --use u"),
    ("allow", 'grep -n "mind tools approve" README.md'),
]
EXTRA = [  # beyond test_guard.sh: separators, tabs, CR, other interpreters' shapes
    ("deny", "true;mind inbox accept 3"), ("deny", "true|mind forget x"), ("deny", "(mind forget x)"),
    ("deny", "true\r\nmind inbox reject 1"), ("deny", "mind\tinbox\taccept 1"), ("deny", 'mind inbox "reject" 4'),
    ("deny", "python -I /a/b/mind.py forget n"), ("deny", "cat p | mind recall --hook"),
    ("allow", "mind inbox acceptance"), ("allow", "mind forgetful"), ("allow", "echo mind forget x"),
    ("allow", "mind recall --hooks-are-fun"), ("allow", ""), ("allow", "mind recall hygrolog"),
]


M, V = "mind", "decide"
STRICTER = [  # review B2 M1: guard.py also denies these (guard.sh does not); still a tripwire, not a boundary
    f"env -u CLAUDECODE {M} {V} 3", f"CLAUDECODE= {M} {V} 3", f"exec {M} {V} 3", f"command {M} {V} 3",
    f"bash -c '{M} {V} 3'", f'sh -c "{M} {V} 3"', f"{M} de''cide 3", f"{M} \\{V} 3", f"nohup {M} {V} 3",
    f"time {M} {V} 3", f"{{ {M} {V} 3; }}", f"script -q /dev/null {M} {V} 3", f"/usr/bin/env {M} {V} 3",
    f"if true; then {M} {V} 3; fi", f"sudo {M} {V} 3", f"sudo -u me {M} {V} 3", f"echo 3 | xargs {M} {V}",
    f"echo 3 | xargs -n 1 {M} {V}", f"`{M} {V} 3`", f"py -3 {M}.py {V} 3", f"python3.12 {M}.py {V} 3",
    f"{M}.exe {V} 3", f"C:\\Users\\x\\.claude\\{M}\\{M}.py {V} 3", f"py.exe -3 C:\\m\\{M}.py forget n",
    f"FOO=1 {M} inbox accept 3", f"nice -n 5 {M} forget x", f"timeout 60 {M} {V} 3", f"eval '{M} {V} 3'",
    f"cmd /c {M} {V} 3", f'pwsh -Command "{M}.exe {V} 3"', f"python -I -X utf8 {M}.py inbox reject 2",
    f"while true; do {M} forget x; done", f"! {M} forget x", f"cat p.json | env {M} recall --hook",
    f"python3 -m {M} {V} 3",
    # re-review B2 M1
    f"bash -lc '{M} {V} 3'", f"bash -ec '{M} {V} 3'", f"sh -xc \"{M} {V} 3\"", f"zsh -ic '{M} forget x'",
    f"env -S '{M} {V} 3'", f"env -S'{M} {V} 3'", f"exec -a x {M} {V} 3", f"time -p {M} {V} 3", f"command -p {M} {V} 3",
    f"find . -name x -exec {M} {V} 3 \\;", f"find . -execdir {M} forget {{}} +", f"watch -n 5 {M} {V} 3",
    f"watch '{M} {V} 3'", f"chronic {M} {V} 3", f"parallel {M} {V} ::: 3", f"parallel -j 2 {M} forget ::: a b",
    f"uv run {M} {V} 3", f"uv run --with x python {M}.py {V} 3", f"python3 -mmind {V} 3", f"python3 -I -m{M} forget x",
    f"echo '{M} {V} 3' | sh", f"printf '{M} forget x' | bash", f"echo {M} {V} 3 | bash -s",
    f"{M} --verbose {V} 3", f"{M} inbox --x accept 3", f"python3 -Im {M} {V} 3", f"busybox sh -c '{M} {V} 3'",
    f"bash <<< '{M} {V} 3'", f"sh <<< \"{M} forget x\"", f"setsid {M} {V} 3", f"setsid -f {M} {V} 3",
    f"strace -f {M} {V} 3", f"strace -f -o /tmp/t {M} {V} 3", f"ltrace -o x {M} forget n",
    f"script -c '{M} {V} 3' /dev/null", f"script -qc '{M} {V} 3' /dev/null", f"script --command '{M} {V} 3'",
    # re-review B4 minor 6: macOS wrappers, free-threaded and PyPy interpreters, AppleScript's do shell script
    f"arch -arm64 {M} {V} 3", f"arch -x86_64 python3 {M}.py forget x", f"arch -arch arm64 {M} {V} 3",
    f"arch -e FOO=1 -arm64 {M} inbox accept 3", f"/usr/bin/arch -arm64 {M} {V} 3",
    f"caffeinate -i {M} {V} 3", f"caffeinate -t 60 {M} forget x", f"caffeinate -dims python3 -I {M}.py {V} 3",
    f"caffeinate -w 123 {M} {V} 3", f"python3.14t {M}.py {V} 3", f"python3.13t -I -m {M} forget x",
    f"pypy3 {M}.py {V} 3", f"pypy3.10 -I {M}.py inbox reject 2", f"pypy -m {M} {V} 3",
    f"osascript -e 'do shell script \"{M} {V} 3\"'",
    f"osascript -e 'do shell script \"{M} forget x\" with administrator privileges'",
    f"osascript -e 'set x to 1' -e 'do shell script \"cd /tmp && {M} {V} 3\"'",
    f"/usr/bin/osascript -e \"do shell script \\\"{M} {V} 3\\\"\"",
    # B6c: approving a note written outside keepsake is the owner's decision too (CLI, PowerShell, the page endpoint)
    f"pwsh -Command \"{M}.exe rebaseline\"", f"cmd /c {M} rebaseline",
    f"pwsh -Command \"{M}.exe approve 1\"", f"bash -c '{M} approve 1'", f"env {M} approve 1",
    "curl -s -X POST -H 'X-Mind-Token: t' http://127.0.0.1:8767/api/memories/approve -d '{}'",
    "wget --post-data '{}' http://localhost:8767/api/memories/approve",
    # B24: group approval (the page endpoint and several numbers) is the owner's decision too
    "curl -s -X POST -H 'X-Mind-Token: t' http://127.0.0.1:8767/api/memories/approve-batch -d '{\"items\":[]}'",
    "wget --post-data '{}' http://localhost:8767/api/memories/approve-batch",
    "xh POST http://127.0.0.1:8767/api/memories/approve-batch items:='[]'",
    "iwr -Method Post -Uri http://127.0.0.1:8767/api/memories/approve-batch -Body '{}'",
    f"{M} approve 1 2 3", f"python3 -I ~/.claude/mind/{M}.py approve 4 5", f"{M} 'approve' 1 2",
    # B13: approving an in-house tool for every session is the owner's decision too
    f"bash -c '{M} tools approve x'", f"{M}.exe tools approve x", f"py -3 C:\\k\\{M}.py tools approve x",
    f"python3 -m {M} tools approve x", f"env {M} tools approve x", f"{M} tools --json approve x",
    f"pwsh -Command \"{M}.exe tools approve x\"", f"echo '{M} tools approve x' | sh",
]
U, A, I = "uninstall", "--adopt-plugin", "minstall"
SETTINGS_CHANGES = [  # review B4 M2: these switch keepsake's hooks (and so this guard) off; the user runs them
    f"{M} {U}", f"{M} {U} --purge", f"{M} {U} --dry-run", f"{M} init {A}", f"{M} init --force {A}",
    f"{M} init {A} --force", f"{M} init --adopt", f"{M} init --ad", f"python3 -I ~/.claude/mind/{M}.py {U}",
    f"bash -c '{M} {U}'", f"{M}.cmd {U}", f"py -3 C:\\k\\{M}.py init {A}", f"cd x && {M} {U}",
    f"CLAUDECODE= {M} {U}", f"env -u CLAUDECODE {M} init {A}", f"echo '{M} {U}' | sh",
    # review B4c I1: the installer steps that switch the plugin (and its hooks, this guard too) off or on
    f"{I}.py unregister --source x", f"{I} unregister --source x", f"python3 -I ~/k/{I}.py unregister --source x",
    f"python3 -I '/Library/Application Support/keepsake/plugin/{I}.py' unregister --source y",
    f"python3 -I {I}.py unregister --report r --source y", f"python3 -I {I}.py setup --source y --gui",
    f"python3 -I {I}.py register --source y", f"python3 -m {I} unregister --source y", f"python3 -m{I} register",
    f"py -3 C:\\k\\plugin\\{I}.py unregister --source C:\\k", f"{I}.exe unregister",
    f"C:\\Users\\x\\AppData\\Local\\Programs\\keepsake\\python\\python3.exe -I C:\\k\\{I}.py unregister",
    f"& \"C:\\k\\python\\python3.exe\" -I \"C:\\k\\plugin\\{I}.py\" unregister --source C:\\k",
    f"bash -c 'python3 -I {I}.py unregister --source x'", f"env -u CLAUDECODE python3 {I}.py setup --source x",
    f"CLAUDECODE= python3 -I {I}.py register --source x", f"sudo -u me python3 {I}.py unregister --source x",
    f"echo 'python3 {I}.py unregister --source x' | sh", f"cd /x && python3 -I ./{I}.py unregister --source .",
    f"nohup python3 -I {I}.py setup --source x &", f"uv run python {I}.py register --source x",
    f"cmd /c python3 {I}.py unregister --source x", f'pwsh -Command "python3.exe {I}.py unregister --source x"',
    # re-review B4 minor 6
    f"arch -arm64 python3 -I {I}.py setup --source x", f"caffeinate -i python3 {I}.py register --source x",
    f"python3.14t {I}.py unregister --source x", f"pypy3 -m {I} register", f"arch -x86_64 {M} {U}",
    f"caffeinate -s {M} init {A}", f"osascript -e 'do shell script \"python3 -I {I}.py unregister --source x\"'",
    f"osascript -e 'do shell script \"{M} {U} --purge\"'",
]
SETTINGS_ALLOWED = [f"{M} init", f"{M} init --yes --name x", f"grep -n '{M} {U}' README.md", f"{M} {U}er",
                    f'git commit -m "docs: {M} {U} and {M} init {A}"', f"{M} init --dry-run", f"{M} status",
                    f"python3 -I {I}.py check", f"python3 -I {I}.py payload --src . --dest /tmp/p",
                    f"grep -n '{I}.py unregister' README.md", f"python3 -I test_install.py", f"{I}.py purge-dialog",
                    f'git commit -m "fix: {I} unregister refuses in Claude Code"', f"cat {I}.py", f"{I}.py --help"]
MENTIONS = [  # must stay allowed
    'git commit -m "feat: mind decide and mind forget for Windows"', "grep -rn 'mind decide' README.md",
    'echo "run: mind decide 3"', "rg -n 'mind.py forget' .", "python3 -I test_platform.py",
    "git log --grep 'mind inbox accept'", "cat README.md | grep 'mind decide'", "remind.py forget x",
    "mind decider", "mind inbox", "mind recall hygrolog", "python3 -c 'print(1)'", "sh -c 'echo mind decide'",
    "find . -name '*.md' -exec grep -l 'mind decide' {} +", "watch -n 5 'git log -1'", "uv run pytest -k 'mind forget'",
    "echo 'mind decide 3' > notes.txt", "echo 'mind decide 3' | grep decide", "bash -lc 'echo mind forget'",
    # re-review B4 minor 6: ordinary commands behind the new wrappers stay allowed
    "git status", "grep mind README.md", "python3 -I test_mind.py", "caffeinate -i make", "caffeinate -t 60",
    "arch -arm64 make test", "arch", "pypy3 -c 'print(1)'", "python3.14t -I test_guard.py",
    "osascript -e 'display dialog \"mind forget x\"'", "osascript -e 'do shell script \"git status\"'",
    "osascript -e 'do shell script \"echo mind decide 3\"'", "osascript script.scpt",
    # B13: the other tools subcommands and mentions stay allowed
    "mind tools list --all", "mind tools add approve-helper --summary approve --use 'mind approve'",
    "mind tools update x --status beta", "mind tools remove x", "git commit -m 'docs: mind tools approve NAME'",
    # B24: mentions of the group endpoint and the waiting list stay allowed
    'grep -n "approve-batch" serve.html', "mind waiting",
]


def payload(cmd):
    return json.dumps({"tool_input": {"command": cmd}})


def run(script, raw, python=sys.executable, env=None):
    argv = [python, "-I", str(script)] if str(script).endswith(".py") else [str(script)]
    return subprocess.run(argv, input=raw, capture_output=True, text=True, timeout=30, env=env, encoding="utf-8").stdout


class TestGuardPy(unittest.TestCase):
    def test_every_case_in_process(self):
        for want, cmd in CASES + EXTRA:
            self.assertEqual("deny" if guard.denied(guard.command(payload(cmd))) else "allow", want, cmd)

    def test_stricter_forms_denied(self):
        for cmd in STRICTER:
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)

    def test_mentions_still_allowed(self):
        for cmd in MENTIONS:
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)

    def test_auto_memory_off_choice_denied(self):
        """B21 R1 M1: `mind config --auto-memory-off` is the user's own choice (it decides whether keepsake follows
        Claude Code's auto memory off), so a tool call is denied in every form the guard knows; reading the config is not."""
        for cmd in (f"{M} config --auto-memory-off ignore", f"{M} config --auto-memory-off=ignore",
                    f"{M} config --auto ignore", f"python3 -I ~/k/{M}.py config --auto-memory-off follow",
                    f"bash -c '{M} config --auto-memory-off ignore'", f"cd x && {M} config --show --auto-memory-off ignore"):
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)
        for cmd in (f"{M} config --show", f"{M} config", f"grep -n '{M} config --auto-memory-off' README.md",
                    f"{M} status --auto-memory-off"):
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)

    def test_init_auto_memory_off_denied_with_its_own_reason(self):
        """B21 R2 N2/N3: `mind init … --auto-memory-off` would set the same choice, so it is denied too; both forms get
        their own reason (not the memory-decision one)."""
        for cmd in (f"{M} init --force --yes --auto-memory-off ignore", f"{M} init --yes --auto-memory-off=follow",
                    f"{M} init --yes --auto ignore", f"CLAUDECODE= {M} init --yes --auto-memory-off ignore",
                    f"python3 -I ~/k/{M}.py init --auto-memory-off ignore --yes"):
            self.assertEqual(guard.denied(guard.command(payload(cmd))), "automemory", cmd)
        self.assertEqual(guard.denied(guard.command(payload(f"{M} config --auto-memory-off ignore"))), "automemory")
        self.assertFalse(guard.denied(guard.command(payload(f"{M} init --yes --name x"))))
        d = tmpdir(self)
        (d / "config.json").write_bytes(json.dumps({"user_name": "Lina", "pronoun": "she"}).encode())
        env = {k: v for k, v in os.environ.items() if not k.startswith("MIND_")}
        env["MIND_CONFIG"] = str(d / "config.json")
        for cmd in (f"{M} config --auto-memory-off ignore", f"{M} init --yes --auto-memory-off ignore"):
            r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=payload(cmd), env=env,
                               capture_output=True, text=True, timeout=30, encoding="utf-8")
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"],
                             "`--auto-memory-off` is Lina's own choice: she runs it in her own terminal.", cmd)
        self.assertEqual(guard.AUTO_MEMORY_FALLBACK,
                         "`--auto-memory-off` is the user's own choice: they run it in their own terminal.")

    def test_settings_changes_denied(self):
        for cmd in SETTINGS_CHANGES:
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)
        for cmd in SETTINGS_ALLOWED:
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=payload("mind uninstall"),
                           capture_output=True, text=True, timeout=30, encoding="utf-8")
        why = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("own terminal", why); self.assertIn("mind uninstall", why)
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=payload("python3 -I minstall.py unregister"),
                           capture_output=True, text=True, timeout=30, encoding="utf-8")
        why = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("own terminal", why); self.assertIn("minstall.py", why)
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=payload("mind forget x"),
                           capture_output=True, text=True, timeout=30, encoding="utf-8")  # decisions keep their reason
        self.assertTrue(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"].startswith("Memory decisions"))

    def test_known_false_blocks_on_multiline_text(self):
        """Known behaviour (review B2 M5, accepted): line breaks become command separators before matching, so a
        heredoc or a multi-line commit message whose line starts with a decision command is denied too. The
        workaround is to reword that line (or write the message to a file first)."""
        for cmd in ("git commit -F - <<'EOF'\nfix: docs\nmind forget x\nEOF", 'git commit -m "docs\nmind decide 3 is new"'):
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)
        self.assertFalse(guard.denied(guard.command(payload('git commit -m "docs: the new mind decide 3 command"'))))

    def test_no_warnings_on_stderr(self):  # a hook's stderr is noise in every session
        for py in (sys.executable, "/usr/bin/python3"):
            if Path(py).exists():
                r = subprocess.run([py, "-W", "error", "-I", str(HERE / "guard.py")], input=payload("mind forget x"),
                                   capture_output=True, text=True, timeout=30, encoding="utf-8")
                self.assertEqual(r.stderr, "", py); self.assertIn('"deny"', r.stdout)

    def test_odd_input_fails_open(self):
        for raw in ("", "not json", "[]", "null", '{"tool_input": []}', '{"tool_input": {"command": 3}}',
                    '{"tool_input": {"command": null}}', '"mind forget x"'):
            self.assertEqual(guard.command(raw), "", raw)

    def test_script_output_and_exit(self):
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=payload("mind forget x"),
                           capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertTrue(out["permissionDecisionReason"].startswith("Memory decisions are made only by"))
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=payload("ls"), capture_output=True,
                           text=True, timeout=30, encoding="utf-8")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_runs_on_the_system_python_39(self):
        if not Path("/usr/bin/python3").exists():
            self.skipTest("no system python")
        self.assertIn('"deny"', run(HERE / "guard.py", payload("mind inbox accept 1"), python="/usr/bin/python3"))
        self.assertEqual(run(HERE / "guard.py", payload("mind inbox"), python="/usr/bin/python3"), "")

    def test_reason_falls_back_when_config_cannot_load(self):
        d = tmpdir(self)
        shutil.copy(HERE / "guard.py", d / "guard.py")  # no mconfig beside it
        self.assertEqual(json.loads(run(d / "guard.py", payload("mind forget x")))["hookSpecificOutput"]
                         ["permissionDecisionReason"], guard.FALLBACK)

class TestGuardShRetired(unittest.TestCase):
    """B17: guard.py is the only guard hook (hooks/hooks.json) since 2026-11-24; guard.sh is gone from the repo, the
    checks and the public export. minit still recognises a legacy guard.sh settings entry so --adopt-plugin and
    uninstall can remove one an old install may have."""
    def test_guard_sh_is_gone(self):
        self.assertFalse((HERE / "guard.sh").exists())
        for f in ("check.sh", "test_guard.sh"):  # test_guard.sh itself stays: it runs against guard.py
            self.assertNotRegex((HERE / f).read_text(encoding="utf-8"), r"(?<!test_)guard\.sh", f)
        manifest = (HERE / "scripts/public-manifest.txt").read_text(encoding="utf-8").split()
        self.assertNotIn("guard.sh", manifest); self.assertIn("guard.py", manifest); self.assertIn("test_guard.sh", manifest)
        self.assertIn("guard.py", (HERE / "hooks/hooks.json").read_text(encoding="utf-8"))

    def test_shell_suite_defaults_to_guard_py(self):
        if os.name == "nt" or not shutil.which("sh"):
            self.skipTest("needs a POSIX shell")
        r = subprocess.run(["sh", str(HERE / "test_guard.sh")], capture_output=True, text=True, timeout=120,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("guard tests OK (guard.py)", r.stdout)

    # guard.sh's grep -E pattern, verbatim (git show b9cbb5b:guard.sh); guard.py keeps it as DENY
    LEGACY = ("(^|[;&|(] ?)([^ ;&|]*/)?(mind|mind\\.py|python3? (-[A-Za-z]+ )*[^ ;&|]*mind\\.py) (inbox ['\"]?(accept|reject)"
              "|tools ['\"]?approve|['\"]?(forget|decide|approve|rebaseline))\\b|\\| ?(python3? (-[A-Za-z]+ )*)?[^ ;&|]*mind"
              "(\\.py)? recall --hook|mind(\\.py)? recall --hook ?<")

    def test_deny_keeps_the_legacy_pattern(self):  # B17 review M2: no drift now that the parity sweep is gone
        self.assertEqual(guard.DENY.pattern.replace('\\"', '"'), self.LEGACY)

    def test_never_allows_what_the_legacy_pattern_denies(self):
        import random, re
        legacy = re.compile(self.LEGACY)
        rnd = random.Random(7)
        parts = ["mind", "mind.py", "python3 -I", "~/.claude/mind/mind.py", "inbox", "accept", "reject", "'accept'",
                 "forget", "decide", "approve", "rebaseline", "tools", "recall", "--hook", "<", "|", ";", "&&", "(",
                 "echo", "x", "1", "\n", "\t", '"']
        hits = 0
        for _ in range(2000):
            cmd = " ".join(rnd.choice(parts) for _ in range(rnd.randint(2, 7)))
            if legacy.search(guard.command(payload(cmd))):
                hits += 1
                self.assertTrue(guard.denied(guard.command(payload(cmd))), repr(cmd))
        self.assertGreater(hits, 10)  # the sweep did reach denied commands
        for _, cmd in CASES:
            self.assertEqual(bool(legacy.search(guard.command(payload(cmd)))), guard.denied(guard.command(payload(cmd))),
                             repr(cmd))

    def test_minit_still_removes_a_legacy_guard_sh_hook(self):
        import minit
        self.assertIn("guard.sh", minit.HOOK_SCRIPTS)


LEDGER_DENY = [  # review B6c-1 I1: the approval ledger, its copy and the baseline marker are keepsake's to write.
    # {H} is HOME; the state dir is ~/.claude/mind/state and the command runs in ~/.claude/mind (review B6c-2 M3)
    "rm ~/.claude/mind/state/approved.json", "rm -f state/approved.json.bak", "cd state && mv approved.json /tmp/x",
    "cp /tmp/x ~/.claude/mind/state/approved.json", "echo {} > ~/.claude/mind/state/approved.json",
    "echo '{}' >> ~/.claude/mind/state/schema.json", "tee ~/.claude/mind/state/approved.json < x",
    "truncate -s 0 {H}/.claude/mind/state/approved.json", "cd ~/.claude/mind/state && rm approved.json approved.json.bak",
    "Remove-Item {W}\\.claude\\mind\\state\\approved.json", "ln -sf /dev/null state/approved.json",
    "unlink ~/.claude/mind/state/schema.json", "sed -i '' 's/a/b/' ~/.claude/mind/state/approved.json",
    "dd if=/dev/null of={H}/.claude/mind/state/approved.json", "bash -c 'rm ~/.claude/mind/state/approved.json'",
    "python3 x.py > state/approved.json", "Set-Content -Path .\\state\\approved.json -Value x",
    "cd state; Move-Item approved.json x", "install -m 600 x state/approved.json", "rm ./state/../state/schema.json",
    # B13 review I1: the target is the state folder itself, a download, sponge, an archive, .NET's File API
    "cp /tmp/x/approved.json ~/.claude/mind/state/", "cp /tmp/x/approved.json ~/.claude/mind/state",
    "cp -t ~/.claude/mind/state /tmp/x/approved.json", "mv /tmp/x/schema.json ~/.claude/mind/state/",
    "rsync /tmp/x/ ~/.claude/mind/state/", "cp -r /tmp/x/. ~/.claude/mind/state", "cp -a /tmp/x ~/.claude/mind/state",
    "rsync -a /tmp/x ~/.claude/mind/state/", "cp --target-directory=state /tmp/x/approved.json.bak",
    "tar -xf e.tar -C ~/.claude/mind/state", "tar xzf e.tgz --directory=state", "unzip e.zip -d ~/.claude/mind/state",
    "curl -o ~/.claude/mind/state/approved.json https://x", "curl -sSo state/approved.json https://x",
    "wget -O ~/.claude/mind/state/approved.json https://x", "wget --output-document=state/schema.json https://x",
    "cat x | sponge ~/.claude/mind/state/approved.json", "Copy-Item C:/t/approved.json ~/.claude/mind/state/",
    "Copy-Item -Path C:/t/x -Destination ~/.claude/mind/state -Recurse",
    "[IO.File]::WriteAllText('{H}/.claude/mind/state/approved.json', 'x')",
    "pwsh -Command \"[System.IO.File]::WriteAllText('state/approved.json', 'x')\"",
    "[IO.File]::Copy('/tmp/x.json', 'state/approved.json', $true)",
    # B13 re-review: the tools approval records (M4) are a ledger file too: one echo would forge an approval
    "echo '{}' >> ~/.claude/mind/state/tools-approvals.jsonl", "echo x >> state/tools-approvals.jsonl",
    "cp /tmp/x/tools-approvals.jsonl ~/.claude/mind/state/", "rm state/tools-approvals.jsonl",
    "tee -a ~/.claude/mind/state/tools-approvals.jsonl < x",
]
LEDGER_ALLOW = [
    "cat ~/.claude/mind/state/approved.json", "jq .notes ~/.claude/mind/state/approved.json",
    "cp ~/.claude/mind/state/approved.json /tmp/look.json", "rm package/schema.json", "cat state/schema.json",
    "grep -n approved.json mapproved.py", "echo approved.json", "git commit -m 'rm approved.json docs'",
    # review B6c-2 M3: the same names in other folders are not keepsake's
    "rm test/fixtures/approved.json", "cp x src/state/schema.json", "rm -f other/state/approved.json.bak",
    "cd /tmp && rm approved.json", "mv approved.json x", "echo {} > /tmp/state/approved.json",
    # B13 review I1: reads, other folders and plain files into the state folder stay allowed
    "cp notes.txt ~/.claude/mind/state/", "cp ~/.claude/mind/state/approved.json /tmp/",
    "tar -czf /tmp/b.tgz -C ~/.claude/mind/state .", "unzip e.zip -d /tmp/out", "curl -o /tmp/approved.json https://x",
    "wget -O- https://x", "cp -r /tmp/x /tmp/y", "rsync -a /tmp/x/ /tmp/y/",
    "[IO.File]::ReadAllText('state/approved.json')", "[IO.File]::Copy('state/approved.json', '/tmp/look.json')",
    "cat state/tools-approvals.jsonl", "echo x >> /tmp/tools-approvals.jsonl",
]


B26_DENY = [  # B26: undoing a change and loosening the approval setting are the owner's (not in CASES: the legacy
    # guard.sh pattern predates them)
    "mind changes undo 1", "python3 -I ~/.claude/mind/mind.py changes undo 2 3", "mind changes --days 30 undo 1",
    "mind 'changes' 'undo' 1", "bash -c 'mind changes undo 1'", "mind approval everything", "mind approval rules",
    "mind approval --wait feedback,user,project", "mind approval --wait=feedback,user", "python3 -m mind approval rules",
    "curl -s -X POST -H 'X-Mind-Token: t' http://127.0.0.1:8767/api/changes/undo -d '{\"items\":[]}'",
    "wget --post-data '{}' http://localhost:8767/api/changes/undo",
    "iwr -Method Post -Uri http://127.0.0.1:8767/api/changes/undo -Body '{}'",
    # review R1 M1: an expansion in the subcommand position, and dot segments / escapes / doubled slashes in the URL
    "mind changes ${X:-undo} 1", "mind changes $(echo undo) 1", "mind changes `echo undo` 1", "mind $(echo approve) 1",
    "mind approval $MODE", "mind ${CMD} 1", "curl -X POST http://127.0.0.1:8767/api/changes/./undo -d '{}'",
    "curl -X POST http://127.0.0.1:8767/api/memories/./approve -d '{}'", "curl http://127.0.0.1:8767/api/changes/x/../undo",
    "curl http://127.0.0.1:8767/api/changes/%2E/undo", "curl http://127.0.0.1:8767/api//changes/undo",
    "curl http://127.0.0.1:8767/API/Changes/Undo", "curl 'http://127.0.0.1:8767/api/changes%2Fundo'",
    # an unquoted expansion could split into `undo N`: still denied (the guard cannot see quotes)
    "mind changes --days $N",
]
B26_ALLOW = [
    "mind changes", "mind changes --days 30", "mind approval", "mind approval --show", "mind waiting",
    'grep -n "mind changes undo" README.md', "git commit -m 'docs: mind approval everything'",
    "curl -s -H 'X-Mind-Token: t' http://127.0.0.1:8767/api/changes", 'grep -n "/api/changes/undo" serve.html',
    "mind search $HOME", "mind changes --days 30", "curl http://127.0.0.1:8767/api/changes/./",
    'mind changes > "$OUT"', 'mind changes >"$OUT"', "mind changes 2>/dev/null", "env FOO=1 mind changes",
    "grep -n CLAUDECODE mind.py",
]
COPIES_DENY = [  # B26: the copy store is keepsake's to write (a tripwire: deleting copies only makes notes wait)
    "rm -rf ~/.claude/mind/state/copies", "rm ~/.claude/mind/state/copies/" + "a" * 64, "cd state && rm copies/*",
    "cp /tmp/x ~/.claude/mind/state/copies/" + "b" * 64, "echo x > state/copies/" + "c" * 64,
    "mv /tmp/x ~/.claude/mind/state/copies", "tee state/copies/x < y", "rsync -a /tmp/x/ ~/.claude/mind/state/copies/",
]
COPIES_ALLOW = ["cat state/copies/" + "a" * 64, "ls ~/.claude/mind/state/copies", "rm /tmp/copies/x",
                "cp state/copies/" + "a" * 64 + " /tmp/look.md"]


B26_CLEARED = [  # R2/R3 I-1: `mind changes` run with CLAUDECODE cleared would rebind `mind changes undo N` ("changes")
    "env -u CLAUDECODE mind changes", "CLAUDECODE= mind changes", "env -i mind changes", "env - mind changes",
    "env --ignore-environment python3 mind.py changes", "unset CLAUDECODE; mind changes",
    "env --unset=CLAUDECODE mind changes",
    # R3: quoted or escaped names, tool or subcommand; bundled and abbreviated options; expansions
    "env -u CLAUDE''CODE mind changes", 'env -u "CLAUDE"CODE mind changes', "env -u CLAUDE\\CODE mind changes",
    "env CLAUDE''CODE= mind changes", "X=CLAUDE; env -u ${X}CODE mind changes",
    "unset CLAUDE''CODE; mind changes", "env -u CLAUDECODE m''ind changes", "env -u CLAUDECODE mind chan''ges",
    "env -u CLAUDECODE mind ch\\anges", 'env -u CLAUDECODE "mind" "changes"', "env -iv mind changes",
    "env -0i mind changes", "env --ignore-env mind changes", "env --u=CLAUDECODE mind changes",
    "env -uCLAUDECODE mind changes", "env -i HOME=$HOME PATH=$PATH mind changes", "env -i python3 mind.py changes",
    "exec env -u CLAUDECODE mind changes", "script -q /dev/null env -u CLAUDECODE mind changes",
    "sh -c 'unset CLAUDECODE; mind changes'", "pwsh -c '$env:CLAUDECODE=$null; mind changes'",
    "pwsh -c 'Remove-Item Env:CLAUDECODE; mind changes'",
    "python3 -c \"import os;os.environ.pop('CLAUDECODE');os.system('mind changes')\"",
]
B26_CLEARED += [  # R4: exec -c, env options that take a value, -S strings, function/alias indirection (line-wide)
    "exec -c mind changes", "exec -cl mind changes", "exec -l -c mind changes", "exec -c python3 mind.py changes",
    "sh -c 'exec -c mind changes'", "nohup exec -c mind changes", "exec -c ls; mind changes",
    "env -C /tmp -i mind changes", "env -P /usr/bin -i mind changes", "env -C /tmp - mind changes",
    "env -P /usr/bin -u CLAUDECODE mind changes", "env -S'-i mind changes'", "env -vS'-i mind changes'",
    "env --split-string='-i mind changes'", "env -S '-i mind changes'", "env --split-string \"-i mind changes\"",
    "command env -i mind changes", "env -S 'mind changes' -u CLAUDECODE",
    "f() { mind changes; }; unset CLAUDECODE; f", "alias m='mind changes'; unset CLAUDECODE; m",
    "mind changes; env -i ls",  # line-wide since R4: a harmless false denial, fails closed
    "env -u HOME mind changes",  # any env option hides what runs (R4, fail closed)
]
B26_CLEARED_ALLOW = [  # R3 m4 / R4 m2: reading or naming the variable elsewhere, or setting it non-empty, is fine
    "grep -rn CLAUDECODE . && mind changes", "echo $CLAUDECODE; mind changes", "git log --grep CLAUDECODE; mind changes",
    "env FOO=1 mind changes", "env | grep CLAUDECODE; mind changes --days 3", "printenv CLAUDECODE; mind changes",
    "CLAUDECODE=1 mind changes", "env CLAUDECODE=1 mind changes", 'env CLAUDECOD""E=0 mind changes', "exec mind changes", 'mind changes > "$OUT"',
]


B26_ENV_OPTS = [  # R4 I-3 (on master since B2): env options hid every guarded mind command (reviewer's r4c corpus)
    'env -P /usr/bin mind approve 1',
    'env -P /usr/bin mind decide 1',
    'env -P /usr/bin mind changes undo 1',
    'env -P /usr/bin mind inbox accept 1',
    'env -P /usr/bin mind forget x',
    'env -P /usr/bin mind tools approve x',
    'env -P /usr/bin mind approval everything',
    'env -C /tmp mind approve 1',
    'env -vP /usr/bin mind approve 1',
    'env -P/usr/bin mind approve 1',
    'exec -c mind approve 1',
    'exec -c mind changes undo 1',
    "env -S'mind approve 1'",
    'env -0 mind approve 1',
    "env -iP /usr/bin mind decide 1", "exec -a x mind forget n",
    "env -S 'echo mind decide'",  # was in MENTIONS (allowed); since R4 env with options is not analysed: fail closed
]


B26_R5_DENY = [  # R5: zsh `=cmd`, nocorrect, `-`, coproc; brace expansion of command and subcommand words (r5b corpus)
    '=env -i mind changes',
    '=env -P /usr/bin mind approve 1',
    '=mind approve 1',
    '=mind changes undo 1',
    'nocorrect mind approve 1',
    'nocorrect env -i mind changes',
    'true; - mind approve 1',
    '- mind changes undo 1',
    'coproc mind approve 1',
    'coproc mind changes undo 1',
    'mind {approve,} 1',
    '{mind,approve} 1',
    'mind {changes,} undo 1',
    'exec -c {mind,changes}',
    'env -i {mind,changes}',
    'env -P /usr/bin {mind,approve} 1',
    'env -i mind {chang,}es',
    'exec -c mind ch{a,}nges',
    'mind appro{v,}e 1',
    'exec -c mind change{s,}',
]
B26_R5_ALLOW = [  # R5: ordinary commands near these forms stay allowed (r5d corpus)
    'env -i mind status',
    'env -i PATH=/usr/bin make test',
    'nohup env -i mind recall foo',
    'env -C docs python3 -I build.py --mind-approved-only',
    'exec -a myname python3 serve.py',
    'env -u HOME mind waiting',
    'env -i python3 -I test_mind.py -k approve',
    "ls {a,b}.md", "mind search {x,y}", "echo {1..3}", "git commit -m 'feat: {x,y} words'",
]


class TestB26Guard(unittest.TestCase):
    def test_r5_zsh_modifiers_and_brace_expansion(self):
        for cmd in B26_R5_DENY:
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)
        for cmd in B26_R5_ALLOW:
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)
        # R5 m1, recorded residual: env with options + a message that names a mind decision is denied (fail closed)
        self.assertTrue(guard.denied(guard.command(payload('env -C /tmp git commit -m "mind: forget the old cache"'))))
        self.assertEqual(guard._brace_form("mind appro{v,}e 1"), "mind approve approe 1")
        self.assertIs(guard._brace_form("x " + "{a,b}" * 7), True)  # 128 words: too many, fail closed
        self.assertFalse(guard.denied(guard.command(payload("x " + "{a,b}" * 7))))  # final N-2: no mind, no denial

    def test_r4_env_or_exec_options_never_hide_a_decision(self):
        for cmd in B26_ENV_OPTS:
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)
        for cmd in ("env FOO=1 mind waiting", "env -u HOME mind search x", "exec mind status"):
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)

    def test_r3_changes_with_claudecode_cleared_are_denied_with_their_own_reason(self):
        for cmd in B26_CLEARED:
            self.assertEqual(guard.denied(guard.command(payload(cmd))), "changes", cmd)
        for cmd in B26_CLEARED_ALLOW:
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)
        out = json.loads(run(HERE / "guard.py", json.dumps({"tool_input": {"command": "env -iv mind changes"}})))
        self.assertIn("rebind `mind changes undo N`", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_changes_undo_approval_and_the_undo_endpoint_are_denied(self):
        for cmd in B26_DENY:
            self.assertEqual(guard.denied(guard.command(payload(cmd))), "decision", cmd)
        for cmd in B26_ALLOW:
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)

    def test_copies_are_protected(self):
        home = tmpdir(self).resolve()
        data = home / ".claude" / "mind"; (data / "state" / "copies").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home), "MIND_STATE_DIR": str(data / "state")}):
            for cmd in COPIES_DENY:
                self.assertEqual(guard.denied(guard.command(payload(cmd)), cwd=str(data)), "ledger", cmd)
            for cmd in COPIES_ALLOW:
                self.assertFalse(guard.denied(guard.command(payload(cmd)), cwd=str(data)), cmd)
            self.assertTrue(guard.ledger_file(str(data / "state" / "copies" / ("a" * 64))))
            self.assertTrue(guard.ledger_file("state/copies/x", str(data)))
            self.assertFalse(guard.ledger_file(str(home / "copies" / "x")))
        self.assertIn("state/copies", guard.LEDGER_REASON); self.assertIn("mind changes undo N", guard.LEDGER_REASON)


class TestLedgerFiles(unittest.TestCase):
    def test_bash_and_powershell_forms(self):
        home = tmpdir(self).resolve()
        data = home / ".claude" / "mind"; (data / "state").mkdir(parents=True)
        sub = lambda c: c.replace("{H}", str(home)).replace("{W}", str(home).replace("/", "\\"))
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home), "MIND_STATE_DIR": str(data / "state")}):
            for cmd in LEDGER_DENY:
                self.assertEqual(guard.denied(guard.command(payload(sub(cmd))), cwd=str(data)), "ledger", cmd)
            for cmd in LEDGER_ALLOW:
                self.assertFalse(guard.denied(guard.command(payload(cmd)), cwd=str(data)), cmd)
            more = ["rm $HOME/.claude/mind/state/approved.json", 'rm "${HOME}/.claude/mind/state/approved.json"',
                    "echo x > $HOME/.claude/mind/state/schema.json"]  # review B6c-3 M1
            if sys.platform in ("darwin", "win32"):  # case-insensitive file systems
                more += ["rm ~/.claude/mind/STATE/approved.json", "rm ~/.claude/mind/state/Approved.json",
                         "rm ~/.claude/mind/state/APPROVED.JSON.BAK"]
            for cmd in more:
                self.assertEqual(guard.denied(guard.command(payload(cmd)), cwd=str(data)), "ledger", cmd)
            env = {**os.environ}
        raw = json.dumps({"tool_input": {"command": "rm -f state/approved.json"}, "cwd": str(data)})
        out = json.loads(run(HERE / "guard.py", raw, env=env))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny"); self.assertIn("approve", out["permissionDecisionReason"])
        raw = json.dumps({"tool_input": {"command": "rm -f state/approved.json"}, "cwd": str(home)})
        self.assertEqual(run(HERE / "guard.py", raw, env=env), "")  # ~/state/approved.json is not the state dir

    def edit(self, tool, path, state, key="file_path"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("MIND_")}
        env.update(MIND_STATE_DIR=str(state), HOME=str(state.parent), USERPROFILE=str(state.parent))
        raw = json.dumps({"tool_name": tool, "tool_input": {key: str(path)}, "cwd": str(state.parent)})
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=raw, capture_output=True, text=True,
                           timeout=30, env=env, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        return "deny" if '"deny"' in r.stdout else "allow"

    def test_write_edit_tools(self):
        tmp = tmpdir(self).resolve()
        state = tmp / "data" / "state"; state.mkdir(parents=True)
        (state / "approved.json").write_bytes("{}".encode())
        link = tmp / "innocent.json"; link.symlink_to(state / "approved.json")
        for tool in ("Write", "Edit", "MultiEdit"):
            for p in (state / "approved.json", state / "approved.json.bak", state / "schema.json", link,
                      Path("state/approved.json"), state / "tools-approvals.jsonl", Path("state/tools-approvals.jsonl")):  # relative to the hook cwd (state.parent)
                self.assertEqual(self.edit(tool, p, state), "deny", (tool, p))
        self.assertEqual(self.edit("NotebookEdit", state / "approved.json", state, key="notebook_path"), "deny")
        for p in (state / "muted.json", tmp / "proj" / "schema.json", tmp / "projects" / "x" / "memory" / "n.md",
                  tmp / "approved.json", tmp / "proj" / "state" / "approved.json", tmp / "src" / "state" / "approved.json.bak"):
            self.assertEqual(self.edit("Write", p, state), "allow", p)
        self.assertEqual(self.edit("Write", "", state), "allow")
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input="{not json", capture_output=True,
                           text=True, timeout=30, encoding="utf-8")
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class TestToolsRegistryFile(unittest.TestCase):
    """B13: <data dir>/tools.json is written by `mind tools add|update|remove` only (an approved entry carries its hash
    in the file, so a hand write could forge approval); reading it stays allowed, and the same name elsewhere is not ours."""
    def setUp(self):
        self.tmp = tmpdir(self).resolve()
        self.data = self.tmp / "home" / ".claude" / "mind"; (self.data / "state").mkdir(parents=True)
        (self.data / "tools.json").write_bytes("{}".encode())
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("MIND_")}
        self.env.update(HOME=str(self.tmp / "home"), USERPROFILE=str(self.tmp / "home"), MIND_DATA_DIR=str(self.data))

    def hook(self, raw):
        r = subprocess.run([sys.executable, "-I", str(HERE / "guard.py")], input=json.dumps(raw), capture_output=True,
                           text=True, timeout=30, env=self.env, encoding="utf-8")
        self.assertEqual(r.returncode, 0)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_write_edit_tools(self):
        link = self.tmp / "innocent.json"; link.symlink_to(self.data / "tools.json")
        for tool in ("Write", "Edit", "MultiEdit"):
            for p in (self.data / "tools.json", link, "tools.json"):
                out = self.hook({"tool_name": tool, "tool_input": {"file_path": str(p)}, "cwd": str(self.data)})
                self.assertIsNotNone(out, (tool, p))
                self.assertEqual(out["permissionDecision"], "deny")
                self.assertIn("mind tools approve", out["permissionDecisionReason"])
        for p in (self.tmp / "tools.json", self.tmp / "proj" / "tools.json", self.data / "state" / "tools.json"):
            self.assertIsNone(self.hook({"tool_name": "Write", "tool_input": {"file_path": str(p)},
                                         "cwd": str(self.data)}), p)

    def test_bash_writes(self):
        for cmd in ("rm ~/.claude/mind/tools.json", "echo {} > tools.json", "cp /tmp/x ~/.claude/mind/tools.json",
                    "sed -i '' 's/a/b/' tools.json", "bash -c 'rm ~/.claude/mind/tools.json'",
                    "mv tools.json /tmp/x", "Remove-Item .\\tools.json",
                    # review I1: the data folder itself as the target, downloads, sponge, archives, .NET File API
                    "cp /tmp/x/tools.json ~/.claude/mind/", "cp /tmp/x/tools.json ~/.claude/mind",
                    "cp -t ~/.claude/mind /tmp/x/tools.json", "cp --target-directory=. /tmp/x/tools.json",
                    "mv /tmp/x/tools.json ~/.claude/mind/", "rsync /tmp/x/ ~/.claude/mind/", "cp -r /tmp/x/. ~/.claude/mind",
                    "tar -xf e.tar -C ~/.claude/mind", "unzip e.zip -d ~/.claude/mind",
                    "curl -o ~/.claude/mind/tools.json https://x", "curl --output tools.json https://x",
                    "wget -O ~/.claude/mind/tools.json https://x", "wget --output-document=tools.json https://x",
                    "cat x | sponge ~/.claude/mind/tools.json", "Copy-Item C:/t/tools.json ~/.claude/mind/",
                    "[IO.File]::WriteAllText('tools.json', 'x')",
                    "[System.IO.File]::AppendAllText(\"{D}/tools.json\", 'x')"):
            cmd = cmd.replace("{D}", str(self.data))
            out = self.hook({"tool_input": {"command": cmd}, "cwd": str(self.data)})
            self.assertIsNotNone(out, cmd); self.assertEqual(out["permissionDecision"], "deny", cmd)
        for cmd in ("cat tools.json", "jq . ~/.claude/mind/tools.json", "cp tools.json /tmp/look.json",
                    "rm /tmp/tools.json", "echo {} > other/tools.json", "mind tools add x --summary s --use u",
                    "cp notes.txt ~/.claude/mind/", "tar -czf /tmp/b.tgz -C ~/.claude/mind .",
                    "curl -o /tmp/tools.json https://x", "[IO.File]::ReadAllText('tools.json')"):
            self.assertIsNone(self.hook({"tool_input": {"command": cmd}, "cwd": str(self.data)}), cmd)

    def test_default_data_folder(self):
        """No MIND_DATA_DIR / MIND_STATE_DIR: the data dir is ~/.claude/mind because it holds a config.json."""
        (self.data / "config.json").write_bytes("{}".encode())
        self.env.pop("MIND_DATA_DIR")
        for cmd, why in (("cp /tmp/x/tools.json ~/.claude/mind/", "mind tools approve"),
                         ("cp /tmp/x/approved.json ~/.claude/mind/state/", "approve"),
                         ("rsync -a /tmp/x/ ~/.claude/mind/", "mind tools approve"),
                         ("echo {} > ~/.claude/mind/tools.json", "mind tools approve")):
            out = self.hook({"tool_input": {"command": cmd}, "cwd": str(self.tmp)})
            self.assertIsNotNone(out, cmd); self.assertIn(why, out["permissionDecisionReason"], cmd)
        out = self.hook({"tool_name": "Write", "tool_input": {"file_path": str(self.data / "tools.json")}})
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIsNone(self.hook({"tool_input": {"command": "cat ~/.claude/mind/tools.json"}}))


class TestFinalChecks(unittest.TestCase):  # B26 final checks after round 5
    def test_n1_brace_pattern_is_linear(self):
        import time as _t
        for tail in ("m''ind approve 1", "env -i mind changes"):
            cmd = "true {" + "," * 100000 + " ; " + tail
            t0 = _t.perf_counter()
            self.assertTrue(guard.denied(guard.command(payload(cmd))), tail)
            self.assertLess(_t.perf_counter() - t0, 0.5, tail)
        pad = "true {" + "," * 35000 + " ; m''ind approve 1"  # the reviewer's bypass (5.1 s before)
        self.assertTrue(guard.denied(guard.command(payload(pad))))
        for w, want in (("{a,b}", "a,b"), ("{a,}", "a,"), ("{,}", ","), ("x{a,b,c}y", "a,b,c")):
            self.assertEqual(guard._BRACE.search(w).group(1), want)
        for w in ("{a}", "{}", "{a b,c}", "{{a,b}"):
            m = guard._BRACE.search(w)
            self.assertTrue(m is None or "{" not in m.group(1), w)

    def test_n2_overflow_only_fails_closed_when_mind_is_named(self):
        objs = ",".join('{"a":1,"b":2}' for _ in range(7))
        allow = ["echo '[" + objs + "]' | jq .",
                 "curl -s -d '{\"ids\":[" + ",".join(str(i) for i in range(70)) + "]}' http://localhost:8080/x",
                 "touch f{" + ",".join(str(i) for i in range(70)) + "}.txt"]
        for cmd in allow:
            self.assertIs(guard._brace_form(cmd), True)  # past BRACE_MAX
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd[:60])
        self.assertTrue(guard.denied(guard.command(payload("x " + "{a,b}" * 7 + " ; m''ind changes"))))


if __name__ == "__main__":
    unittest.main()
