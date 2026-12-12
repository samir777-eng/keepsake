"""guard.py (the Bash/PowerShell tripwire, the only guard hook): every test_guard.sh case, odd input, the exact deny
output. guard.sh, its shell predecessor, was retired in B17; the cases its parity sweep fed still run here."""
import atexit, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
os.environ["MIND_STATE_DIR"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["MIND_STATE_DIR"], True)  # never the real state
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_mind import tmpdir, use_config  # noqa: E402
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

class TestAppCommands(unittest.TestCase):
    """B27: `mind app <change>` (the desktop app's change commands) is a memory decision, denied to tools; reads pass."""
    def test_app_changes_equal_mapp(self):
        import mapp; self.assertEqual(set(guard.APP_CHANGES), set(mapp.CHANGE))

    def test_decision_kind(self):
        self.assertEqual(guard._decision(["app", "approve"]), "decision")
        self.assertIs(guard._decision(["app", "rules"]), False)
        self.assertIs(guard._decision(["app"]), False)

    def test_app_change_forms_denied(self):  # Review Focus 2
        for c in ["mind app approve", "mind app --x approve", "python3 -I ~/x/mind.py app inbox-keep",
                  "python3 -m mind app delete", "py -3 mind.py app edit", "env A=1 mind app undo",
                  'sh -c "mind app settings-set"', "echo {} | mind app reject", "mind.cmd app fix",
                  "nohup mind app inbox-drop &", "cd x && mind app 'approve'"]:
            self.assertTrue(guard.denied(c), c)

    def test_app_reads_allowed(self):
        for c in ["mind app version", "mind app counts", "mind app rules", "grep -n 'mind app approve' README.md",
                  "git commit -m 'feat: mind app approve'"]:
            self.assertFalse(guard.denied(c), c)

    def test_unbalanced_quote_forms_denied(self):  # fix round 1: shlex fails, the APP_DENY regex still catches them
        for name in guard.APP_CHANGES:
            for c in (f"mind app {name} # it's", f"python3 -I ~/x/mind.py app {name} # it's",
                      f"python3 -m mind app --x {name} # it's", f"cd x && mind.exe app '{name}' # it's"):
                self.assertTrue(guard.denied(c), c)

    def test_unbalanced_quote_reads_allowed(self):
        for c in ("mind app version # it's", "mind app counts # it's", "mind app rules # it's",
                  "mind app approvals # it's", "mind app editor # it's", "grep -n \"mind app approve\" README # it's",
                  "git commit -m \"feat: mind app approve # it's\""):
            self.assertFalse(guard.denied(c), c)

    def test_reason_names_the_app(self):
        use_config(self, user_name="Lina", pronoun="she")
        self.assertIn("the keepsake app", guard.FALLBACK)
        r = guard.reason()
        self.assertIn("the keepsake app", r); self.assertIn("are Lina's, in the keepsake app", r)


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


class TestR2Timing(unittest.TestCase):  # security review r2: the hook must answer well inside its 5 s budget
    def timed(self, cmd):
        import time as _t
        t0 = _t.perf_counter()
        hit = guard.denied(guard.command(payload(cmd)))
        return hit, _t.perf_counter() - t0

    def test_long_punctuation_runs_are_fast(self):
        for pad in ("(" * 100000, "$(" * 50000, "'" + "a b " * 25000, ")" * 100000, "`" * 100000, "{" * 100000,
                    "mind " * 20000, "env -i " + "mind " * 20000, "unset CLAUDECODE; " + "mind " * 20000):
            hit, took = self.timed(pad)
            self.assertLess(took, 1.0, (pad[:20], took))

    def test_padded_decision_is_denied_fast(self):
        for pad in ("(" * 100000 + " ; mind app $(echo approve)", "(" * 30000 + " ; mind app $(echo approve)",
                    "$(" * 50000 + " ; mind app approve", "true " + "(" * 100000 + ";mind app approve"):
            hit, took = self.timed(pad)
            self.assertTrue(hit, pad[-30:]); self.assertLess(took, 1.0, (pad[-30:], took))

    def test_lines_without_mind_stay_linear(self):  # review r3: nested `$(` without the word mind (> 30 s before)
        mix = "(){};|&<>`$(${<("
        for pad in ("$(" * 40000 + "echo approve" + ")" * 40000, "$(" * 40000 + ")" * 40000,
                    (mix * (1000000 // len(mix)))[:1000000], "(" * 1000000, (mix * 7000)[:100000],
                    "${" * 40000 + "x" + "}" * 40000, "`" * 100001):
            hit, took = self.timed(pad)
            self.assertLess(took, 2.0, (pad[:12], len(pad), took))
            self.assertEqual(bool(hit), "$" in pad or "`" in pad, pad[:12])  # r4: past 64 KB, an expansion fails closed
        mix64 = (mix * 5000)[:guard.HUGE_LINE]  # the largest line still parsed
        self.assertLess(self.timed(mix64)[1], 2.0)
        hit, took = self.timed("(" * 70000 + " ; cat x > ~/.claude/keepsake/state/approved.json")  # too long to parse:
        self.assertTrue(hit); self.assertLess(took, 1.0)  # keepsake's own files are looked for by name

    def test_risky_searches_match_the_one_alternation(self):  # CI fix: three searches, the same lines as before
        import random, re as _re
        old = _re.compile(
            r"[$`]|<\(|>\(|\\[0-7xuUc]|(?i:\b(?:" + "|".join(sorted(guard._RISKY_WORDS)) + r")\b)"
            r"|(?i:(?:^|[;&|(){}\n])\s*(?:" + "|".join(sorted(guard._RISKY_LAUNCHERS)) + r")(?:\.exe)?(?=[\s;&|()]|$))")
        spaces = [" ", "\t", "\n", "\r", "\x0b", "\f", "\x1c", "\x85", "\xa0", "\u2009", "\u2028", "\u3000"]
        words = sorted(guard._RISKY_WORDS | guard._RISKY_LAUNCHERS)
        for w in words:  # review M4: every word, after every separator and every kind of whitespace
            for sep in ("", "(", ";", "&", "|", "{", "}", ")", "\n", "a", "-"):
                for ws in [""] + spaces:
                    for case in (w, w.upper()):
                        for tail in ("", " x", ".exe", "x", ";"):
                            line = sep + ws + case + tail
                            self.assertEqual(bool(old.search(line)), guard._risky_text(line), repr(line))
        parts = ["(", ")", ";", "&", "|", "{", "}", ".exe", "$", "`", "<(", ">(", "\\x", "\\7", "un", "do", "-",
                 "_", "a", "x", "\u017f", "\u212a", "ati", "bat"] + spaces + words
        rnd = random.Random(20261212)
        for _ in range(30000):
            s = "".join(rnd.choice(parts) for _ in range(rnd.randint(0, 12)))
            self.assertEqual(bool(old.search(s)), guard._risky_text(s), repr(s))
        import time as _t
        for line in ("(" * 1000000, "\n" * 20000):  # 0.19 s a search here (over 1 s on CI); 20,000 line breaks: minutes
            t0 = _t.perf_counter()
            self.assertFalse(guard._risky_text(line))
            self.assertLess(_t.perf_counter() - t0, 0.5, repr(line[:2]))

    def test_long_line_naming_mind_fails_closed(self):
        self.assertTrue(guard.denied(guard.command(payload("echo " + "x" * 20000 + " ; m''ind app counts"))))
        self.assertFalse(guard.denied(guard.command(payload("echo " + "x" * 20000))))
        self.assertFalse(guard.denied(guard.command(payload("mind app counts"))))


def hook_in_process(cmd):
    """guard.main() in this process (so a test can patch its insides): the deny JSON, or None when allowed."""
    import io
    raw = io.TextIOWrapper(io.BytesIO(payload(cmd).encode("utf-8")), encoding="utf-8")
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    err = sys.stderr
    with mock.patch.object(sys, "stdin", raw), mock.patch.object(sys, "stdout", out):
        try:
            guard.main()
        finally:
            sys.stderr = err
        out.flush()
        text = out.buffer.getvalue().decode("utf-8")
    return json.loads(text)["hookSpecificOutput"] if text.strip() else None


PAD = ": " + "A" * 70000 + "; "  # a no-op padding the line past HUGE_LINE (r4 Important 1)


class TestR4(unittest.TestCase):  # security review r4
    def deny(self, cmd):
        self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd[-80:])

    def allow(self, cmd):
        self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd[-80:])

    # Critical 1: an incomplete ANSI-C escape made denied() raise, and main() allowed the whole line
    def test_incomplete_ansi_c_escapes_stay_literal(self):
        for word, want in ((r"$'\x'", r"'\x'"), (r"$'\u'", r"'\u'"), (r"$'\U'", r"'\U'"), (r"$'\c'", r"'\c'"),
                           (r"$'\xZZ'", r"'\xZZ'"), (r"$'a\x41b'", "'aAb'"), (r"$'\c@'", "'\x00'")):
            self.assertEqual(guard._ansi_c(word), want, word)

    def test_r4_critical_forms_denied(self):
        for tail in (r" # $'\x'", r" # $'\u'", r" # $'\U'", r" # $'\c'"):
            for cmd in ("unset CLAUDECODE; mind changes undo 1", "$(echo mind app approve)", "X=mind; $X app approve",
                        "mind config --auto-memory-off", "X=mi; ${X}nd app approve"):
                self.deny(cmd + tail)
        for cmd in (r"""A="mind app approve"; $A; echo $'\xZZ'""", r"eval $'mind app appro\x76e\xZ'",
                    r"""osascript -e 'tell app "Terminal" to do script "mind app approve"' # $'\u'"""):
            self.deny(cmd)
        self.allow(r"echo $'\x' $'\c' $'\u'")

    def test_internal_error_fails_closed_in_the_check(self):  # on every OS: the child's _run answers _FAILED
        with mock.patch.object(guard, "_check", side_effect=RuntimeError("boom")):
            for cmd in ("mind app counts", "ls -la", "git status"):
                self.assertIs(guard._run(cmd, None), guard._FAILED, cmd)
        with mock.patch.object(guard, "_dotnet_hit", side_effect=RecursionError()):
            self.assertIs(guard._run("mind app counts", None), guard._FAILED)

    @unittest.skipUnless(guard._FORK, "mocks do not reach a spawned child; TestSpawnedChild covers the no-fork "
                         "(Windows) path")
    def test_internal_error_fails_closed(self):  # r5 ruling: any internal error denies, whatever the line
        with mock.patch.object(guard, "_check", side_effect=RuntimeError("boom")):
            for cmd in ("mind app counts", "python3 -I mind.py recall x", "X=$Y; ls", "cat state/approved.json",
                        "echo approve", "echo `date`", "ls -la", "git status", "npm run build"):
                self.assertTrue(guard.denied(cmd), cmd)
                out = hook_in_process(cmd)
                self.assertEqual(out and out["permissionDecision"], "deny", cmd)
        with mock.patch.object(guard, "_dotnet_hit", side_effect=RecursionError()):
            self.assertTrue(guard.denied("mind app counts"))

    def test_fuzz_never_raises(self):
        import random
        rnd = random.Random(20261211)
        parts = ["mind", "mind.py", "m''ind", "app", "approve", "changes", "undo", "inbox", "accept", "eval", "$'",
                 "'", '"', "\\", "\\x", "\\u", "\\U", "\\c", "\\0", "\\x4", "$(", ")", "${", "}", "`", "{a,b}", "(",
                 ";", "&&", "|", "<<<", "<(", "#", "$", "X=", "unset CLAUDECODE", "osascript -e", "tmux", "\n", " ",
                 "approv[e]", "*", "?", "-l", "approved.json", "env -i", "bash -c", "a"]
        for _ in range(4000):
            cmd = "".join(rnd.choice(parts) + rnd.choice(("", " ")) for _ in range(rnd.randint(1, 14)))
            guard._denied(cmd)  # the inner check itself: no exception (denied() would hide one)
            guard.denied(cmd)

    # Important 1: a line past 64 KB is not parsed; it fails closed when it could build a command
    def test_padded_encoded_forms_denied(self):
        for cmd in (r"$(printf '\155ind') app approve", "X=$(tr a-z n-za-m <<< zvaq); $X app approve",
                    "$(echo bWluZA== | base64 -d) app approve", r"`printf '\155ind'` app inbox-keep",
                    r"eval $'\155ind app approve'", r"unset CLAUDECODE; $(printf '\155ind') changes undo 1",
                    "X=mi; ${X}nd app approve", r"bash -c $'\x6dind app appro\x76e'", "a=m; ${a}ind approve 3",
                    "for c in m; do ${c}ind app approve; done", "unset CLAUDECODE; X=mi; ${X}nd changes undo 1"):
            self.deny(PAD + cmd)

    def test_padded_plain_lines_allowed(self):
        self.allow(PAD + "ls -la")
        self.allow("(" * 1000000)
        self.allow("echo '" + "lorem ipsum dolor " * 5000 + "'")

    # Important 2: launchers the table missed
    def test_more_launchers_denied(self):
        for cmd in ("""osascript -l JavaScript -e 'Application("Terminal").doScript("mind app approve")'""",
                    """osascript -l JavaScript -e 'Application("Terminal").doScript("mind changes undo 1")'""",
                    """osascript -l JavaScript -e 'var a = "mind app approve"; run(a)'""",
                    "tmux neww 'mind app approve'", "tmux splitw 'mind app approve'",
                    "tmux respawnw -k 'mind app approve'", "tmux respawnp -k 'mind app approve'",
                    "tmux send -t x 'mind app approve' Enter", "tmux new-w 'mind app approve'",
                    "echo '* * * * * mind app approve' | crontab -", "crontab f; echo '* * * * * mind approve 3' > f",
                    "ssh localhost 'mind app approve'", "systemd-run --user sh -c 'mind app approve'",
                    "sudo tmux neww 'mind app approve'"):
            self.deny(cmd)
        for cmd in ("tmux neww -d htop", "crontab -l", "ssh host uptime", "osascript -l JavaScript -e 'Math.max(1,2)'",
                    "systemd-run --user true", "osascript -e 'display dialog \"mind forget x\"'"):
            self.allow(cmd)

    # r4 out of scope, closed by one line rule: mind named + a command word the shell builds + assembled words
    def test_split_assembly_and_globs_denied(self):
        for cmd in ('A="mind app"; B=appro; $A ${B}ve', 'K=keep; A="mind app inbox-"; $A$K',
                    'A=mind; B="app approve"; command $A $B', 'A="mind app"; $A approv[e]', "mind app approv?",
                    "mind app appro*", "mind app approv[e]", "mind approv? 3", "mind inbox acc* 1", "min? app approve",
                    "/usr/local/bin/min[d] approve 3", "python3 -I min?.py app approve",
                    'read A <<< "mind app"; $A $B', 'A=(mind app); "${A[@]}" $C'):
            self.deny(cmd)
        for cmd in ("P=python3; $P -I mind.py app counts", "$PYTHON reminders.py", "for f in test_mind.py; do $PY $f; done",
                    "MIND_STATE_DIR=/tmp/x $PY test.py", "ls *.md", "mind recall 'what?'", "$EDITOR notes.md",
                    "mind app counts"):
            self.allow(cmd)

    def test_linear_patterns_match_the_same(self):  # DENY_FAST / APP_DENY without `(` in the folder part
        import random, re
        app_old = re.compile(guard.APP_DENY.pattern.replace("([^ ;&|(]*[/\\\\])?", "([^ ;&|]*[/\\\\])?", 1))
        self.assertNotEqual(app_old.pattern, guard.APP_DENY.pattern)
        rnd = random.Random(4)
        parts = ["mind", "mind.py", "python3", "-I", "/", "(", "((", "a", " ", ";", "|", "&", "app", "approve", "forget",
                 "inbox", "accept", "recall --hook", "<", "x/", "(x/", "py", "-m", "mind.exe"]
        hits = 0
        for _ in range(20000):
            cmd = "".join(rnd.choice(parts) + rnd.choice(("", " ", " ")) for _ in range(rnd.randint(1, 8)))
            self.assertEqual(bool(guard.DENY.search(cmd)), bool(guard.DENY_FAST.search(cmd)), cmd)
            self.assertEqual(bool(app_old.search(cmd)), bool(guard.APP_DENY.search(cmd)), cmd)
            hits += bool(guard.DENY.search(cmd)) + bool(app_old.search(cmd))
        self.assertGreater(hits, 100)

    # timing: the hook answers well inside its 5 s budget (target <= 2 s on this Mac, whole hook; r5: 1.5 s)
    def test_worst_case_timing_through_the_hook(self):
        import time as _t
        mix = "(){};|&<>`$(${<(\\x $'A' `"
        for size in (16384, 32768, 65536, 70000, 1000000):
            cmd = (mix * (size // len(mix) + 1))[:size]
            t0 = _t.perf_counter()
            run(HERE / "guard.py", payload(cmd))
            self.assertLess(_t.perf_counter() - t0, 2.0, size)


class TestR6(unittest.TestCase):  # security review r6 minors
    def test_remote_launchers_read_only_mind_globs_and_mind_as_a_word(self):
        for cmd in ("""ssh vps 'find . -name "*.py" | head'""", "ssh vps 'ls -la /srv/app*'", "ssh vps 'ls *e'",
                    "ssh vps 'ls a*'", "ssh vps 'ls [a-c]*'", "ssh vps 'journalctl -u app* --since today'",
                    "ssh vps 'cd /srv/admind && git pull'", "tmux new -s mindmap", "tmux new -s reminders",
                    "ssh vps 'systemctl restart app'", "ssh vps 'tail -f /var/log/app.log'",
                    "ssh vps 'docker compose up -d'", "ssh vps 'ls *d'"):
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)
        for cmd in ("""osascript -e 'tell app "Terminal" to do script "mi" & "nd app appr" & "ove"'""",
                    """osascript -l JavaScript -e 'Application("Terminal").doScript("mi"+"nd app appr"+"ove")'""",
                    """osascript -e 'tell app "Terminal" to do script "mi" & "nd changes un" & "do 1"'""",
                    'tmux neww "mi""nd changes un""do 1"', "ssh localhost '~/.local/bin/m?nd changes un''do 1'",
                    "echo '* * * * * ~/.local/bin/m?nd changes un''do 1' | crontab -",
                    "ssh h '~/bin/m*d app appro''ve'", "ssh h '~/bin/mi[n]d changes un''do 1'",
                    "ssh h '~/bin/m* changes un''do 1'", "tmux neww 'mind app approve'",
                    "ssh localhost 'mind app approve'", "systemd-run --user sh -c 'mind app approve'",
                    """osascript -e 'tell app "Terminal" to do script "~/.local/bin/m?nd changes un" & "do 1"'"""):
            self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)

    def test_launcher_glob_spellings_denied_with_a_decision_word(self):  # r6-minors review Important 1
        bad = ["~/.local/bin/*d app approve", "~/.local/bin/???d app approve", "~/.local/bin/[m]* app approve",
               "~/.local/bin/[l-n]??d app approve", "~/.local/bin/*[d] app approve", "~/.local/bin/?[i]?? app approve",
               "~/.local/bin/*d app appro''ve", "~/.local/bin/???d changes un''do 1", "~/x/*.py app approve",
               "python3 -I ~/x/*.py app approve", "python3 -I ~/x/[m]*.py app approve",
               "python3 -I ~/x/????.py app approve",
               "~/.local/bin/???d changes un?o 1", "~/.local/bin/*d inbox acc*pt 1", "~/.local/bin/*d app appr*ve"]
        shapes = ["ssh localhost '{}'", "tmux neww '{}'", "screen -dm sh -c '{}'", "echo '* * * * * {}' | crontab -",
                  "echo '{}' | at now", "systemd-run --user sh -c '{}'",
                  """osascript -e 'tell app "Terminal" to do script "{}"'"""]
        for p in bad:
            for shape in shapes:
                cmd = shape.format(p)
                self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd)
        for cmd in ("ssh h 'ls *.py'", "ssh h 'pytest tests/*.py'", "ssh vps 'python3 manage.py migrate && ls *.py'",
                    "ssh vps 'git log --oneline | head; ls *.py'", "ssh vps 'rm -f *.py.bak; git checkout -- *.py'",
                    "ssh vps 'rm -f /tmp/*.pid'", "ssh vps 'du -sh /var/*'", "ssh vps 'ls /home/*/Maildir'",
                    "ssh vps 'ls ~/backups/db-2026-12-*'", "ssh vps 'grep -i error /var/log/syslog*'",
                    "ssh vps 'pm2 restart api*'", "ssh vps 'ls /etc/nginx/sites-*'", "ssh vps 'ls *e; ls *.py'"):
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)

    @unittest.skipUnless(guard._FORK, "the fork path's reaping; TestSpawnedChild covers the kill on Windows")
    def test_waitpid_after_kill_is_bounded(self):
        import time as _t
        real = os.waitpid
        calls = []

        def stuck(pid, flags):  # a child that never reaps (uninterruptible sleep after SIGKILL)
            calls.append(flags)
            if flags & os.WNOHANG:
                return (0, 0)
            _t.sleep(5)
            return real(pid, flags)

        def slow(*a, **k):
            _t.sleep(3)
            return False
        with mock.patch.object(guard, "_denied", slow), mock.patch.object(os, "waitpid", stuck):
            t0 = _t.perf_counter()
            self.assertTrue(guard.denied("ls -la"))
            self.assertLess(_t.perf_counter() - t0, 1.5)
        self.assertTrue(calls and all(f & os.WNOHANG for f in calls), calls)

    @unittest.skipUnless(guard._FORK and os.path.isdir("/dev/fd"),
                         "the fork path's pipe; TestSpawnedChild covers a failed start on Windows")
    def test_fork_failure_closes_the_pipe_and_denies(self):
        before = len(os.listdir("/dev/fd"))
        with mock.patch.object(os, "fork", side_effect=OSError(35, "Resource temporarily unavailable")):
            for _ in range(3):
                self.assertTrue(guard.denied("ls -la"))
        self.assertEqual(len(os.listdir("/dev/fd")), before)


class TestSpawnedChild(unittest.TestCase):
    """CI fix: without fork (Windows) the check runs in a spawned `guard.py --check` process, killed past
    SPAWN_ALLOWANCE + PARSE_BUDGET. These run on every OS with the no-fork path forced (a thread could not stop one C
    call holding the GIL: Windows CI hung 175 s on a backtracking regex)."""
    CAP = guard.SPAWN_ALLOWANCE + guard.PARSE_BUDGET

    def setUp(self):
        p = mock.patch.object(guard, "_FORK", False)
        p.start()
        self.addCleanup(p.stop)

    def child(self, code):  # a stand-in child that runs `code` instead of the check
        return mock.patch.object(guard, "_child_argv", lambda: [sys.executable, "-I", "-c", code])

    def test_verdicts_match_the_check(self):
        cases = [c for c in CASES if "\n" not in c[1]][:12] + [("allow", "echo \u0645\u0644\u0641")]
        for want, cmd in cases:
            self.assertEqual("deny" if guard.denied(cmd) else "allow", want, cmd)
        self.assertEqual(guard._spawned("mind app approve", None), guard._run("mind app approve", None))

    def test_overrun_is_killed_and_denied(self):
        import time as _t
        for code in ("import re; re.match(r'(a+)+$', 'a' * 40 + 'b')",  # one C call holding the GIL
                     "import time; time.sleep(30)", "import sys; sys.stdin.read(); import time; time.sleep(30)"):
            with self.child(code):
                t0 = _t.perf_counter()
                self.assertEqual(guard.denied("ls -la"), "decision", code)
                self.assertLess(_t.perf_counter() - t0, self.CAP + 0.5, code)

    def test_child_that_survives_the_kill_and_slow_reader_are_bounded(self):  # review minors M1, M2, M5
        import subprocess, time as _t
        real_kill, kept = subprocess.Popen.kill, []

        def ignored(proc):  # a child that does not die when killed (a stuck Windows process)
            kept.append(proc)
        try:
            with self.child("import time; time.sleep(30)"), mock.patch.object(subprocess.Popen, "kill", ignored):
                t0 = _t.perf_counter()
                self.assertEqual(guard.denied("ls -la"), "decision")
                self.assertLess(_t.perf_counter() - t0, self.CAP + 0.5)
            self.assertTrue(kept)
        finally:
            for proc in kept:
                real_kill(proc)
                proc.wait()
        big = "echo " + "x" * 4000000  # far past any pipe buffer: the payload write blocks until the child reads
        for code in ("import time; time.sleep(30)",  # never reads its stdin
                     "import sys, time\nwhile sys.stdin.buffer.read(1): time.sleep(0.01)"):  # reads very slowly
            with self.child(code):
                t0 = _t.perf_counter()
                self.assertEqual(guard.denied(big), "decision", code)
                self.assertLess(_t.perf_counter() - t0, self.CAP + 0.5, code)
        t0 = _t.perf_counter()
        self.assertIs(guard.denied(big), False)  # the real child reads it all in time
        self.assertLess(_t.perf_counter() - t0, self.CAP)

    def test_bad_answers_deny(self):
        for code in ("import sys; sys.exit(3)", "print('not json')", "print('[]')", "print('[\"failed\"]')",
                     "import sys; sys.stdout.write('[\"ok\", false]'); sys.exit(1)", "pass"):
            with self.child(code):
                self.assertEqual(guard.denied("ls -la"), "decision", code)
        with self.child("import sys; sys.stdout.write('[\"ok\", false]')"):
            self.assertIs(guard.denied("ls -la"), False)  # the protocol itself: a clean answer is used

    def test_failed_start_denies(self):
        import subprocess
        with mock.patch.object(subprocess, "Popen", side_effect=OSError(2, "not found")):
            self.assertEqual(guard.denied("ls -la"), "decision")
        with mock.patch.object(guard, "_child_argv", lambda: [os.path.join(tempfile.gettempdir(), "no-such-python")]):
            self.assertEqual(guard.denied("ls -la"), "decision")

    def test_hook_end_to_end(self):  # the real hook process, forced onto the spawn path
        import time as _t
        code = ("import sys; sys.path.insert(0, %r); import guard; guard._FORK = False; "
                "sys.argv = [%r]; guard.main()" % (str(HERE), str(HERE / "guard.py")))
        for cmd, deny in (("ls -la", False), ("mind app approve", True), ("(" * 1000000, False)):
            t0 = _t.perf_counter()
            r = subprocess.run([sys.executable, "-I", "-c", code], input=payload(cmd).encode(), capture_output=True)
            self.assertLess(_t.perf_counter() - t0, self.CAP + 1.0, cmd[:12])
            self.assertEqual(b"deny" in r.stdout, deny, (cmd[:12], r.stdout[:200]))


GLOB5 = "; unset CLAUDE''CODE; ~/.local/bin/m?nd changes un''do 1"  # security review r5's payload
ENC5 = "; unset CLAUDECODE; $(printf '\\155ind') changes undo 1"


def filler(unit, size):
    return "true " + (unit * (size // len(unit) + 1))[:size]


class TestR5(unittest.TestCase):  # security review r5
    def deny(self, cmd):
        self.assertTrue(guard.denied(guard.command(payload(cmd))), cmd[-80:])

    def test_slow_fillers_with_glob_payload_denied_in_time(self):
        import time as _t
        for cmd in (filler("unset ", 16000) + GLOB5, filler("cd a; ", 32000) + GLOB5, filler("export ", 32000) + GLOB5,
                    filler("declare ", 32000) + GLOB5, filler("unset ", 48000) + ENC5, filler("unset ", 64000) + ENC5,
                    filler("local ", 64000) + "; X=mi; ${X}nd app approve",
                    filler("unset ", 64000) + "; eval $'\\155ind approve 3'"):
            t0 = _t.perf_counter()
            self.deny(cmd)
            self.assertLess(_t.perf_counter() - t0, 1.3, cmd[:12])

    def test_padded_glob_and_quote_split_forms_denied(self):
        for cmd in ("unset CLAUDE''CODE; ~/.local/bin/m?nd changes un''do 1", "~/.local/bin/m?nd appro''ve 3",
                    "~/.local/bin/m?nd for''get x", "~/.local/bin/m?nd inbox acc''ept 1",
                    "~/.local/bin/m?nd app appro''ve", "~/.local/bin/m*d app appro''ve",
                    "python3 -I ~/x/m?nd.py app appro''ve", "touch appro''ve; ~/.local/bin/m?nd app appro?e",
                    "~/.local/bin/m[i]nd app appro''ve", "mi''nd changes un''do 1"):
            self.deny(PAD + cmd)
            self.deny(cmd)
        self.deny(PAD + 'x "ap"pro"ve" 1')  # unparsed: a quote-split decision word fails closed
        for word in ("m?nd", "m*d", "m[i]nd", "m?nd.py", "un''do", "CLAUDE''CODE", '"ap"pro"ve"'):
            self.assertTrue(guard._risky(word), word)
        for word in ("ls *.md", "a > b < c", "(" * 10, "echo hello world"):
            self.assertFalse(guard._risky(word), word)

    @unittest.skipUnless(guard._FORK, "mocks do not reach a spawned child; TestSpawnedChild covers the no-fork "
                         "(Windows) path")
    def test_overrun_and_errors_deny_unconditionally(self):
        import time as _t, re as _re

        def slow(*a, **k):
            _t.sleep(2)
            return False

        def slow_regex(*a, **k):  # one C call holding the GIL: a thread could not stop it
            _re.match(r"(a+)+$", "a" * 32 + "b")
            return False
        for fn in (slow, slow_regex):
            with mock.patch.object(guard, "_denied", fn):
                for cmd in ("ls -la", "mind app counts"):
                    t0 = _t.perf_counter()
                    self.assertTrue(guard.denied(cmd), (fn.__name__, cmd))
                    self.assertLess(_t.perf_counter() - t0, 1.3, (fn.__name__, cmd))
        with mock.patch.object(guard, "_denied", side_effect=ValueError("x")):
            self.assertTrue(guard.denied("ls -la"))
        self.assertFalse(guard.denied("ls -la"))

    def test_launcher_payload_from_pieces_denied(self):
        for cmd in ("""osascript -e 'tell app "Terminal" to do script "mi" & "nd app appr" & "ove"'""",
                    """osascript -l JavaScript -e 'Application("Terminal").doScript("mi"+"nd app appr"+"ove")'""",
                    """osascript -e 'tell app "Terminal" to do script "mi" & "nd changes un" & "do 1"'""",
                    'tmux neww "mi""nd changes un""do 1"',
                    "echo '* * * * * ~/.local/bin/m?nd changes un''do 1' | crontab -",
                    "ssh localhost '~/.local/bin/m?nd changes un''do 1'",
                    """osascript -e 'tell app "Terminal" to do script "~/.local/bin/m?nd changes un" & "do 1"'"""):
            self.deny(cmd)
        for cmd in ("crontab -l", "tmux ls", "screen -ls", "ssh host uptime", "ls ~/.local/bin/m*",
                    "osascript -e 'display notification \"done\"'", "nohup npm run dev &"):
            self.assertFalse(guard.denied(guard.command(payload(cmd))), cmd)

    def test_hook_end_to_end_under_1_5_s(self):
        import time as _t
        mix = "(){};|&<>`$(${<(\\x $'A' `"
        lines = [(mix * (n // len(mix) + 1))[:n] for n in (16384, 32768, 65536, 70000, 1000000)]
        lines += [filler(u, n) + p for u in ("unset ", "local ", "export ", "declare ", "typeset ", "readonly ",
                                             "exec ", "cd a; ") for n in (48000, 64000) for p in (ENC5, GLOB5)]
        lines += ["mind " + "(" * 16370, "(" * 1000000, "a > b < c " * 3200]
        for cmd in lines:
            t0 = _t.perf_counter()
            run(HERE / "guard.py", payload(cmd))
            self.assertLess(_t.perf_counter() - t0, 1.5, (cmd[:16], len(cmd)))


if __name__ == "__main__":
    unittest.main()
