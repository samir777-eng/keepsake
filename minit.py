"""minit: `mind init` (first-run setup), `mind init --adopt-plugin` and `mind uninstall`. Stdlib only.

  mind init               writes config.json in the data dir (wizard on a terminal; flags + --yes for installers),
                          runs `mind migrate`, checks Ollama + the embedding model (prints how to get them, never
                          installs anything) and lists this tool's old hooks in ~/.claude/settings*.json.
  mind init --adopt-plugin  removes only those old hooks (backup first, atomic write), once the plugin is enabled.
  mind uninstall [--purge]  prints the plugin uninstall step, removes the old hooks, and with --purge deletes
                          keepsake's own files in the data dir after the user types a code shown on a real terminal.

Nothing here ever touches memory notes, the vault or the backup repository.
"""
import json, os, re, shlex, shutil, sys, time
from pathlib import Path

EMBED_MODEL = "embeddinggemma"
OLLAMA_URL = "http://127.0.0.1:11434"
PLUGIN_ID = "keepsake@keepsake"
SETTINGS_FILES = ("settings.json", "settings.local.json")
HOOK_SCRIPTS = ("mind.py", "guard.py", "guard.sh")
OPTIONAL = ("vault", "journal", "backup")
# keepsake's own files in a data dir: the only things --purge deletes (the folder may also hold the code, as the
# first install's ~/.claude/mind does, or anything else the user put there)
DATA_FILES = ("config.json", "index.db", "index.db-wal", "index.db-shm", "index.db-journal", "inbox.json",
              "offload.json", ".offload.lock", ".index.lock", ".mind.lock", ".mind-sync.log", ".mind-sync.log.1", ".mind-review-stamp")
DATA_GLOBS = ("config.json.bak-*", "inbox.json.*", ".inbox.json.*", ".config.json.*", ".offload.json.*")
DATA_DIRS = ("state",)
# B25: code graphs (mgraph): <safe name>-<8 hex>.db, its -wal/-shm/-journal and .lock; graphs/ goes whole only when
# every entry in it is one of these
GRAPH_ENTRY = re.compile(r"[a-z0-9_][a-z0-9._-]*-[0-9a-f]{8}\.(?:db(?:-wal|-shm|-journal)?|lock)")
# keepsake's own entries in a state dir that MIND_STATE_DIR puts outside the data dir (inside it, state/ goes whole)
STATE_FILES = ("mind.log", "mind.log.1", "hooks.err", "injections.jsonl", "injections.jsonl.1", "misses.jsonl", "misses.jsonl.1", "muted.json",
               "pause.json", "schema.json", "decisions.jsonl", "nosession.json", ".decisions.lock", ".migrate.lock",
               ".state.lock", "memory-md.lock", "approved.json", "approved.json.bak", ".approved.lock")
STATE_DIRS = ("backups", "capture", "trash")
# Those folder names are generic, and a state dir may be shared: inside them only entries with keepsake's names go
# (re-review B4 minor 7). backups/: mversion's <store>-v<N>-<UTC>Z… and its .tmp-* (checked with mversion's own
# pattern); capture/: capture-state / capture-daily / capture.lock and their locks and temp files; trash/: t-/e- ids
# and the trash's own .lock (mcapture's forget / restore / edit).
STATE_DIR_ENTRIES = {
    "capture": re.compile(r"\.?capture(-state|-daily)?\.(json|lock)(\..*)?"),
    "trash": re.compile(r"\.lock|\.?[te]-\d{8}-\d{6}-[0-9a-f]{4}\.(json|md)(\..*\.tmp)?"),
}
SESSION_FILE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.json")  # recall's per-session state


class InitError(Exception):
    """A refusal with a message for the user; nothing was changed."""


def _utc_stamp():
    return time.strftime("%Y%m%d-%H%M%SZ", time.gmtime())


def _tilde(p):
    home = str(Path.home())
    s = str(p)
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def _abs_path(value, cwd=None):
    """An absolute path string for a config value ('~' expanded; relative to the current folder)."""
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise InitError(f"not a usable path: {value!r}")
    p = Path(os.path.expanduser(value.strip()))
    if not p.is_absolute():
        p = Path(cwd or os.getcwd()) / p
    return str(Path(os.path.normpath(str(p))))


# ------------------------------------------------------------------ config

AUTO_MEMORY_QUESTION = ("Claude Code's auto memory can be turned off (autoMemoryEnabled: false, /memory, "
                       "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1). When it is off, should keepsake follow it (add and propose "
                       "no notes there) or keep working? follow / ignore [follow]: ")


def build_config(name=None, pronoun=None, roots=(), vault=None, journal=None, backup=None, embed_model=None, cwd=None,
                 auto_memory_off=None):
    """The config `mind init` writes: every key explicit, so the file means the same under any default set."""
    import mconfig
    name = " ".join((name or "the user").split())
    if not mconfig.name_ok(name):
        raise InitError(f"name {name!r} is not allowed (one short line; no quotes, brackets, markup or chat roles)")
    pronoun = pronoun or "they"
    if pronoun not in mconfig.PRONOUNS:
        raise InitError(f"pronoun must be one of {', '.join(mconfig.PRONOUNS)}")
    cfg = {"user_name": name, "pronoun": pronoun, "example_project": "my-app", "memory_root": "~/.claude/projects",
           "project_roots": [], "vault": None, "journal": None, "backup": None,
           "auto_memory_off": auto_memory_off or "follow"}  # B21: no answer yet = follow
    if cfg["auto_memory_off"] not in mconfig.AUTO_MEMORY_MODES:
        raise InitError("auto_memory_off must be follow or ignore")
    for r in roots or ():
        a = _abs_path(r, cwd)
        if a not in cfg["project_roots"]:
            cfg["project_roots"].append(a)
    for k, v in (("vault", vault), ("journal", journal), ("backup", backup)):
        cfg[k] = _abs_path(v, cwd) if v else None
    if embed_model:
        cfg["embed_model"] = embed_model
    return cfg


def config_warnings(cfg):
    out = []
    for r in cfg["project_roots"]:
        if not Path(r).is_dir():
            out.append(f"project folder {_tilde(r)} does not exist (yet)")
    for k in OPTIONAL:
        if cfg[k] and not Path(cfg[k]).exists():
            out.append(f"{k} folder {_tilde(cfg[k])} does not exist yet (mind creates what it needs)")
    return out


def write_config(path, cfg, force=False):
    """Write config.json atomically. An existing file is refused unless force, and then backed up first
    (config.json.bak-<UTC time>). Returns the backup path or None."""
    import mind
    path = Path(path)
    backup = None
    if path.exists():
        if not force:
            raise InitError(f"{_tilde(path)} already exists; nothing changed. `mind init --force` replaces it "
                            "(the old file is backed up next to it).")
        backup = path.with_name(f"{path.name}.bak-{_utc_stamp()}")
        shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    mind._atomic_write(path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    return backup


# ------------------------------------------------------------------ Ollama (checked, never installed)

def ollama_state(model=EMBED_MODEL, url=OLLAMA_URL, timeout=2.0):
    """'ok' (running, model pulled) | 'no-model' (running) | 'stopped' (installed, not answering) | 'missing'."""
    import urllib.request
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost never goes via a proxy
        with opener.open(f"{url}/api/tags", timeout=timeout) as r:  # io: binary (an HTTP response, decoded below)
            names = [m.get("name", "") for m in json.loads(r.read().decode("utf-8", "replace")).get("models", [])]
        return "ok" if any(n == model or n.startswith(model + ":") for n in names) else "no-model"
    except Exception:
        import mplatform
        return "stopped" if mplatform.find_tool("ollama") else "missing"


def ollama_advice(state, platform=None, model=EMBED_MODEL):
    """The exact steps for the user (keepsake never runs them). [] when everything is there."""
    import mplatform
    pull = f"ollama pull {model}"
    if state == "ok":
        return []
    if state == "no-model":
        return [f"Ollama is running but {model} is not pulled. Run: {pull}"]
    if state == "stopped":
        return [f"Ollama is installed but not running. Start the Ollama app (or run `ollama serve`), then: {pull}"]
    get = {"darwin": "download it from https://ollama.com/download (or: brew install ollama)",
           "linux": "run: curl -fsSL https://ollama.com/install.sh | sh",
           "win32": "download it from https://ollama.com/download/windows (or: winget install Ollama.Ollama)"}
    return [f"Ollama is not installed: recall works well on keywords alone (`mind status` shows the mode). To add recall by meaning, "
            f"{get[mplatform.system(platform)]}, then run: {pull}"]


# ------------------------------------------------------------------ this tool's old settings hooks

_OLD_SUFFIX = re.compile(r"(\s+2>>\s*\S+)?(\s*\|\|\s*true)?\s*$")  # the first install's `2>>…/hooks.err || true`
_SHELL_SYNTAX = re.compile(r"[;&|<>`\n\r]|\$\(")
_INTERPRETER = re.compile(r"(python[0-9.]*w?|py)(\.exe)?", re.I)
_ARG = re.compile(r"-{0,2}[A-Za-z0-9][A-Za-z0-9_-]*")


def _is_tool_script(w):
    parts = [p for p in re.split(r"[/\\]", w) if p]
    return len(parts) >= 2 and parts[-1] in HOOK_SCRIPTS and (parts[-2] == "mind" or parts[-2].startswith("keepsake"))


def mentions_tool(cmd):
    """The command runs (or mentions) mind.py, guard.py or guard.sh from a folder named mind or keepsake*."""
    if not isinstance(cmd, str):
        return False
    try:
        words = shlex.split(cmd, posix=True)
    except ValueError:
        words = []
    # plain split too: POSIX quoting would eat a Windows path's backslashes; 2>>/path/state/hooks.err
    return any(_is_tool_script(re.sub(r"^\d*>>?", "", w)) for w in words + cmd.split())


def is_legacy_command(cmd):
    """A hook command that is solely this tool's invocation: [python3|py [options]] <mind|keepsake*>/(mind.py|
    guard.py|guard.sh) [plain arguments], optionally with the old `2>>… || true` suffix. A compound command (other
    commands, pipes, redirections, substitutions) is never this tool's alone: it is left for the user to edit."""
    if not isinstance(cmd, str) or not mentions_tool(cmd):
        return False
    core = _OLD_SUFFIX.sub("", cmd, count=1).strip()
    if not core or _SHELL_SYNTAX.search(core):
        return False
    try:
        words = shlex.split(core, posix=True) if any(q in core for q in "\"'") else core.split()
    except ValueError:
        return False
    i = 0
    if words and _INTERPRETER.fullmatch(re.split(r"[/\\]", words[0])[-1]):
        i = 1
        while i < len(words) and words[i].startswith("-"):
            i += 2 if words[i] in ("-X", "-W") else 1
    if i >= len(words) or not _is_tool_script(words[i]):
        return False
    return all(_ARG.fullmatch(w) for w in words[i + 1:])


def _read_settings(path):
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise InitError(f"{_tilde(path)} is not valid JSON ({type(e).__name__}); nothing changed")
    if not isinstance(data, dict):
        raise InitError(f"{_tilde(path)} is not a JSON object; nothing changed")
    return raw, data


def strip_legacy(data, left=None):
    """(new settings dict, [(event, matcher, command)] removed). Only well-formed hook entries whose command is
    this tool's alone are removed; a matcher group left empty goes, an event left empty goes; every other key, group
    and hook stays as it was, in order. Compound commands that mention this tool are appended to `left`."""
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return data, []
    removed, new_hooks = [], {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            new_hooks[event] = groups
            continue
        kept_groups = []
        for g in groups:
            if not (isinstance(g, dict) and isinstance(g.get("hooks"), list)):
                kept_groups.append(g)
                continue
            keep = []
            for h in g["hooks"]:
                if isinstance(h, dict) and is_legacy_command(h.get("command")):
                    removed.append((event, g.get("matcher"), h["command"]))
                else:
                    if left is not None and isinstance(h, dict) and mentions_tool(h.get("command")):
                        left.append((event, g.get("matcher"), h["command"]))
                    keep.append(h)
            if keep or not g["hooks"]:
                kept_groups.append({**g, "hooks": keep} if len(keep) != len(g["hooks"]) else g)
        if kept_groups or not groups:
            new_hooks[event] = kept_groups
    if not removed:
        return data, []
    return {**data, "hooks": new_hooks}, removed


def legacy_hooks(home=None, config_dir=None):
    """[(settings file, event, matcher, command)] for this tool's hooks in ~/.claude/settings.json and
    settings.local.json (or in config_dir, a CLAUDE_CONFIG_DIR, instead of ~/.claude). Read-only. Unreadable files
    are skipped (doctor-style: reported by the caller as none)."""
    base = Path(config_dir) if config_dir else Path(home or Path.home()) / ".claude"
    out = []
    for name in SETTINGS_FILES:
        f = base / name
        if not f.is_file():
            continue
        try:
            _, data = _read_settings(f)
        except (InitError, OSError):
            continue
        out += [(f, *r) for r in strip_legacy(data)[1]]
    return out


def plugin_enabled(home=None):
    """True when ~/.claude/settings(.local).json enables a keepsake@… plugin."""
    home = Path(home or Path.home())
    on = False
    for name in SETTINGS_FILES:
        try:
            ep = json.loads((home / ".claude" / name).read_text(encoding="utf-8")).get("enabledPlugins")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(ep, dict):
            for k, v in ep.items():
                if isinstance(k, str) and k.split("@")[0] == "keepsake":
                    on = v is True
    return on


def _describe(event, matcher, cmd):
    return f"{event}" + (f"({matcher})" if matcher else "") + f": {cmd}"


def remove_legacy(home=None, dry_run=False, out=print):
    """Remove this tool's hooks from each settings file that has them: timestamped backup next to it, then an atomic
    write that is skipped if the file changed meanwhile. Returns the number removed (or that would be)."""
    import mind
    home = Path(home or Path.home())
    total = 0
    for name in SETTINGS_FILES:
        link = home / ".claude" / name
        if not link.is_file():
            continue
        # a symlinked settings file (a dotfiles repo) stays a symlink: its target is edited, backed up next to it
        f = Path(os.path.realpath(link)) if link.is_symlink() else link
        st = f.stat()  # before reading: a change after this is caught by the atomic write's expect check
        raw, data = _read_settings(f)
        left = []
        new, removed = strip_legacy(data, left)
        for r in left:
            out(f"{_tilde(link)}: left (a compound command; edit it by hand): {_describe(*r)}")
        if not removed:
            continue
        total += len(removed)
        verb = "would remove" if dry_run else "removed"
        out(f"{_tilde(link)}" + (f" (-> {_tilde(f)})" if f != link else "") + f": {verb} {len(removed)} hook(s):")
        for r in removed:
            out(f"  - {_describe(*r)}")
        if dry_run:
            continue
        backup = f.with_name(f"{f.name}.bak-keepsake-{_utc_stamp()}")
        backup.write_bytes(raw)
        os.chmod(backup, st.st_mode & 0o777)
        text = json.dumps(new, indent=2, ensure_ascii=False) + "\n"
        if not mind._atomic_write(f, text, expect=(st.st_mtime_ns, st.st_size)):
            raise InitError(f"{_tilde(f)} changed while it was being edited; nothing changed in it. Run the command again.")
        out(f"  backup: {_tilde(backup)}")
    if not total:
        out("no keepsake/mind hooks in ~/.claude/settings.json or settings.local.json")
    return total


# ------------------------------------------------------------------ init

def _is_tty():
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except Exception:
        return False


def _wizard(a, ask, out):
    """Ask, on a terminal, for every value no flag gave. Blank keeps the default shown in brackets."""
    import mconfig
    vals = {}
    out("keepsake setup. Press Enter to keep the value in [brackets].")
    if a.name is None:
        while True:
            v = ask("Your name, as memory notes and dialogs should call you [the user]: ").strip() or "the user"
            if mconfig.name_ok(" ".join(v.split())):
                vals["name"] = v; break
            out("  not allowed: one short line, no quotes, brackets or markup")
    if a.pronoun is None:
        while True:
            v = (ask("Pronoun for you in prompts and dialogs: he / she / they [they]: ").strip() or "they").lower()
            if v in mconfig.PRONOUNS:
                vals["pronoun"] = v; break
            out("  type he, she or they")
    if not a.project_root:
        out("Project folders: folders whose sub-folders are your projects (e.g. ~/code). One per line; empty line ends.")
        roots = []
        while True:
            v = ask("  folder: ").strip()
            if not v:
                break
            roots.append(v)
        vals["roots"] = roots
    for k, what in (("vault", "Obsidian vault folder for a browsable view of memory"),
                    ("journal", "journal folder (session notes) to include in search"),
                    ("backup", "private local git backup folder for memory (never pushed)")):
        if getattr(a, k) is None and not getattr(a, f"no_{k}"):
            vals[k] = ask(f"{what.capitalize()} (empty = off) []: ").strip() or None
    if getattr(a, "auto_memory_off", None) is None:  # B21: asked once, after the backup question
        while True:
            v = ask(AUTO_MEMORY_QUESTION).strip().lower() or "follow"
            if v in mconfig.AUTO_MEMORY_MODES:
                vals["auto_memory_off"] = v; break
            out("  type follow or ignore")
    return vals


def _refuse_in_claude_code(command, out, dry_run_hint=True):
    """True (after saying so) when run from Claude Code: these commands switch keepsake's hooks, and with them the
    Bash guard, off, so only the user runs them, in a terminal of their own. --dry-run is never refused. Every caller
    of remove_legacy() goes through this (test_install checks it), and so do minstall's register/setup/unregister."""
    if not os.environ.get("CLAUDECODE"):
        return False
    out(f"refused: `{command}` changes your Claude Code settings, so it runs only in your own terminal, not from "
        f"Claude Code. Nothing changed. Run it yourself in a terminal: {command}" +
        ("  (`--dry-run` shows the change here)." if dry_run_hint else ""))
    return True


def run_init(a, out=print, ask=input, tty=None):
    """`mind init`. Returns the exit code (0 written, 1 refused or failed, 2 bad values)."""
    import mconfig
    if a.adopt_plugin:
        if not a.dry_run and _refuse_in_claude_code("mind init --adopt-plugin" + (" --force" if a.force else ""), out):
            return 1
        if not a.dry_run and not a.force and not plugin_enabled():
            out("The keepsake plugin is not enabled in ~/.claude/settings.json (enabledPlugins), so removing these "
                "hooks would switch memory off. Install it first: claude plugin install " + PLUGIN_ID +
                " (or pass --force). Nothing changed. Hooks that would be removed:")
            remove_legacy(dry_run=True, out=out)
            return 1
        try:
            remove_legacy(dry_run=a.dry_run, out=out)
        except (InitError, OSError) as e:
            out(str(e)); return 1
        return 0
    if getattr(a, "auto_memory_off", None) and not a.dry_run and os.environ.get("CLAUDECODE"):  # B21 R2 N2
        out(f"refused: `mind init --auto-memory-off {a.auto_memory_off}` is your own choice, so it runs only in your own "
            "terminal, not from Claude Code. Nothing changed.")
        return 1
    path = mconfig.config_path()
    if path.exists() and not a.force and not a.dry_run:  # before any question: an existing install stays as it is
        out(f"{_tilde(path)} already exists; nothing changed. `mind init --force` replaces it (the old file is backed "
            "up next to it); `mind config --show` shows what it holds.")
        return 1
    interactive = (_is_tty() if tty is None else tty) and not a.yes
    if not interactive and not a.yes and not a.dry_run:
        out("mind init: not a terminal. Pass the values as flags and --yes (see `mind init --help`). Nothing written.")
        return 1
    vals = {"name": a.name, "pronoun": a.pronoun, "roots": a.project_root or [],
            "vault": None if a.no_vault else a.vault, "journal": None if a.no_journal else a.journal,
            "backup": None if a.no_backup else a.backup, "auto_memory_off": getattr(a, "auto_memory_off", None)}
    if interactive:
        vals.update(_wizard(a, ask, out))
    state = ollama_state()
    embed = a.embed_model or (EMBED_MODEL if state == "ok" else None)
    try:
        cfg = build_config(vals["name"], vals["pronoun"], vals["roots"], vals["vault"], vals["journal"], vals["backup"],
                           embed, auto_memory_off=vals["auto_memory_off"])
    except InitError as e:
        out(f"mind init: {e}. Nothing written.")
        return 2
    out(f"config file: {_tilde(path)}")
    out(json.dumps(cfg, indent=2, ensure_ascii=False))
    for w in config_warnings(cfg):
        out(f"note: {w}")
    if a.dry_run:
        out("dry run: nothing written")
    else:
        if interactive and ask("Write this config? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
            out("Nothing written."); return 1
        try:
            backup = write_config(path, cfg, force=a.force)
        except (InitError, OSError) as e:
            out(str(e)); return 1
        out(f"wrote {_tilde(path)}" + (f" (previous one kept as {_tilde(backup)})" if backup else ""))
        import mind, mversion
        for r in mversion.migrate(mind.load_config()):
            out("migrate: " + mversion.describe(r))
    for line in ollama_advice(state):
        out(line)
    if state != "ok" and not a.embed_model:
        out(f"After that, add \"embed_model\": \"{EMBED_MODEL}\" to {_tilde(path)} (or run `mind init --force "
            f"--embed-model {EMBED_MODEL}` with your values again).")
    found = legacy_hooks()
    if found:
        enabled = plugin_enabled()
        out(f"Found {len(found)} keepsake/mind hook(s) in your Claude Code settings" +
            (": the plugin runs the same hooks, so each would run twice." if enabled else
             " (from a manual install). Once the plugin is installed they would run twice."))
        for f, *r in found:
            out(f"  {_tilde(f)}: {_describe(*r)}")
        out("Remove them with `mind init --adopt-plugin` (backup first; `--dry-run` shows the change), or delete those "
            "entries by hand.")
    return 0

def set_auto_memory_off(mode, out=print):
    """`mind config --auto-memory-off {follow,ignore}`: change only that key of config.json (backup first, atomic
    write). Refused inside Claude Code (it is the user's own choice), with no config.json yet (`mind init` writes the
    first one), for a symlinked config.json and for one that cannot be read as a JSON object (never overwritten).
    Returns the exit code."""
    import mconfig, mind
    if os.environ.get("CLAUDECODE"):
        out(f"refused: `mind config --auto-memory-off {mode}` is your own choice, so it runs only in your own terminal, "
            "not from Claude Code. Nothing changed.")
        return 1
    path = mconfig.config_path()
    if path.is_symlink():  # review B21 R1 M6: never replace a link with a regular file
        out(f"{_tilde(path)} is a symlink; nothing changed. Edit the file it points to: \"auto_memory_off\": \"{mode}\".")
        return 1
    if not path.exists():
        out(f"no keepsake config at {_tilde(path)}: run `mind init` first; nothing changed.")
        return 1
    data = mconfig._json_obj(path)
    if data is None:
        out(f"{_tilde(path)} is not a readable JSON object; nothing changed (fix it, or `mind init --force`).")
        return 1
    data["auto_memory_off"] = mode
    try:
        backup = path.with_name(f"{path.name}.bak-{_utc_stamp()}")
        shutil.copy2(path, backup)
        mind._atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    except OSError as e:
        out(f"not written: {e}"); return 1
    out(f"auto_memory_off: {mode} (written to {_tilde(path)}; previous file kept as {_tilde(backup)})")
    return 0


# ------------------------------------------------------------------ uninstall

def purge_targets(data_dir):
    """keepsake's own entries in the data dir (only these are ever deleted)."""
    d = Path(data_dir)
    found = []
    for n in DATA_FILES + DATA_DIRS:
        p = d / n
        if p.exists() or p.is_symlink():
            found.append(p)
    for g in DATA_GLOBS:
        found += [p for p in sorted(d.glob(g)) if p not in found]
    graphs = d / "graphs"
    if graphs.is_symlink():
        found.append(graphs)  # unlinked, never followed
    elif graphs.is_dir():
        entries = sorted(graphs.iterdir())
        ours = [p for p in entries if GRAPH_ENTRY.fullmatch(p.name) and (p.is_symlink() or p.is_file())]
        found += [graphs] if len(ours) == len(entries) else ours
    return found


def _state_dir_entry(folder, name):
    """True when `name` inside the state dir's backups/, capture/ or trash/ carries keepsake's naming."""
    if folder == "backups":
        import mversion
        return bool(mversion._BACKUP_RE.match(name)) or name.startswith(".tmp-")
    return bool(STATE_DIR_ENTRIES[folder].fullmatch(name))


def state_purge_targets(state_dir, data_dir):
    """keepsake's own entries in an external state dir; [] when the state dir is the data dir's state/ (purged whole
    with it) or missing. backups/, capture/ and trash/ go whole only when every entry in them is keepsake's (or they
    are a symlink, which is unlinked, never followed); otherwise only keepsake's entries in them are listed."""
    d = Path(state_dir)
    if os.path.realpath(d) == os.path.realpath(Path(data_dir) / "state") or not d.is_dir():
        return []
    found = [d / n for n in STATE_FILES if (d / n).exists() or (d / n).is_symlink()]
    for n in STATE_DIRS:
        sub = d / n
        if sub.is_symlink():
            found.append(sub)
        elif sub.is_dir():
            entries = sorted(sub.iterdir())
            ours = [p for p in entries if _state_dir_entry(n, p.name)]
            found += [sub] if len(ours) == len(entries) else ours
    return found + sorted(p for p in d.iterdir() if SESSION_FILE.fullmatch(p.name) and p not in found)


def _delete(p):
    if p.is_symlink() or not p.is_dir():
        p.unlink()
    else:
        shutil.rmtree(p)


def run_uninstall(a, out=print, terminal=None):
    """`mind uninstall [--purge] [--dry-run]`. Returns the exit code."""
    import mind, mconfig, mplatform
    if not a.dry_run and _refuse_in_claude_code("mind uninstall" + (" --purge" if a.purge else ""), out):
        return 1
    out(f"1. Remove the plugin from Claude Code: claude plugin uninstall {PLUGIN_ID}")
    out("2. This tool's old hooks in ~/.claude/settings.json / settings.local.json:")
    try:
        remove_legacy(dry_run=a.dry_run, out=lambda s: out("   " + s))
    except (InitError, OSError) as e:
        out("   " + str(e))
    cfg = mind.load_config()
    keep = [("memory notes", cfg.projects), ("vault", cfg.vault), ("backup repository", cfg.backup)]
    kept = "; ".join(f"{k} {_tilde(v)}" for k, v in keep if v)
    if not a.purge:
        out(f"3. Your data stays in {_tilde(cfg.data_dir)} (`mind uninstall --purge` deletes keepsake's files there). "
            f"Never touched: {kept}.")
        return 0
    data = Path(cfg.data_dir)
    state = Path(mconfig.state_dir())
    folders = [(data, purge_targets(data)), (state, state_purge_targets(state, data))]
    folders = [(d, t) for i, (d, t) in enumerate(folders) if i == 0 or t]
    targets = [p for _, t in folders for p in t]
    where = " and ".join(_tilde(d) for d, _ in folders)
    out(f"3. Purge keepsake's files in {where}. Never deleted: {kept}.")
    if not targets:
        out("   nothing of keepsake's there"); return 0
    for p in targets:
        out(f"   - {_tilde(p)}")
    if a.dry_run:
        out("   dry run: nothing deleted"); return 0
    if os.environ.get("CLAUDECODE"):
        out("   refused: --purge runs only in your own terminal, not from Claude Code. Nothing deleted."); return 1
    text = "\n".join(f"Delete keepsake's files in {d}?\n" + "\n".join(f"  {p.name}" for p in t) for d, t in folders if t)
    text += "\n\nMemory notes, the vault and the backup repository are not deleted."
    code = f"{data.name} {mplatform.code_words(2)}"  # the folder name, so it is clear what goes, plus a random part
    ok = mplatform.tty_confirm(text, "delete them", timeout=120, code=code, terminal=terminal)
    if not ok:
        out(f"   not confirmed ({mplatform.last_reason() or 'the code was not typed'}). Nothing deleted."); return 1
    for p in targets:
        try:
            _delete(p)
        except OSError as e:
            out(f"   could not delete {_tilde(p)}: {type(e).__name__}")
    for d, t in folders:
        if not t:
            continue
        try:
            d.rmdir()
            out(f"   deleted {_tilde(d)}")
        except OSError:
            rest = len(list(d.iterdir())) if d.is_dir() else 0
            out(f"   deleted keepsake's files; {rest} other item(s) left in {_tilde(d)} (not keepsake's data)")
    out(f"   kept: {kept}")
    return 0
