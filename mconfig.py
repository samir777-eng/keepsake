"""mconfig: where mind keeps its settings and data, read in one place. Stdlib only; imports nothing of mind.

  data dir     env MIND_DATA_DIR, else "data_dir" in a config file named by MIND_CONFIG, else ~/.claude/mind when
               it already holds data (config.json or index.db: the first install keeps working unchanged), else
               ~/.claude/keepsake (a new install). Never the plugin's CLAUDE_PLUGIN_DATA: Claude Code deletes that
               folder when the plugin is uninstalled. index.db, inbox.json and state/ live here (MIND_STATE_DIR still
               overrides state/ alone).
  config file  env MIND_CONFIG, else <data dir>/config.json. Missing or unreadable = {} (defaults apply).

Every key is optional; `mind init` writes them all. Keys the file leaves out take GENERIC_DEFAULTS, whatever the data
dir: no personal value ships in the code (a first install keeps its own values by writing them in its config.json).
"""
import json, os, re, unicodedata
from pathlib import Path

GENERIC_DEFAULTS = {
    "user_name": "the user",
    "memory_root": "~/.claude/projects",
    "project_roots": [],
    "vault": None,  # Obsidian vault module off
    "journal": None,  # no journal folder
    "backup": None,  # no private git backup
    "pronoun": "they",  # he / she / they: wording of the extractor prompt and the guard
    "example_project": "my-app",  # the project folder name used in examples (prompt, inbox page)
}
PRONOUNS = {"he": ("he", "his", "types", "clicks"), "she": ("she", "her", "types", "clicks"),
            "they": ("they", "their", "type", "click")}
EXAMPLE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
KEYS = tuple(GENERIC_DEFAULTS)
OPTIONAL_PATHS = ("vault", "journal", "backup")  # null (or "") switches the feature off
NAME_MAX = 40
_BAD_NAME = re.compile(r"[\"`<>{}\\\[\]()*#]")
_ROLE_NAMES = {"assistant", "user", "system", "human", "tool"}
_ROLE_PREFIX = re.compile(r"^\s*(?:assistant|user|system|human|tool)\s*:", re.I)
_JOINERS = {"\u200c", "\u200d"}  # ZWNJ / ZWJ are part of Persian and other spellings


def _expand(p):
    return Path(os.path.expanduser(str(p)))


def legacy_data_dir():
    return Path.home() / ".claude/mind"


def new_data_dir():
    return Path.home() / ".claude/keepsake"


def legacy_in_use():
    """The first install's folder already holds data (a config file or an index), not only a copy of the code."""
    d = legacy_data_dir()
    return (d / "config.json").is_file() or (d / "index.db").is_file()


def default_data_dir():
    return legacy_data_dir() if legacy_in_use() else new_data_dir()


def default_values():
    """The values every key the config file leaves out takes: always GENERIC_DEFAULTS."""
    return GENERIC_DEFAULTS


def config_path():
    if os.environ.get("MIND_CONFIG"):
        return _expand(os.environ["MIND_CONFIG"])
    return (_expand(os.environ["MIND_DATA_DIR"]) if os.environ.get("MIND_DATA_DIR") else default_data_dir()) / "config.json"


def _read_regular(path):
    """B19: the UTF-8 text of `path` only when it is a regular file (OSError for a FIFO, device or folder: never waited
    on). Kept here, stdlib only, because the guard hook imports mconfig alone (mstate/mplatform hold the same rule)."""
    if os.name == "nt":
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    import stat
    fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(22, "not a regular file", str(path))
    except BaseException:
        os.close(fd)
        raise
    with open(fd, "r", encoding="utf-8") as f:
        return f.read()


def read_file(path=None):
    """The raw config file as a dict; {} when it is missing, unreadable or not a JSON object."""
    try:
        data = json.loads(_read_regular(Path(path or config_path())))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def data_dir(raw=None):
    if os.environ.get("MIND_DATA_DIR"):
        return _expand(os.environ["MIND_DATA_DIR"])
    raw = read_file() if raw is None else raw
    if os.environ.get("MIND_CONFIG") and isinstance(raw.get("data_dir"), str) and raw["data_dir"].strip():
        return _expand(raw["data_dir"])  # only a config file outside the data dir can move it
    return default_data_dir()


def state_dir():
    return _expand(os.environ["MIND_STATE_DIR"]) if os.environ.get("MIND_STATE_DIR") else data_dir() / "state"


def name_ok(v):
    """user_name goes into the extractor prompt, dialogs and the guard's JSON: one short line; no control, format,
    line or paragraph separator characters (ZWNJ/ZWJ allowed); no quotes, markup or brackets; not a chat role; no
    injected-instruction phrase."""
    if not isinstance(v, str) or _BAD_NAME.search(v):
        return False
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") and c not in _JOINERS for c in v):
        return False
    v = " ".join(v.split())
    if not v or len(v) > NAME_MAX or v.lower() in _ROLE_NAMES or _ROLE_PREFIX.match(v):
        return False
    import mind  # INJECTION lives there; mind imports mconfig only inside functions
    return not mind.INJECTION.search(v)


def _name(v, default):
    return " ".join(v.split()) if name_ok(v) else default


def _path_ok(v):
    return isinstance(v, str) and bool(v.strip()) and "\x00" not in v


def _recall_ok(k, v):
    """A recall setting must have the type of its default in RECALL_DEFAULTS (int, float, str or bool)."""
    if k == "agent_prompt_memory":
        return isinstance(v, bool)
    if k not in RECALL_DEFAULTS:
        return True  # unknown keys are ignored by recall
    if k in _RECALL_CHOICES:
        return isinstance(v, str) and v in _RECALL_CHOICES[k]
    want = RECALL_DEFAULTS[k]
    if isinstance(want, bool):
        return isinstance(v, bool)
    if isinstance(want, int) and not (isinstance(v, int) and not isinstance(v, bool)):
        return False
    if isinstance(want, float) and (not isinstance(v, (int, float)) or isinstance(v, bool)):
        return False
    if isinstance(want, (int, float)):
        lo, hi, lo_open = _RECALL_RANGES.get(k, (None, None, False))
        return ((lo is None or (v > lo if lo_open else v >= lo)) and (hi is None or v <= hi))
    return isinstance(v, type(want))


# Recall settings (config "recall": {...}) and their defaults; mindex uses this dict. Kept here, not imported from
# mindex, so mconfig loads without the rest of mind (guard.py may run under the system Python 3.9).
RECALL_DEFAULTS = {"max_notes": 2, "min_prompt_words": 4, "gate_mode": "pct", "top": 10,
            "bm25_min_alone": 14.0,  # retired in B5 (the keyword gate below replaced it); still accepted in old configs
            # session in project A, note from project B: its gate + this. 0.10 from 2026-11-22 (5 judged injections, 0
            # useful) until B23 (2026-12-03): 0.20 with outside_sibling_top 0 cut wrong notes 16 -> 10 on 14 days of
            # real prompts (judged, no useful lost) and 12 -> 4 on a blind held-out set (1 useful lost); PLAN.md B23
            "other_project_margin": 0.20,
            "outside_margin": 0.05,  # session outside every project (outside_project_ok, chosen on eval dev)
            # session outside every project: a project's note may also pass because another note of its project ranks
            # in the top N vector hits. 0 = that route is off (B23, same measurement); 10 = the pre-B23 behaviour
            "outside_sibling_top": 0,
            "rel_margin": 0.01,
            "z_min": 3.0,  # the note must stand out from all notes for this prompt (eval/stand_out.py, chosen on dev)
            "session_token_budget": 1500,  # approx tokens (chars/4) recall may inject into one session's main context
            # PreToolUse(Agent): full text of the standing rules whose cosine with the task prompt clears the bar;
            # chosen on the dev half of 80 judge-labelled subagent prompts (2026-11-23)
            "agent_rules_min_cos": 0.48, "agent_rules_max": 2,
            # Keyword-only recall (no vector hits: no embed_model, Ollama down, no vectors yet); B5, eval/gate_bm25.py,
            # chosen on the dev half. A note fires when it is in the top 10 lexical hits, its BM25 is above
            # max(bm25_gate_floor, its own bm25_gate_pct percentile vs other projects' past prompts) and its z over all
            # indexed notes (non-matching = 0; capped at 0.9 x sqrt(N-1) for tiny corpora) is >= bm25_z_min; a 2nd note
            # must score >= bm25_rel x the best. A note not calibrated yet fires only as top-1 with BM25 >=
            # bm25_fallback_k x sqrt(query tokens).
            # bm25_gate_floor applies from 13 notes up; below, it and the fallback bar shrink (mindex.keyword_floor_scale)
            "bm25_gate_pct": 0.98, "bm25_gate_floor": 8.0, "bm25_z_min": 3.0, "bm25_rel": 0.7, "bm25_fallback_k": 5.0,
            # session in project A, note from project B: BM25 above its gate x 3. Not measurable on the dev half (no
            # session projects); set from one judge pass on 99 held-out prompts with session projects: other-project
            # notes were the main wrong injections; 2.0 cut wrong 24% -> 18% and lost no useful note (judged, not held-out)
            "bm25_other_project_margin": 2.0,
            # session outside every project, lone note of a project (no sibling in the top 10, project not named):
            # BM25 above its gate x (1 + this). 0.0 was chosen on dev (0.25 and 0.5 each lost a dev hit).
            "bm25_outside_margin": 0.0,
            # B9 spike (bench/B9-SPIKE.md): candidate harm-cutting rules applied after the gate (mindex.harm_rules).
            # Every one is OFF at its default (0), so recall behaves exactly as before; nothing here is shipped on.
            # coverage = share of the prompt's IDF weight (its distinct index words, BM25's idf over this index; a word
            # no note contains weighs most) that the note contains (title, description or body).
            "bm25_min_coverage": 0.0, "bm25_second_coverage": 0.0, "bm25_min_gap": 0.0,  # keyword-only path
            "min_coverage": 0.0, "second_coverage": 0.0, "lex_agree_top": 0,  # meaning + keywords path
            # B11: flag a shown note whose cited file is gone ("missing"), or also newer than the note's last check
            # ("changed"); "off" = the old "mentions a missing path" mark only. Default "missing": the owner's choice
            # on b11-verify.html, 2026-11-25 (bench/B11-VERIFY.md)
            "verify_at_read": "missing",
            # B25 step 10: a recalled note that cites a file of the session project's code graph gets one "code:" line
            # (what the file defines, who imports it; names and paths only; at most 3 notes; 50 ms). Owner's
            # decision 3 (2026-12-09): on
            "code_line": True}
_RECALL_CHOICES = {"verify_at_read": ("off", "missing", "changed")}
# (low, high, low excluded) for the keyword gate's and other recall numbers; out of range = invalid (default used, reported)
_RECALL_RANGES = {"bm25_gate_pct": (0, 1, True), "bm25_rel": (0, 1, True), "bm25_gate_floor": (0, None, False),
                  "bm25_z_min": (0, None, False), "bm25_fallback_k": (0, None, False),
                  "bm25_other_project_margin": (0, None, False), "bm25_outside_margin": (0, None, False),
                  "bm25_min_coverage": (0, 1, False), "bm25_second_coverage": (0, 1, False),
                  "bm25_min_gap": (0, None, False), "min_coverage": (0, 1, False), "second_coverage": (0, 1, False),
                  "lex_agree_top": (0, None, False), "outside_sibling_top": (0, None, False)}
_CHECKS = {
    "user_name": name_ok,
    "memory_root": _path_ok,
    "project_roots": lambda v: _path_ok(v) or (isinstance(v, list) and all(_path_ok(r) for r in v)),
    "vault": lambda v: v is None or v is False or isinstance(v, str),
    "journal": lambda v: v is None or v is False or isinstance(v, str),
    "backup": lambda v: v is None or v is False or isinstance(v, str),
    "pronoun": lambda v: isinstance(v, str) and v in PRONOUNS,
    "example_project": lambda v: isinstance(v, str) and bool(EXAMPLE_RE.fullmatch(v)),
    "data_dir": _path_ok,
    "embed_model": lambda v: v is None or _path_ok(v),
    "capture": lambda v: isinstance(v, bool),
    "hold_unapproved": lambda v: isinstance(v, bool),  # B6c: false = waiting notes are injected with a label
    "tools_show_beta": lambda v: isinstance(v, bool),  # B13: true = approved `beta` tools are injected too
    "capture_daily_max": lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0,
    "recall": lambda v: isinstance(v, dict),
    "ui_language": lambda v: isinstance(v, str) and v in ("en", "ar"),  # `mind serve` page; absent = the page decides
    # B21: when Claude Code's auto memory is off, "follow" = keepsake adds and proposes no memory notes there; "ignore"
    # = keepsake keeps working. Absent or invalid = "follow"
    "auto_memory_off": lambda v: isinstance(v, str) and v in ("follow", "ignore"),
    "graph": lambda v: isinstance(v, dict),  # B25: code graph settings (GRAPH_DEFAULTS)
    "app_notifications": lambda v: isinstance(v, bool),  # B27: the desktop app's notifications; absent = on
}
# B27: the only keys the desktop app may write (`mind app settings-set`, update). None of them makes fewer notes wait.
APP_KEYS = ("ui_language", "app_notifications")
# B25 (review round 1 minor 8): auto_build false = session start no longer builds the session project's code graph
# in the background (`mind graph build` still works by hand)
GRAPH_DEFAULTS = {"auto_build": True}


def graph_setting(key):
    """One code graph setting from the config file (invalid or absent: its default)."""
    g = read_clean().get("graph")
    return g.get(key, GRAPH_DEFAULTS[key]) if isinstance(g, dict) else GRAPH_DEFAULTS[key]


def clean(raw, problems=None):
    """The config file with every invalid value left out (so its default applies); each one is appended to
    `problems` ('recall.<key>' for a recall setting). Never raises."""
    bad = problems if problems is not None else []
    out = {}
    for k, v in (raw or {}).items():
        check = _CHECKS.get(k)
        if check and not check(v):
            bad.append(k)
            continue
        if k == "recall":
            v = dict(v)
            for rk in list(v):
                if not _recall_ok(rk, v[rk]):
                    bad.append(f"recall.{rk}")
                    del v[rk]
        if k == "graph":
            v = dict(v)
            for gk in list(v):
                if gk in GRAPH_DEFAULTS and not isinstance(v[gk], type(GRAPH_DEFAULTS[gk])):
                    bad.append(f"graph.{gk}")
                    del v[gk]
        out[k] = v
    return out


def read_clean():
    """The config file, invalid values left out (see clean)."""
    return clean(read_file())


def update(values):
    """B27: write `values` (keys of APP_KEYS only, each valid for its _CHECKS rule) into config.json and return the new
    clean settings. Every other key keeps its value and place; the file is replaced atomically (a temp file beside it,
    then os.replace) and keeps its mode. ValueError, nothing written: an unknown or invalid key, no values, a symlinked
    config.json, or one that is not a readable JSON object (never overwritten). A missing file is created."""
    if not isinstance(values, dict) or not values:
        raise ValueError("no settings to change")
    for k, v in values.items():
        if k not in APP_KEYS:
            raise ValueError(f"{str(k)[:40]!r} cannot be changed here")
        if not _CHECKS[k](v):
            raise ValueError(f"{k} cannot be {str(v)[:40]!r}")
    path = config_path()
    if path.is_symlink():
        raise ValueError(f"{path.name} is a symlink; edit the file it points to")
    data, mode = {}, None
    if path.exists():
        try:
            data = json.loads(_read_regular(path))
            mode = os.stat(path).st_mode & 0o7777
        except (OSError, ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise ValueError(f"{path.name} is not a readable JSON object; nothing changed")
    data.update(values)
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return clean(data)

def settings(raw=None, defaults=None, problems=None):
    """Resolved values: {user_name: str, memory_root: Path, project_roots: [Path], vault/journal/backup: Path|None,
    pronoun, example_project, data_dir: Path, auto_memory: Path|None}. A key whose file value is invalid falls back to
    its default and is appended to `problems` (shown by `mind config --show` and `mind doctor`). For vault, journal
    and backup, null, false and "" all mean off. Never raises on a bad config file."""
    d = dict(defaults or default_values())
    raw = clean(read_file() if raw is None else raw, problems)
    out = {"user_name": _name(raw.get("user_name"), _name(d["user_name"], "the user"))}
    out["memory_root"] = _expand(raw.get("memory_root") or d["memory_root"])
    roots = raw.get("project_roots", d["project_roots"])
    roots = [roots] if isinstance(roots, str) else roots
    out["project_roots"] = [_expand(r) for r in roots if r.strip()]
    for k in OPTIONAL_PATHS:
        v = raw[k] if k in raw else d[k]
        out[k] = _expand(v) if isinstance(v, str) and v.strip() else None
    out["pronoun"] = raw.get("pronoun", d["pronoun"])
    out["example_project"] = raw.get("example_project", d["example_project"])
    out["data_dir"] = data_dir(raw)
    out["auto_memory"] = auto_memory_dir()
    return out


def problems():
    """Config keys whose file value is invalid (their default is used)."""
    bad = []
    settings(problems=bad)
    return bad


# ------------------------------------------------------------------ Claude Code's auto-memory settings (B21)
# Read from: managed settings (managed-settings.json + managed-settings.d/*.json), the user settings
# ($CLAUDE_CONFIG_DIR or ~/.claude: settings.local.json over settings.json) and, for autoMemoryEnabled: false only, a
# project's own .claude/settings.local.json / settings.json (cwd up to its repo root, else cwd only). Not read: `--settings` on the
# command line (hooks cannot see it), MDM plists, the Windows registry and server-managed settings.
DISABLE_ENV = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
AUTO_MEMORY_MODES = ("follow", "ignore")


def managed_dir():
    """The folder of Claude Code's managed-settings.json on this platform (tests replace this function)."""
    import sys
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if os.name == "nt":
        return Path(r"C:\Program Files\ClaudeCode")
    return Path("/etc/claude-code")


def _json_obj(path):
    """A settings file as a dict; None when it is missing, unreadable, a FIFO (B19) or not a JSON object."""
    try:
        data = json.loads(_read_regular(path))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _managed_files(mdir=None):
    """managed-settings.json, then every managed-settings.d/*.json (not hidden) in alphabetical order: later wins."""
    d = Path(mdir) if mdir is not None else managed_dir()
    out = [d / "managed-settings.json"]
    try:
        out += sorted((f for f in (d / "managed-settings.d").iterdir()
                       if f.name.endswith(".json") and not f.name.startswith(".")), key=lambda f: f.name)
    except OSError:
        pass
    return out


def _user_files(env=None, home=None):
    """The user settings, lowest first: settings.json, then settings.local.json (in $CLAUDE_CONFIG_DIR, else
    <home>/.claude)."""
    env = os.environ if env is None else env
    base = _expand(env["CLAUDE_CONFIG_DIR"]) if env.get("CLAUDE_CONFIG_DIR") else Path(home or Path.home()) / ".claude"
    return [base / "settings.json", base / "settings.local.json"]


def _last(files, key, ok):
    """(value, file) of the last file in `files` whose `key` passes `ok`; (None, None) when none does."""
    found = (None, None)
    for f in files:
        data = _json_obj(f)
        if data is not None and key in data and ok(data[key]):
            found = (data[key], f)
    return found


def _tilde_str(p):
    home, s = str(Path.home()), str(p)
    return "~" + s[len(home):] if s.startswith(home + os.sep) else s


def auto_memory_state(cwd=None, env=None, home=None, mdir=None):
    """Is Claude Code's auto memory off here? {"off": bool, "why": str, "scope": "everywhere"|"project"|None}.
    Order: CLAUDE_CODE_DISABLE_AUTO_MEMORY "0" forces it on and "1" turns it off everywhere (any other value is
    ignored); else a bool autoMemoryEnabled in managed settings decides, then a user `false` turns it off everywhere;
    then a project's own .claude/settings*.json (cwd up to its repo root, else cwd only) with `false` turns it off for that project.
    A project `true` is ignored: a repository file may switch keepsake off, never on. Unreadable files = not set."""
    env = os.environ if env is None else env
    v = env.get(DISABLE_ENV)
    if v == "0":
        return {"off": False, "why": f"forced on by {DISABLE_ENV}=0", "scope": None}
    if v == "1":
        return {"off": True, "why": f"{DISABLE_ENV}=1", "scope": "everywhere"}
    is_bool = lambda x: isinstance(x, bool)
    for kind, files in (("managed", _managed_files(mdir)), ("user", _user_files(env, home))):
        val, f = _last(files, "autoMemoryEnabled", is_bool)
        if val is False:
            return {"off": True, "why": f"autoMemoryEnabled: false in {_tilde_str(f)}", "scope": "everywhere"}
        if val is True and kind == "managed":
            return {"off": False, "why": f"autoMemoryEnabled: true in {_tilde_str(f)}", "scope": None}
    for f in _project_files(cwd):
        data = _json_obj(f)
        if data is not None and data.get("autoMemoryEnabled") is False:
            return {"off": True, "why": f"autoMemoryEnabled: false in {_tilde_str(f)}", "scope": "project"}
    return {"off": False, "why": "", "scope": None}


def _project_files(cwd):
    """A project's own settings files, nearest folder first (settings.local.json before settings.json), from cwd up to
    the first folder holding .git (as Claude Code finds the project root). Without a repository above cwd, only cwd's
    own .claude/ counts (Claude Code then uses cwd as the project root): an ancestor's .claude/ (~/.claude, /tmp/.claude)
    is never read as project settings (review B21 R1 I1)."""
    if not cwd:
        return []
    try:
        here = Path(cwd).resolve()
        own = lambda d: [d / ".claude/settings.local.json", d / ".claude/settings.json"]
        out = []
        for d in [here, *here.parents]:
            out += own(d)
            if (d / ".git").exists():
                return out
        return own(here)
    except (OSError, RuntimeError, ValueError):
        return []


def auto_memory_mode(raw=None):
    """config auto_memory_off: "follow" (default; also for an invalid value) or "ignore"."""
    v = clean(read_file() if raw is None else raw).get("auto_memory_off")
    return v if v in AUTO_MEMORY_MODES else "follow"


def effective_off(cwd=None, raw=None, env=None, home=None, mdir=None):
    """The auto-memory state when keepsake must add and propose no memory notes here (off and mode "follow"), else
    None. The mode is read first: with "ignore" no Claude Code settings file is read at all."""
    if auto_memory_mode(raw) != "follow":
        return None
    st = auto_memory_state(cwd, env, home, mdir)
    return st if st["off"] else None


def auto_memory_line(cwd=None, raw=None):
    """`mind status` / `mind doctor`: one line naming the state and the mode."""
    mode, st = auto_memory_mode(raw), auto_memory_state(cwd)
    tail = f"(auto_memory_off: {mode})"
    if not st["off"]:
        return f"auto memory: on, {st['why']} {tail}" if st["why"].startswith("forced") else f"auto memory: on {tail}"
    what = "keepsake follows it: no memory notes added or proposed here" if mode == "follow" else "keepsake keeps working"
    return f"auto memory: off ({st['why']}), {what} {tail}"


def session_off_line(st):
    """The session-start line when keepsake follows Claude Code's auto memory off."""
    return (f"keepsake: Claude Code's auto memory is off ({st['why']}), so keepsake adds no memory notes here "
            "(auto_memory_off: follow)")


def _memory_dir_value(v):
    return isinstance(v, str) and (v.startswith("/") or v.startswith("~/"))


def _auto_memory_found(home=None, env=None, mdir=None):
    """(path, "managed" | "user") of autoMemoryDirectory, or (None, None)."""
    for kind, files in (("managed", _managed_files(mdir)), ("user", _user_files(env, home))):
        v, _ = _last(files, "autoMemoryDirectory", _memory_dir_value)
        if v:
            return (Path(os.path.expanduser(v)) if v.startswith("~/") else Path(v)), kind
    return None, None


def auto_memory_dir(home=None, env=None, mdir=None):
    """Claude Code's `autoMemoryDirectory`, or None: from managed settings (file + managed-settings.d, which win),
    else the user settings ($CLAUDE_CONFIG_DIR or ~/.claude: settings.local.json over settings.json). Per the Claude
    Code docs it is the auto-memory directory itself (MEMORY.md + one file per memory), must be absolute or start with
    "~/", and replaces the per-project ~/.claude/projects/<slug>/memory dir. Set there it applies to every session, so
    mind treats it as the global memory directory (a note in it with `metadata.project` belongs to that project).
    Never read from a project's own .claude/settings*.json: a cloned repository could point recall at notes it ships,
    and keepsake cannot see Claude Code's workspace trust."""
    return _auto_memory_found(home, env, mdir)[0]


def slug(path):
    """Claude Code's folder name for a path under ~/.claude/projects: every non-alphanumeric character becomes '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def user_name():
    return settings()["user_name"]


def words():
    """(user name, he/she/they, his/her/their, 'types'/'type', 'clicks'/'click', example project)."""
    s = settings()
    return (s["user_name"], *PRONOUNS[s["pronoun"]], s["example_project"])


def guard_reason():
    name, he, _his, types, clicks, _ex = words()
    return f"Memory decisions are made only by {name} ({he} {types} the decision in the chat and {clicks} Save)."


def possessive(name, start=False):
    """"Lina's" / "the user's"; start=True capitalises the first letter for the start of a sentence."""
    s = f"{name}'s"
    return s[:1].upper() + s[1:] if start else s


def show(defaults=None):
    """`mind config --show`: every resolved value (paths as strings, null = off) and where each came from."""
    raw = read_file()
    bad = []
    s = settings(raw, defaults, bad)
    out = {"config_file": str(config_path()), "config_file_found": config_path().is_file()}
    for k, v in s.items():
        out[k] = [str(x) for x in v] if isinstance(v, list) else (str(v) if isinstance(v, Path) else v)
    src = {k: ("default (file value invalid)" if k in bad else "file" if k in raw else "default") for k in KEYS}
    out["auto_memory_off"] = auto_memory_mode(raw)
    g = clean(raw).get("graph")
    out["graph"] = {**GRAPH_DEFAULTS, **(g if isinstance(g, dict) else {})}
    for k in ("embed_model", "capture", "capture_daily_max", "hold_unapproved", "recall", "ui_language", "auto_memory_off",
              "graph"):
        src[k] = "default (file value invalid)" if k in bad or any(b.startswith(k + ".") for b in bad if k == "graph") \
            else "file" if k in raw else "default"
    out["invalid"] = bad
    src["data_dir"] = ("env MIND_DATA_DIR" if os.environ.get("MIND_DATA_DIR") else
                       "default (file value invalid)" if "data_dir" in bad else
                       "file" if os.environ.get("MIND_CONFIG") and raw.get("data_dir") else
                       "default (existing ~/.claude/mind data)" if legacy_in_use() else
                       "default (new install: ~/.claude/keepsake)")
    kind = _auto_memory_found()[1]
    src["auto_memory"] = ("managed settings (autoMemoryDirectory)" if kind == "managed" else
                          "Claude Code settings (autoMemoryDirectory)" if kind else "not set")
    out["state_dir"] = str(state_dir())
    out["sources"] = src
    return out

