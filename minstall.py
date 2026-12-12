"""minstall: the steps the installer wizards share (Windows Inno Setup, macOS .pkg). Stdlib only.

Both installers put a clean, code-only copy of keepsake (the "payload", built by `payload`) in a fixed folder and then
run this file from there with a Python they found or bundled:

  python3 -I minstall.py payload --src REPO --dest DIR   build time: copy the code files only (never data); the
                                                         shipped README.md is docs/README-user.md
  python3 -I minstall.py check                           Python >= 3.9 with sqlite3 FTS5 (exit 1 otherwise)
  python3 -I minstall.py python-plan --private DIR       Windows: the private Python first / last / not on PATH
  python3 -I minstall.py setup --source DIR [--answers FILE] [--ollama] [--gui] [--report FILE]
                               [--later FILE] [--budget SECONDS]
                                                         ollama (optional) -> `mind init` -> plugin registration
  python3 -I minstall.py finish --later FILE [--gui]     macOS, detached: Ollama when asked, then the last dialog
  python3 -I minstall.py register --source DIR           marketplace add + plugin install with the `claude` CLI
                                                         (an upgrade: marketplace update + plugin update)
  python3 -I minstall.py unregister --source DIR         plugin uninstall + marketplace remove (only ours), old hooks off
  python3 -I minstall.py purge-dialog                    asks in a native dialog, then deletes keepsake's data files

Exit codes: 0 done; 3 done, but a step is left for the user (the report prints the exact commands); 1 failed; 2 bad
arguments. Every message goes to stdout and, with --report, is appended to that file (the wizards show it).
Nothing here deletes memory notes, the vault or the backup repository, and nothing is downloaded except through
the system's package manager (winget / Homebrew) when the user ticked "install Ollama".
"""
import argparse, json, os, shutil, subprocess, sys, time
from pathlib import Path
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir; minit lives beside us

MARKETPLACE = "keepsake"
PLUGIN_ID = "keepsake@keepsake"
DEV_PLUGIN_ID = "keepsake@keepsake-dev"  # scripts/dev-install.sh
MIN_PYTHON = (3, 9)
CLAUDE_TIMEOUT = 180
# The payload: exactly the files the plugin runs. Tests, eval data, plans, reports and every data file stay out.
PAYLOAD_FILES = (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json", "bin/mind",
                 "bin/mind.cmd", "guard.py", "mapp.py", "mapproved.py", "mcapture.py", "mconfig.py", "mconflicts.py", "mcp_server.py", "mexport.py",
                 "mind.py", "mindex.py", "minit.py", "minstall.py", "mmiss.py", "mplatform.py", "mserve.py", "mstate.py",
                 "mtimeline.py", "moffload.py", "mtools.py", "mversion.py", "mgraph.py", "mgraph_extract.py",
                 "serve.html", "README.md", "LICENSE", "NOTICE", "licenses/LICENSE-graphify-MIT.txt",
                 "licenses/LICENSE-networkx-BSD3.txt", "VERSION")
PAYLOAD_GLOBS = ("skills/*/SKILL.md",)
# shipped path -> source path, where they differ: users get a generic README, never the owner's dev README (B4c I4)
PAYLOAD_SOURCES = {"README.md": "docs/README-user.md"}
EXECUTABLE = ("bin/mind",)


class Report:
    """Lines for the user: printed, and appended to --report so the wizard can show them on its last page. A new
    report file starts with a UTF-8 BOM when bom (Windows), so Inno Setup reads a non-ASCII name as UTF-8."""
    def __init__(self, path=None, out=None, bom=False):
        self.path, self.out, self.lines, self.bom = (Path(path) if path else None), out or print, [], bom

    def __call__(self, line=""):
        self.lines.append(line)
        self.out(line)
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                new = not self.path.exists() or self.path.stat().st_size == 0
                with open(self.path, "a", encoding="utf-8", newline="") as f:
                    f.write(("\ufeff" if new and self.bom else "") + line + "\n")
            except OSError:
                pass


# ------------------------------------------------------------------ payload (build time)

def payload_files(src):
    """The relative paths of the payload, in order. A listed file that is missing is an error (a broken build)."""
    src = Path(src)
    rels = list(PAYLOAD_FILES)
    for g in PAYLOAD_GLOBS:
        rels += sorted(p.relative_to(src).as_posix() for p in src.glob(g) if p.is_file())
    missing = [r for r in rels if not (src / PAYLOAD_SOURCES.get(r, r)).is_file()]
    if missing:
        raise SystemExit(f"payload: missing in {src}: {', '.join(missing)}")
    return rels


def build_payload(src, dest):
    """Copy the payload into an empty (or new) folder. Returns the relative paths copied."""
    src, dest = Path(src), Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit(f"payload: {dest} is not empty; give a new folder")
    rels = payload_files(src)
    for r in rels:
        d = dest / r
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / PAYLOAD_SOURCES.get(r, r), d)
        os.chmod(d, 0o755 if r in EXECUTABLE else 0o644)
    return rels


# ------------------------------------------------------------------ Python check

def python_problem(version=None):
    """None when this Python can run keepsake; else the reason."""
    v = tuple(version or sys.version_info[:2])
    if v < MIN_PYTHON:
        return f"Python {v[0]}.{v[1]} is too old; keepsake needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer"
    try:
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        con.close()
    except Exception as e:
        return f"this Python's sqlite3 has no FTS5 ({type(e).__name__})"
    return None


# ------------------------------------------------------------------ the claude CLI

def claude_candidates(home=None, env=None, platform=None):
    """Where installers put `claude`, in order (an installer's PATH is often minimal, e.g. a .pkg postinstall)."""
    import mplatform
    env = os.environ if env is None else env
    home = Path(home or Path.home())
    win = mplatform.system(platform) == "win32"
    c = [home / ".local/bin" / ("claude.exe" if win else "claude"), home / ".claude/local" / ("claude.exe" if win else "claude")]
    if win:
        if env.get("APPDATA"):
            c.append(Path(env["APPDATA"]) / "npm/claude.cmd")
        if env.get("LOCALAPPDATA"):
            c.append(Path(env["LOCALAPPDATA"]) / "Programs/claude/claude.exe")
    else:
        c += [Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude"), home / ".npm-global/bin/claude",
              home / ".volta/bin/claude", home / ".bun/bin/claude"]
        nvm = sorted((home / ".nvm/versions/node").glob("*/bin/claude"), reverse=True)
        c += nvm
    return c


def find_claude(explicit=None, home=None, platform=None):
    """An absolute path to the claude CLI, or None. Order: --claude / KEEPSAKE_CLAUDE, PATH (absolute entries only,
    never the current folder), then the usual install places."""
    import mplatform
    for p in (explicit, os.environ.get("KEEPSAKE_CLAUDE")):
        if p:
            return str(p) if Path(p).is_file() else None
    found = mplatform.path_tool("claude", platform)
    if found:
        return found
    for p in claude_candidates(home, platform=platform):
        if p.is_file():
            return str(p)
    return None


def _claude_env(claude):
    """claude's own folder (and its link target's) first on PATH: an npm-installed claude needs `node` from there."""
    env = dict(os.environ)
    dirs = [os.path.dirname(claude), os.path.dirname(os.path.realpath(claude))]
    if os.name != "nt":
        dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    seen = []
    for d in dirs + env.get("PATH", "").split(os.pathsep):
        if d and d not in seen:
            seen.append(d)
    env["PATH"] = os.pathsep.join(seen)
    env.pop("CLAUDECODE", None)
    return env


def run_claude(claude, *args, timeout=CLAUDE_TIMEOUT):
    """(exit code, parsed --json result or {}, text). Never raises."""
    try:
        r = subprocess.run([claude, *args], capture_output=True, text=True, timeout=timeout, env=_claude_env(claude),
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    except Exception as e:
        return 1, {}, f"{type(e).__name__}: {e}"
    data = {}
    out = (r.stdout or "").strip()
    try:  # `list --json` prints one (indented) document; install/add print text, then one JSON line last
        data = json.loads(out)
    except ValueError:
        for line in reversed(out.splitlines()):
            try:
                data = json.loads(line)
                break
            except ValueError:
                continue
    if not isinstance(data, (dict, list)):
        data = {}
    return r.returncode, data, ((r.stdout or "") + (r.stderr or "")).strip()


def _same_path(a, b):
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except (OSError, ValueError):
        return False


def _q(s):
    """Quote a path for the command the user copies (both shells)."""
    return f'"{s}"' if any(c in str(s) for c in " &()'") else str(s)


def manual_commands(source):
    return [f"claude plugin marketplace add {_q(source)}", f"claude plugin install {PLUGIN_ID}"]


def refresh_commands():
    """An upgrade: Claude Code's cached copy of the plugin is refreshed from the (already added) folder."""
    return [f"claude plugin marketplace update {MARKETPLACE}", f"claude plugin update {PLUGIN_ID}"]


def _refused(cmd, source, report):
    """True (after saying so) inside Claude Code: register/setup/unregister switch the plugin's hooks, and with them
    the Bash guard, on or off, so only the user runs them (the wizards run them outside Claude Code). Review B4c I1."""
    import minit
    return minit._refuse_in_claude_code(f"python3 -I {_q(Path(__file__).resolve())} {cmd} --source {_q(source)}",
                                        report, dry_run_hint=False)


class _OutOfTime(Exception):
    pass


def register(source, claude=None, report=print, deadline=None):
    """Add the payload folder as the `keepsake` marketplace and install + enable the plugin; on an upgrade (both
    already there, from this folder) refresh them. Claude Code runs a COPY of a directory marketplace's plugin
    (plugins/cache/keepsake/keepsake/unknown), so new files apply only after `marketplace update` + `plugin update`
    (checked in a throwaway CLAUDE_CONFIG_DIR, review B4c I3). deadline (time.monotonic()) caps every claude call,
    so the macOS postinstall ends in time; out of time, the report prints the commands. Returns an exit code."""
    source = str(Path(source).resolve())
    if _refused("register", source, report):
        return 1
    known = {}  # "upgrade": True/False once the marketplace list says which it is
    try:
        rc = _register(source, claude, report, deadline, known)
    except _OutOfTime:
        rc = _register_failed(report, source, "waiting for the claude command (the installer's time ran out)", "",
                              refresh=known.get("upgrade"))
    return 3 if _warn_legacy_hooks(report) and rc == 0 else rc


def _warn_legacy_hooks(report):
    """This tool's old hooks in the Claude Code settings (the config dir in use: CLAUDE_CONFIG_DIR or ~/.claude) run
    a second time next to the plugin's. Say so and print the adopt command; the settings are only read, never
    changed here (re-review B4 minor 4). True when some were found."""
    import minit
    cdir = os.environ.get("CLAUDE_CONFIG_DIR") or None
    try:
        found = minit.legacy_hooks(config_dir=cdir)
    except Exception:
        return False
    if not found:
        return False
    report(f"Found {len(found)} of keepsake's old hook(s) in your Claude Code settings; next to the plugin each would "
           "run twice:")
    for f, *r in found:
        report(f"  {minit._tilde(f)}: {minit._describe(*r)}")
    if cdir and not _same_path(cdir, Path.home() / ".claude"):
        # the adopt command edits (and checks the plugin in) ~/.claude only, so it cannot help here (review M3)
        report("Nothing in your settings was changed. Delete these entries by hand in the file(s) named above.")
        return True
    report("Nothing in your settings was changed. Remove them in your own terminal (backup first; --dry-run shows "
           "the change):")
    report(f"  python3 -I {_q(Path(__file__).resolve().parent / 'mind.py')} init --adopt-plugin"
           "   (the same as `mind init --adopt-plugin`)")
    return True


def _register(source, claude, report, deadline, known=None):
    known = {} if known is None else known
    def run_claude(exe, *args):
        if deadline is None:
            return globals()["run_claude"](exe, *args)
        left = deadline - time.monotonic()
        if left < 2:
            raise _OutOfTime()
        return globals()["run_claude"](exe, *args, timeout=min(CLAUDE_TIMEOUT, left))
    exe = find_claude(claude)
    if not exe:
        report("Claude Code's `claude` command was not found, so the plugin is not registered yet.")
        report("After installing Claude Code (https://claude.com/claude-code), run in a new terminal:")
        for c in manual_commands(source):
            report(f"  {c}")
        return 3
    rc, markets, text = run_claude(exe, "plugin", "marketplace", "list", "--json")
    if rc != 0 or not isinstance(markets, list):
        return _register_failed(report, source, "listing marketplaces", text)
    ours = [m for m in markets if isinstance(m, dict) and m.get("name") == MARKETPLACE]
    ours_here = bool(ours) and _same_path(ours[0].get("path") or ours[0].get("installLocation") or "", source)
    if not ours_here:
        known["upgrade"] = False
    rc, plugins, text = run_claude(exe, "plugin", "list", "--json")
    if rc != 0 or not isinstance(plugins, list):
        return _register_failed(report, source, "listing plugins", text)
    # an upgrade only when the plugin is installed too: a run that added the marketplace and then ran out of time
    # before `plugin install` left no plugin to update (review M2)
    known["upgrade"] = ours_here and any(isinstance(p, dict) and p.get("id") == PLUGIN_ID for p in plugins)
    dev = [p for p in plugins if isinstance(p, dict) and p.get("id") == DEV_PLUGIN_ID]
    if dev and dev[0].get("enabled") is not False:
        report(f"The development copy {DEV_PLUGIN_ID} (scripts/dev-install.sh) is installed and enabled. With "
               f"{PLUGIN_ID} as well, every hook would run twice, so nothing was changed. Remove the development "
               "copy first, then run the installer again (or the two commands after it):")
        report(f"  claude plugin uninstall {DEV_PLUGIN_ID}")
        for c in manual_commands(source):
            report(f"  {c}")
        return 3
    if dev:
        report(f"Note: the development copy {DEV_PLUGIN_ID} is installed but disabled; keep it disabled while "
               f"{PLUGIN_ID} is enabled (`claude plugin uninstall {DEV_PLUGIN_ID}` removes it).")
    from_here = False
    if not ours:
        rc, res, text = run_claude(exe, "plugin", "marketplace", "add", source, "--json")
        if rc != 0 or res.get("outcome") != "ok":
            return _register_failed(report, source, "adding the marketplace", text)
        report(f"Added the keepsake marketplace: {source}")
        from_here = True
    elif _same_path(ours[0].get("path") or ours[0].get("installLocation") or "", source):
        rc, res, text = run_claude(exe, "plugin", "marketplace", "update", MARKETPLACE, "--json")
        if rc != 0 or res.get("outcome") != "ok":
            return _register_failed(report, source, "refreshing the marketplace", text, refresh=True)
        report(f"Refreshed the keepsake marketplace from {source}.")
        from_here = True
    else:
        where = ours[0].get("path") or ours[0].get("url") or ours[0].get("repo") or ours[0].get("source")
        report(f"A keepsake marketplace is already added from {where}; it is kept, and the plugin comes from there.")
    mine = [p for p in plugins if isinstance(p, dict) and p.get("id") == PLUGIN_ID]
    if not mine:
        rc, res, text = run_claude(exe, "plugin", "install", PLUGIN_ID, "--json")
        if rc != 0 or res.get("outcome") != "ok":
            return _register_failed(report, source, "installing the plugin", text)
        report(f"Installed the Claude Code plugin {PLUGIN_ID}.")
    else:
        if from_here:  # Claude Code runs its cached copy: refresh it, or an upgrade keeps running the old code
            rc, res, text = run_claude(exe, "plugin", "update", PLUGIN_ID, "--json")
            if rc != 0 or res.get("outcome") != "ok":
                return _register_failed(report, source, "updating the plugin", text, refresh=True)
            report(f"Updated the Claude Code plugin {PLUGIN_ID} from this folder (Claude Code runs a copy of it).")
        if mine[0].get("enabled") is False:
            rc, res, text = run_claude(exe, "plugin", "enable", PLUGIN_ID, "--json")
            if rc != 0:
                return _register_failed(report, source, "enabling the plugin", text)
            report(f"Enabled the Claude Code plugin {PLUGIN_ID}.")
        elif not from_here:
            report(f"The Claude Code plugin {PLUGIN_ID} is already installed and enabled.")
    report("Restart Claude Code (and open a new terminal) so the hooks and the `mind` command are picked up.")
    return 0


def _register_failed(report, source, what, text, refresh=False):
    """refresh: True an upgrade (refresh commands), False a first install (add + install), None not known (both)."""
    tail = " ".join(text.split())[-300:]
    report(f"Registering the plugin failed while {what}" + (f": {tail}" if tail else "") + ".")
    if refresh is None:
        report("Run these yourself in a terminal. On a first install:")
        for c in manual_commands(source):
            report(f"  {c}")
        report("Or, on an upgrade (keepsake was installed from this folder before):")
        for c in refresh_commands():
            report(f"  {c}")
        return 3
    report("Run these yourself in a terminal:")
    for c in (refresh_commands() if refresh else manual_commands(source)):
        report(f"  {c}")
    return 3


def unregister(source, claude=None, report=print):
    """Remove the plugin and marketplace only when the marketplace is this payload folder; then this tool's old
    settings hooks (like `mind uninstall`). Data stays. Returns an exit code."""
    import minit
    source = str(Path(source).resolve())
    if minit._refuse_in_claude_code(f"python3 -I {_q(Path(__file__).resolve())} unregister --source {_q(source)}",
                                    report, dry_run_hint=False):
        return 1  # it removes the plugin and the old settings hooks: the Bash guard with them (review B4c I1)
    rc_out = 0
    exe = find_claude(claude)
    if not exe:
        report("Claude Code's `claude` command was not found. If keepsake is still listed in Claude Code, run:")
        report(f"  claude plugin uninstall {PLUGIN_ID}")
        report(f"  claude plugin marketplace remove {MARKETPLACE}")
        rc_out = 3
    else:
        rc, markets, text = run_claude(exe, "plugin", "marketplace", "list", "--json")
        ours = [m for m in (markets if isinstance(markets, list) else []) if isinstance(m, dict) and m.get("name") == MARKETPLACE]
        if ours and not _same_path(ours[0].get("path") or ours[0].get("installLocation") or "", source):
            report("The keepsake marketplace in Claude Code is not this installer's folder; it and its plugin are left "
                   f"as they are (`claude plugin uninstall {PLUGIN_ID}` removes the plugin).")
        else:
            rc, res, text = run_claude(exe, "plugin", "uninstall", PLUGIN_ID, "--json")
            report(f"Removed the Claude Code plugin {PLUGIN_ID}." if rc == 0 else
                   f"The plugin {PLUGIN_ID} was not installed (or could not be removed: run `claude plugin uninstall {PLUGIN_ID}`).")
            if ours:
                rc, res, text = run_claude(exe, "plugin", "marketplace", "remove", MARKETPLACE, "--json")
                if rc == 0:
                    report("Removed the keepsake marketplace.")
                else:
                    report(f"Could not remove the keepsake marketplace: run `claude plugin marketplace remove {MARKETPLACE}`.")
                    rc_out = 3
    try:
        minit.remove_legacy(out=report)
    except (minit.InitError, OSError) as e:
        report(str(e))
    import mind
    cfg = mind.load_config()
    report(f"Your data stays in {minit._tilde(cfg.data_dir)}; memory notes in {minit._tilde(cfg.projects)} are never touched.")
    return rc_out


# ------------------------------------------------------------------ Windows: which python3 the hooks use

PLAN_CODES = {"leave": 20, "prepend": 21, "append": 22}  # `python-plan` exit codes the Inno script acts on


def _store_alias(path):
    return "/microsoft/windowsapps/" in str(path).replace("\\", "/").lower()


def python_plan(private, path=None, runner=subprocess.run, platform=None, report=print):
    """Where the wizard's private Python goes on the user PATH (review B4c I5). The hooks run `python3`, so:
    "prepend" when no python3 is on PATH or the first one is the Microsoft Store alias (it only opens the Store);
    "leave" (PATH untouched) when the user's own python3 (Scoop, pyenv-win, conda, python.org) passes `check`;
    "append" when it does not (the private one goes last and the report says how to fix theirs). The private
    folder itself is skipped, so an upgrade from a version that put it first decides afresh."""
    import mplatform
    win = mplatform.system(platform) == "win32"
    names = ("python3.exe", "python3.bat", "python3.cmd") if win else ("python3",)
    path = os.environ.get("PATH", "") if path is None else path
    found = None
    for d in path.split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not os.path.isabs(d) or _same_path(d, private):
            continue
        found = next((os.path.join(d, n) for n in names if os.path.isfile(os.path.join(d, n))), None)
        if found:
            break
    if not found:
        report("Python for the hooks: no python3 on your PATH, so keepsake's private Python goes first on your user PATH.")
        return "prepend"
    if _store_alias(found):
        report("Python for the hooks: the python3 on your PATH is the Microsoft Store alias (it only opens the Store), "
               "so keepsake's private Python goes first on your user PATH.")
        return "prepend"
    try:
        ok = runner([found, "-I", str(Path(__file__).resolve()), "check"], capture_output=True, text=True,
                    timeout=60, stdin=subprocess.DEVNULL).returncode == 0
    except Exception:
        ok = False
    if ok:
        report(f"Python for the hooks: your own python3 ({found}); your PATH is not changed.")
        return "leave"
    report(f"Python for the hooks: your python3 ({found}) cannot run keepsake (it needs Python 3.9 or newer with "
           "sqlite3 FTS5). keepsake's private Python was added at the end of your PATH, so yours still comes first "
           "and the hooks will fail until you upgrade it, remove it from PATH, or move "
           f"{Path(private)} before it in your user PATH.")
    return "append"


# ------------------------------------------------------------------ init from the wizard's answers

def read_answers(path):
    """The wizard's answers: UTF-8 lines `key=value` (name, pronoun, root (repeatable), vault, ollama). Values never
    hold a newline, so no quoting is needed and nothing passes through a command line."""
    vals = {"name": None, "pronoun": None, "roots": [], "vault": None, "ollama": False}
    if not path:
        return vals
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().lower(), v.strip()
        if not v:
            continue
        if k == "root":
            vals["roots"].append(v)
        elif k in ("name", "pronoun", "vault"):
            vals[k] = v
        elif k == "ollama":
            vals["ollama"] = v.lower() in ("1", "yes", "true", "on")
    return vals


def init_namespace(vals):
    """The arguments `mind init` gets from the wizard: always --yes; journal and backup off; a vault only when given;
    pronoun they unless chosen (never guessed); auto_memory_off unanswered, so `follow` (B21)."""
    return argparse.Namespace(
        name=vals.get("name") or None, pronoun=vals.get("pronoun") or "they", project_root=list(vals.get("roots") or []),
        vault=vals.get("vault") or None, no_vault=not vals.get("vault"), journal=None, no_journal=True, backup=None,
        no_backup=True, embed_model=None, auto_memory_off=None, yes=True, force=False, adopt_plugin=False, dry_run=False)


def run_init(vals, report=print):
    """`mind init --yes …` unless a config already exists (an upgrade keeps it). Returns an exit code."""
    import mconfig, minit
    path = mconfig.config_path()
    if path.exists():
        report(f"Kept your existing settings in {minit._tilde(path)} (`mind init --force` replaces them).")
        return 0
    rc = minit.run_init(init_namespace(vals), out=report)
    if rc:
        report("Setup did not finish. Run `mind init` in a new terminal to answer the questions again.")
        return 3
    return 0


# ------------------------------------------------------------------ Ollama (only when the user asked)

def find_ollama(platform=None):
    import mplatform
    p = mplatform.find_tool("ollama", platform=platform)
    if p:
        return p
    home = Path.home()
    cands = [home / "AppData/Local/Programs/Ollama/ollama.exe"] if mplatform.system(platform) == "win32" else \
        [Path("/Applications/Ollama.app/Contents/Resources/ollama")]
    if os.environ.get("LOCALAPPDATA"):
        cands.insert(0, Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe")
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def package_manager_install(platform=None):
    """The argv that installs Ollama with the system's verifying package manager, or None (then the report says
    where to download it). keepsake never downloads an installer itself."""
    import mplatform
    s = mplatform.system(platform)
    if s == "win32":
        w = mplatform.path_tool("winget", platform) or (
            str(Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/winget.exe")
            if os.environ.get("LOCALAPPDATA") and (Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/winget.exe").exists()
            else None)
        return [w, "install", "--id", "Ollama.Ollama", "--exact", "--silent", "--accept-package-agreements",
                "--accept-source-agreements"] if w else None
    if s == "darwin":
        brew = next((b for b in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if os.path.isfile(b)), None)
        return [brew, "install", "ollama"] if brew else None
    return None


def ensure_ollama(report=print, platform=None, wait=30, runner=subprocess.run):
    """Install (package manager only), start, and pull the embedding model. Returns an exit code."""
    import minit, mplatform
    state = minit.ollama_state()
    if state == "ok":
        report(f"Ollama and {minit.EMBED_MODEL} are ready.")
        return 0
    if state == "missing":
        argv = package_manager_install(platform)
        if not argv:
            for line in minit.ollama_advice("missing", platform):
                report(line)
            return 3
        report("Installing Ollama with " + Path(argv[0]).name + " …")
        try:
            r = runner(argv, timeout=1800)
            ok = r.returncode == 0
        except Exception as e:
            ok = False
            report(f"  {type(e).__name__}: {e}")
        if not ok or not find_ollama(platform):
            report("Ollama could not be installed here. " + " ".join(minit.ollama_advice("missing", platform)))
            return 3
    exe = find_ollama(platform)
    if minit.ollama_state() in ("missing", "stopped") and exe:
        mplatform.spawn_detached([exe, "serve"])
        for _ in range(int(wait)):
            if minit.ollama_state() in ("ok", "no-model"):
                break
            time.sleep(1)
    if minit.ollama_state() == "no-model" and exe:
        report(f"Downloading the embedding model {minit.EMBED_MODEL} (about 600 MB) …")
        try:
            runner([exe, "pull", minit.EMBED_MODEL], timeout=3600)
        except Exception as e:
            report(f"  {type(e).__name__}: {e}")
    if minit.ollama_state() == "ok":
        report(f"Ollama and {minit.EMBED_MODEL} are ready.")
        return 0
    for line in minit.ollama_advice(minit.ollama_state(), platform):
        report(line)
    return 3


# ------------------------------------------------------------------ macOS dialogs (the .pkg has no input pages)

OSASCRIPT = "/usr/bin/osascript"
# The .pkg postinstall waits on these questions, and Installer kills a script after 600 s (review B4c I2): together
# they get DIALOG_BUDGET seconds, each text/yes-no dialog gives up after 120 s, and a dialog still open when the budget
# is spent is closed (its osascript is killed) and counts as Skip.
DIALOG_BUDGET = 240
SETUP_BUDGET = 420  # the postinstall's `setup --budget`: dialogs, `mind init` and the claude calls together
OSA_TEXT = 'on run argv\nreturn text returned of (display dialog (item 1 of argv) default answer (item 2 of argv) ' \
           'with title "keepsake" buttons {"Skip", "OK"} default button "OK" cancel button "Skip" giving up after 120)\nend run'
OSA_LIST = 'on run argv\nset r to choose from list {"they", "he", "she"} with title "keepsake" with prompt (item 1 of argv) ' \
           'default items {"they"}\nif r is false then return ""\nreturn item 1 of r\nend run'
OSA_YESNO = 'on run argv\nreturn button returned of (display dialog (item 1 of argv) with title "keepsake" ' \
            'buttons {"No", "Yes"} default button "No" giving up after 120)\nend run'
OSA_FOLDERS = 'on run argv\nset fs to choose folder with prompt (item 1 of argv) with multiple selections allowed\n' \
              'set out to ""\nrepeat with f in fs\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out\nend run'
OSA_FOLDER = 'on run argv\nreturn POSIX path of (choose folder with prompt (item 1 of argv))\nend run'


def _osa(script, *args, runner=subprocess.run, timeout=DIALOG_BUDGET):
    """Run one AppleScript dialog; its answer, or None on Skip/Cancel/timeout/failure. Prompts are argv, never code.
    Past timeout the osascript process is killed, which closes its dialog."""
    try:
        r = runner([OSASCRIPT, "-e", script, *args], capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def mac_dialogs(osa=_osa, config_exists=False, budget=DIALOG_BUDGET, clock=time.monotonic):
    """Ask what the Windows wizard asks on its pages, all within budget seconds (a question not answered in time,
    and every one after it, keeps its default). Returns answers like read_answers()."""
    import mconfig
    end = clock() + budget

    def ask(script, *args):
        left = end - clock()
        return osa(script, *args, timeout=left) if left >= 5 else None
    vals = {"name": None, "pronoun": None, "roots": [], "vault": None, "ollama": False}
    if not config_exists:
        while True:
            name = ask(OSA_TEXT, "Your name, as memory notes and dialogs should call you (Skip = \"the user\"):", "")
            if not name or mconfig.name_ok(" ".join(name.split())):
                vals["name"] = (name or "").strip() or None
                break
            ask(OSA_YESNO, "That name is not allowed (one short line; no quotes, brackets or markup). Try again.")
        vals["pronoun"] = ask(OSA_LIST, "Pronoun for you in prompts and dialogs:") or "they"
        if ask(OSA_YESNO, "Choose project folders now? (Folders whose sub-folders are your projects, e.g. ~/code.)") == "Yes":
            got = ask(OSA_FOLDERS, "Project folders (Command-click for several):") or ""
            vals["roots"] = [x.rstrip("/") or "/" for x in got.splitlines() if x.strip()]
        if ask(OSA_YESNO, "Keep an Obsidian vault as a browsable view of your memory? (Optional.)") == "Yes":
            v = ask(OSA_FOLDER, "Vault folder:")
            vals["vault"] = v.rstrip("/") if v else None
    vals["ollama"] = ask(OSA_YESNO, "Install Ollama with Homebrew and download the embedding model embeddinggemma "
                                    "(about 600 MB) for recall by meaning? Without it recall uses keywords only.") == "Yes"
    return vals


# ------------------------------------------------------------------ the whole install (both wizards)

def _worst(rcs):
    return 1 if 1 in rcs else (3 if 3 in rcs else 0)


def setup(source, vals, report=print, claude=None, platform=None, later=None, deadline=None):
    """check -> Ollama (when asked) -> init -> register. Returns the worst exit code (0 / 3 / 1).
    With later (the macOS postinstall), Ollama is not installed here: the answer, this exit code and whether this
    run wrote the config go to that file for `finish`, a detached job (brew + a 600 MB pull outlast Installer's
    600 s script limit). deadline caps the claude calls."""
    import mconfig
    if _refused("setup", str(Path(source).resolve()), report):
        return 1
    prob = python_problem()
    if prob:
        report(f"keepsake cannot run with {sys.executable}: {prob}.")
        return 1
    rcs = []
    if vals.get("ollama") and not later:
        rcs.append(ensure_ollama(report, platform))
    fresh = not mconfig.config_path().exists()
    rcs.append(run_init(vals, report))
    rcs.append(register(source, claude, report, deadline=deadline))
    rc = _worst(rcs)
    if later:
        write_later(later, ollama=bool(vals.get("ollama")), rc=rc,
                    wrote_config=fresh and mconfig.config_path().exists())
        if vals.get("ollama"):
            report("Ollama and the embedding model are installed in the background now (it can take a while); the "
                   "result is added to this log, and a dialog says when it is done.")
    return rc


# ------------------------------------------------------------------ macOS: what runs after the postinstall

def write_later(path, ollama=False, rc=0, wrote_config=False):
    Path(path).write_bytes(f"ollama={int(bool(ollama))}\nrc={int(rc)}\nwrote_config={int(bool(wrote_config))}\n"
                           .encode("utf-8"))


def read_later(path):
    vals = {"ollama": False, "rc": 0, "wrote_config": False}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        if k in ("ollama", "wrote_config"):
            vals[k] = v.strip() == "1"
        elif k == "rc" and v.strip() in ("0", "1", "3"):
            vals["rc"] = int(v)
    return vals


OSA_NOTICE = 'on run argv\ndisplay dialog (item 1 of argv) with title "keepsake" buttons {"OK"} default button "OK" ' \
             'giving up after 900\nend run'


def mac_notice(text, runner=subprocess.run):
    """One OK dialog (only from the detached `finish` job: nothing waits on it)."""
    try:
        runner([OSASCRIPT, "-e", OSA_NOTICE, text], capture_output=True, text=True, timeout=960)
    except Exception:
        pass


def _add_embed_model(report):
    """After Ollama arrived in the background: the config this setup wrote gets embed_model (atomic, skipped if the
    file changed meanwhile)."""
    import mconfig, mind, minit
    path = mconfig.config_path()
    try:
        st = path.stat()
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict) or data.get("embed_model"):
        return
    data["embed_model"] = minit.EMBED_MODEL
    if mind._atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", expect=(st.st_mtime_ns, st.st_size)):
        report(f"Recall by meaning is on: added \"embed_model\": \"{minit.EMBED_MODEL}\" to {minit._tilde(path)}.")


def setup_command():
    """The one command that runs setup again from this (installed) folder, for the user to copy."""
    here = Path(__file__).resolve()
    return f"python3 -I {_q(here)} setup --source {_q(here.parent)} --gui"


def finish(later, report=print, gui=False, notice=None, platform=None):
    """The macOS postinstall's detached job: Ollama + the model when asked, then the last dialog. Returns an exit
    code (1 when the later file is missing: setup ended before writing it, and the log says how to finish)."""
    try:
        vals = read_later(later)
    except OSError:
        report("Setup did not complete (it stopped before saving what was left to do), so keepsake may not be set "
               f"up yet. To finish setup, run in Terminal: {setup_command()}")
        if gui:
            (notice or mac_notice)("keepsake is installed, but setup did not complete. The one command that finishes "
                                   "it is in ~/Library/Logs/keepsake-install.log (open it with Console or TextEdit).")
        return 1
    rcs = [vals["rc"]]
    if vals["ollama"]:
        rc = ensure_ollama(report, platform)
        rcs.append(rc)
        if rc == 0 and vals["wrote_config"]:
            _add_embed_model(report)
    rc = _worst(rcs)
    if gui:
        (notice or mac_notice)(
            "keepsake is set up. Restart Claude Code so the plugin's hooks and the mind command are picked up.\n"
            "Details: ~/Library/Logs/keepsake-install.log" if rc == 0 else
            "keepsake is installed, but a step is left for you: the exact commands are in "
            "~/Library/Logs/keepsake-install.log (open it with Console or TextEdit).")
    try:
        Path(later).unlink()
    except OSError:
        pass
    return rc


# ------------------------------------------------------------------ uninstall: data, asked in a native dialog

def purge_dialog(report=print, confirm=None):
    """Ask, in a native dialog with Cancel as the default, whether to delete keepsake's data files (the data dir's,
    and a state folder's that MIND_STATE_DIR puts elsewhere, as `mind uninstall --purge` does); delete only on the
    click. Memory notes, the vault and the backup are never in the list. Returns an exit code."""
    import mconfig, mind, minit, mplatform
    if os.environ.get("CLAUDECODE"):
        report("refused: deleting keepsake's data is asked only outside Claude Code. Nothing deleted.")
        return 1
    cfg = mind.load_config()
    data = Path(cfg.data_dir)
    state = Path(mconfig.state_dir())
    folders = [(d, t) for d, t in ((data, minit.purge_targets(data)), (state, minit.state_purge_targets(state, data)))
               if t]
    if not folders:
        report(f"No keepsake data files in {minit._tilde(data)}.")
        return 0
    text = "\n\n".join(f"Also delete keepsake's data files in {d}?\n" + "\n".join(f"  {p.name}" for p in t)
                       for d, t in folders)
    text += ("\n\nThese are settings, the search index, the candidate inbox and logs. Your memory notes, the vault "
             "and the backup repository are kept either way. Choose Cancel to keep everything.")
    where = " and ".join(minit._tilde(d) for d, _ in folders)
    ok = (confirm or mplatform.confirm)("keepsake uninstall", text, "Delete them", 300)
    if not ok:
        report(f"Kept keepsake's data in {where}.")
        return 0
    for _, targets in folders:
        for p in targets:
            try:
                minit._delete(p)
            except OSError as e:
                report(f"could not delete {minit._tilde(p)}: {type(e).__name__}")
    for d, _ in folders:
        try:
            d.rmdir()
        except OSError:
            pass
    report(f"Deleted keepsake's data files in {where}.")
    return 0


# ------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(prog="minstall", description="keepsake installer steps (used by the wizards)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("payload", help="build: copy the code-only payload")
    pl.add_argument("--src", required=True); pl.add_argument("--dest", required=True)
    sub.add_parser("check", help="this Python can run keepsake")
    pp = sub.add_parser("python-plan", help="Windows: where the private Python goes on PATH (exit 20 leave, "
                        "21 first, 22 last)")
    pp.add_argument("--private", required=True, metavar="DIR"); pp.add_argument("--report", metavar="FILE")
    for name in ("setup", "register", "unregister", "purge-dialog", "finish"):
        sp = sub.add_parser(name)
        sp.add_argument("--report", metavar="FILE", help="also append every message to FILE")
        if name == "finish":
            sp.add_argument("--later", required=True, metavar="FILE", help="what `setup --later` left for this job")
            sp.add_argument("--gui", action="store_true", help="macOS: show the last dialog")
        elif name != "purge-dialog":
            sp.add_argument("--source", required=True, metavar="DIR", help="the installed payload folder")
            sp.add_argument("--claude", metavar="PATH", help="the claude CLI (default: found on PATH or usual places)")
        if name == "setup":
            sp.add_argument("--answers", metavar="FILE", help="the wizard's answers (key=value lines)")
            sp.add_argument("--ollama", action="store_true", help="install Ollama (package manager) + pull the model")
            sp.add_argument("--gui", action="store_true", help="macOS: ask the questions in dialogs")
            sp.add_argument("--later", metavar="FILE", help="leave Ollama to `finish` (the .pkg postinstall)")
            sp.add_argument("--budget", type=int, metavar="SECONDS", help="finish within this time (dialogs get "
                            f"at most {DIALOG_BUDGET} s; the claude calls what is left)")
    a = ap.parse_args(argv)
    if a.cmd == "payload":
        for r in build_payload(a.src, a.dest):
            print(r)
        return 0
    if a.cmd == "check":
        prob = python_problem()
        print(prob or f"ok: Python {sys.version.split()[0]} with sqlite3 FTS5")
        return 1 if prob else 0
    report = Report(a.report, bom=os.name == "nt")
    if a.cmd == "python-plan":
        return PLAN_CODES[python_plan(a.private, report=report)]
    if a.cmd == "register":
        return register(a.source, a.claude, report)
    if a.cmd == "unregister":
        return unregister(a.source, a.claude, report)
    if a.cmd == "purge-dialog":
        return purge_dialog(report)
    if a.cmd == "finish":
        return finish(a.later, report, gui=a.gui)
    if _refused("setup", str(Path(a.source).resolve()), report):
        return 1  # before the watchdog and any dialog: inside Claude Code nothing is asked (re-review B4 minor 8)
    deadline = None
    if a.budget:
        deadline = time.monotonic() + a.budget
        _watchdog(a.budget + 20, report)
    vals = read_answers(a.answers)
    if a.gui:
        import mconfig
        budget = DIALOG_BUDGET if not a.budget else max(0, min(DIALOG_BUDGET, a.budget // 2))
        vals = mac_dialogs(config_exists=mconfig.config_path().exists(), budget=budget)
    vals["ollama"] = vals.get("ollama") or a.ollama
    report(f"keepsake setup ({time.strftime('%Y-%m-%d %H:%M')})")
    return setup(a.source, vals, report, a.claude, later=a.later, deadline=deadline)


def _watchdog(seconds, report):
    """A last resort under --budget: whatever hangs, this process ends (exit 3) before Installer's 600 s limit."""
    import threading
    def stop():
        report(f"Setup stopped after {seconds} s so the installer can finish. Run it again in Terminal: "
               f"{setup_command()}")
        try:
            sys.stdout.flush()  # os._exit skips it: a piped stdout would lose the line
        except Exception:
            pass
        os._exit(3)
    tm = threading.Timer(seconds, stop)
    tm.daemon = True
    tm.start()


if __name__ == "__main__":
    try:  # Windows below Python 3.15: a piped stdout is in the ANSI code page and -I ignores PYTHONUTF8; an Arabic
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # name in the config would raise
    except Exception:
        pass
    raise SystemExit(main())
