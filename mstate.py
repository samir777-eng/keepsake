"""mstate: small local state for the memory hooks (health log, receipts, mute, pause). Stdlib only, no network.

Everything lives in <data dir>/state/ (~/.claude/mind/state by default; MIND_STATE_DIR overrides it; tests use a temp dir). Nothing here ever
stores prompt text: only note paths, scores, receipt ids, times and session ids.
"""
import json, os, re, tempfile, time, traceback
from contextlib import contextmanager
from pathlib import Path

LOG_MAX = 1_000_000  # mind.log / injections.jsonl rotate to <name>.1 past this size


def root(state_dir=None):
    import mconfig
    return Path(state_dir) if state_dir else mconfig.state_dir()


def _rotate(path, cap):
    try:
        if path.stat().st_size > cap:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def _append(path, line, cap=LOG_MAX):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate(path, cap)
        with open_append(path) as f:
            f.write(line.rstrip("\n") + "\n")
    except OSError:
        pass


def read_bytes(path):
    """Path.read_bytes for a regular file only (B19: never blocks on a FIFO; OSError for anything else)."""
    import mplatform
    with open(mplatform.regular_source(path, os.O_RDONLY), "rb") as f:
        return f.read()


def read_text(path, encoding="utf-8", errors=None):
    """Path.read_text(encoding, errors) for a regular file only (same newline handling; B19: never blocks on a FIFO).
    The encoding is looked up before the file is opened, so open() cannot fail on it after taking the descriptor."""
    import codecs, mplatform
    codecs.lookup(encoding)
    with open(mplatform.regular_source(path, os.O_RDONLY), "r", encoding=encoding, errors=errors) as f:
        return f.read()


def not_special(path):
    """B19: raise OSError when `path` exists and is not a regular file (a FIFO, device or folder), before a library that
    opens it itself (sqlite) could block on it. Nothing when it is missing or regular; Windows: nothing (no FIFOs)."""
    if os.name == "nt":
        return
    import stat
    try:
        mode = os.stat(str(path)).st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise OSError(22, "not a regular file", str(path))


def sqlite_files_ok(path):
    """B19 R5: raise OSError when the SQLite file `path` or one of the files SQLite opens beside it (-wal, -shm,
    -journal) exists and is not a regular file, before sqlite3.connect could block on a FIFO there."""
    for base in dict.fromkeys((str(path), os.path.realpath(str(path)))):  # R6: SQLite opens them beside a link's target
        for p in (base, base + "-wal", base + "-shm", base + "-journal"):
            not_special(p)


def open_append(path, errors=None):
    """open(path, "a", encoding="utf-8", newline="") for a regular file only (created when missing): a FIFO, device
    or folder raises OSError at once instead of blocking the hook (B19)."""
    import mplatform
    return open(mplatform.regular_source(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT), "a", encoding="utf-8",
                errors=errors, newline="")


def _read_json(path, default):
    try:
        return json.loads(read_text(path, encoding="utf-8"))
    except (OSError, ValueError):
        return default


@contextmanager
def _locked(state_dir=None):
    """One small machine-wide lock for read-modify-write of muted.json and pause.json."""
    d = root(state_dir); d.mkdir(parents=True, exist_ok=True)
    import mplatform
    with mplatform.lock(d / ".state.lock"):
        yield


def _write_json(path, data):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)  # a failed write never leaves its hidden temp file behind
        raise


# ------------------------------------------------------------------ 1. health (silent failures look like "no memory")

KEYWORD_ONLY = "recall ran keyword-only (Ollama not reachable)"
NO_VECTORS = "recall ran keyword-only (no embeddings in the index yet)"
BUDGET_SPENT = "session memory budget spent"
RULES_FULL = "subagent rules sent as the full digest (meaning search not available)"
RULES_CUT = "subagent rules block cut at its size cap (some rules not sent)"


def log_event(kind, msg, state_dir=None, cap=LOG_MAX):
    """kind: 'error', 'degraded' or 'info'. One tab-separated line in state/mind.log (rotating, ~1 MB)."""
    msg = " ".join(str(msg).split())[:300]
    _append(root(state_dir) / "mind.log", f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{kind}\t{msg}", cap)


def log_error(where, err, state_dir=None):
    """Log an exception by type and code location only (an exception message could echo prompt text)."""
    tb = traceback.extract_tb(err.__traceback__)
    loc = f" at {Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else ""
    log_event("error", f"{where}: {type(err).__name__}{loc}", state_dir)


def recent_events(hours=24, state_dir=None):
    """[(iso_time, kind, msg)] from the last `hours`, oldest first."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - hours * 3600))
    out = []
    for name in ("mind.log.1", "mind.log"):
        try:
            lines = read_text(root(state_dir) / name, encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            parts = line.split("\t", 2)
            if len(parts) == 3 and parts[0] >= cutoff:
                out.append(tuple(parts))
    return out


def hooks_err(state_dir=None, hours=24):
    """Last lines of state/hooks.err (stderr of the hook commands) if it changed in the last `hours`."""
    p = root(state_dir) / "hooks.err"
    try:
        if p.stat().st_size == 0 or time.time() - p.stat().st_mtime > hours * 3600:
            return []
        return [l for l in read_text(p, encoding="utf-8", errors="replace").splitlines() if l.strip()][-5:]
    except OSError:
        return []


def trim_hooks_err(state_dir=None, cap=LOG_MAX, keep=200_000):
    p = root(state_dir) / "hooks.err"
    try:
        if p.stat().st_size > cap:
            data = read_bytes(p)[-keep:]
            p.write_bytes(data[data.find(b"\n") + 1:])
    except OSError:
        pass


def health_summary(state_dir=None, hours=24):
    """{'degraded': {msg: count}, 'errors': [msgs], 'hooks_err': [lines]} for the last `hours`."""
    deg, errs = {}, []
    for _, kind, msg in recent_events(hours, state_dir):
        if kind == "degraded":
            deg[msg] = deg.get(msg, 0) + 1
        elif kind == "error":  # "info" lines (the approval baseline) are a record, not a health problem
            errs.append(msg)
    return {"degraded": deg, "errors": errs, "hooks_err": hooks_err(state_dir, hours)}


def health_line(state_dir=None):
    """One short session-start line, or "" when the last 24 h were clean."""
    h = health_summary(state_dir)
    parts = [f"{msg} {n}× today" for msg, n in sorted(h["degraded"].items(), key=lambda x: -x[1])[:2]]
    n_err = len(h["errors"]) + (1 if h["hooks_err"] else 0)
    if n_err:
        parts.append(f"{len(h['errors'])} hook error(s)" if h["errors"] else "hook errors in hooks.err")
    return "mind: " + "; ".join(parts) + " — see `mind doctor`" if parts else ""


def doctor_issues(state_dir=None):
    h = health_summary(state_dir)
    out = [("warn", f"{msg}: {n}× in the last 24 h (start Ollama: `ollama serve`)" if "Ollama" in msg else f"{msg}: {n}× in the last 24 h")
           for msg, n in h["degraded"].items()]
    if h["errors"]:
        out.append(("warn", f"{len(h['errors'])} hook error(s) in the last 24 h ({root(state_dir) / 'mind.log'}); latest: "
                    + " | ".join(h["errors"][-3:])))
    if h["hooks_err"]:
        out.append(("warn", f"hook stderr in {root(state_dir) / 'hooks.err'} (clear it once fixed); latest: " + " | ".join(h["hooks_err"][-3:])))
    return out


# ------------------------------------------------------------------ 2. receipts, why, mute, token stats

def approx_tokens(text):
    return (len(text) + 3) // 4


def new_receipt():
    return "r-" + os.urandom(3).hex()


def record_injection(session, hook, rid, notes, approx, cwd_project=None, keyword_only=False, state_dir=None):
    """One JSON line per injected block. notes: [{path, cos, gate, z, project, bm25}] (+ "copy", a bool, when the note
    has it: an offload backup copy, B16; + "held", a bool, when given: a held note named by a pointer line, B18).
    Never prompt text."""
    rnd = lambda x: round(x, 4) if isinstance(x, float) else x
    keep = lambda n: {**{k: rnd(n.get(k)) for k in ("path", "cos", "gate", "z", "project", "bm25")},
                      **({"copy": bool(n["copy"])} if "copy" in n else {}),
                      **({"held": bool(n["held"])} if "held" in n else {}),
                      **({"code": str(n["code"])[:160]} if n.get("code") else {})}  # B25: the file a code line described
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": str(session or "")[:80], "hook": hook, "id": rid,
           "notes": [keep(n) for n in notes],
           "approx_tokens": int(approx), "cwd_project": cwd_project, "keyword_only": bool(keyword_only)}
    _append(root(state_dir) / "injections.jsonl", json.dumps(rec, ensure_ascii=False))


def injections(days=None, state_dir=None):
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400)) if days else ""
    out = []
    for name in ("injections.jsonl.1", "injections.jsonl"):
        try:
            lines = read_text(root(state_dir) / name, encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("ts", "") >= cutoff:
                out.append(r)
    return out


def find_receipt(rid, state_dir=None):
    return next((r for r in reversed(injections(state_dir=state_dir)) if r.get("id") == rid), None)


def _same(a, b):
    norm = lambda s: re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")
    return norm(a) == norm(b)


_PLAIN_NAME = re.compile(r"[A-Za-z0-9._-]{1,60}")


def held_name(path):
    """B18: how a held note is named in a pointer line (and by `mind why`): its file stem when it is a plain name
    ([A-Za-z0-9._-], 1-60 characters) that does not read like a prompt injection once ._- are read as spaces, else
    "a note". Never its description or body."""
    stem = Path(str(path or "")).stem
    if not _PLAIN_NAME.fullmatch(stem):
        return "a note"
    import mind
    return "a note" if mind.INJECTION.search(re.sub(r"[._-]+", " ", stem)) else stem


def tool_shown(path):
    """B19 R1 M3: a tools receipt's "tool:<name>" as the tool's name when it passes the tools registry's name rule,
    else "a tool"."""
    import mtools
    name = str(path or "").split(":", 1)[-1]
    return name if mtools.NAME_RE.fullmatch(name) else "a tool"


def explain(rec):
    """One plain sentence per note of a receipt (B25: and the code line, when one was shown under it)."""
    out = _explain(rec)
    notes = rec.get("notes", [])
    if len(out) == len(notes):
        for i, n in enumerate(notes):
            code = n.get("code")
            if code:
                shown = code if re.fullmatch(r"[\w./ -]{1,160}", str(code)) else "a file"
                out[i] += f" A code line under it described {shown} from the project's code graph."
    return out


def _explain(rec):
    out = []
    for n in rec.get("notes", []):
        name = held_name(n.get("path"))  # B19: a plain, harmless stem, else "a note" (tools/offload: their own wording)
        if rec.get("hook") == "tools":  # B13: the path is "tool:<name>"
            out.append(f"{tool_shown(n.get('path'))}: an in-house tool the user approved (tools "
                       "registry, `mind tools list`); every session and subagent gets the list.")
            continue
        if rec.get("hook") == "offload":  # B16: the path is "offload:<original>"
            what = ("has a backup copy on another drive (the original is still here)" if n.get("copy")
                    else "was moved off this computer")
            out.append(f"{offload_shown(n.get('path'))}: a file the prompt names that {what} (offload registry); "
                       "`mind offload where` gives details.")
            continue
        if n.get("held"):  # B18: a pointer line named it; its text stayed out
            out.append(f"{held_name(n.get('path'))}: waits for the user's approval; only its name was shown.")
            continue
        if rec.get("hook") == "subagent-start":
            out.append(f"{name}: a standing rule (feedback/user note); every subagent gets these.")
            continue
        if rec.get("hook") == "agent-rules":
            cos = n.get("cos")
            if isinstance(cos, (int, float)):
                out.append(f"{name}: a standing rule matched to the subagent's task by meaning {cos:.2f}; sent in full.")
            elif n.get("bm25") is not None:
                out.append(f"{name}: a standing rule matched to the subagent's task by keywords; sent in full.")
            else:
                out.append(f"{name}: a standing rule sent with every other one, because meaning search was not available.")
            continue
        if n.get("cos") is not None and n.get("gate") is not None:
            why = f"matched by meaning {n['cos']:.2f} vs its usual {n['gate']:.2f}"
            if n.get("z") is not None:
                why += f", standing out from the other notes (z {n['z']:.1f})"
        elif n.get("cos") is not None:
            why = f"matched by meaning {n['cos']:.2f} (new note, judged against all notes)"
        elif n.get("bm25") is not None and n.get("gate") is not None:  # the keyword-only gate (B5)
            why = f"matched by keywords: bm25 {n['bm25']:.1f} vs gate {n['gate']:.1f}"
            if n.get("z") is not None:
                why += f", standing out from all notes (z {n['z']:.1f})"
        else:  # keyword_only marks a degraded run (Ollama down / no vectors); otherwise keyword-only was the setup
            why = ("matched by keywords only (meaning search was not available)" if rec.get("keyword_only")
                   else "matched by keywords (keyword-only recall)")
            if n.get("bm25") is not None:
                why += f"; bm25 {n['bm25']:.1f}"
        proj = n.get("project")
        if not proj or str(proj).startswith("-"):
            where = "it is a global note"
        elif rec.get("cwd_project") and _same(proj, rec["cwd_project"]):
            where = "it is from this project"
        else:
            where = f"it is from project {proj}" + (", so it had to clear a higher bar" if rec.get("cwd_project") else "")
        out.append(f"{name}: {why}; {where}.")
    return out


def offload_shown(path, cfg=None):
    """An offload receipt's "offload:<original>" key as the original, `~/…` under the home folder: the registry item's
    own spelling when it is still registered (the key is lowercased on case-insensitive systems), else the key."""
    key = str(path or "")
    p = key[len("offload:"):] if key.startswith("offload:") else key
    try:
        import moffload
        hit = next((i for i in moffload.load(cfg) if moffload.key(i) == key), None)
        return moffload.tilde(hit["orig"] if hit else p)
    except Exception:
        return p


def why(rid, state_dir=None):
    rec = find_receipt(rid, state_dir)
    return explain(rec) if rec else []


def muted(state_dir=None):
    return set(_read_json(root(state_dir) / "muted.json", []))


def _resolve_note(cfg, note):
    p = Path(os.path.expanduser(str(note)))
    if p.suffix == ".md" and p.exists():
        return p
    import mind
    f = mind.find_note(cfg, note)
    if not f:
        raise SystemExit(f"no memory note named '{note}'")
    return f


def update_muted(add=(), remove=(), state_dir=None):
    """Add/remove muted note paths under the state lock. Returns the new set."""
    with _locked(state_dir):
        m = (muted(state_dir) | {str(x) for x in add}) - {str(x) for x in remove}
        _write_json(root(state_dir) / "muted.json", sorted(m))
    return m


def mute(cfg, note, state_dir=None):
    """Never inject this note again (until unmute). Returns its path."""
    p = _resolve_note(cfg, note)
    update_muted(add=[p], state_dir=state_dir)
    return p


def unmute(cfg, note, state_dir=None):
    try:
        p = str(_resolve_note(cfg, note))
    except SystemExit:
        p = str(note)
    with _locked(state_dir):
        m = muted(state_dir)
        hit = {x for x in m if x == p or Path(x).stem == Path(p).stem}
        _write_json(root(state_dir) / "muted.json", sorted(m - hit))
    return sorted(hit)


def session_tokens(state_dir, session):
    """Tokens already injected into this session's main context (kept in the session's recall state file)."""
    sid = re.sub(r"[^A-Za-z0-9_-]", "", str(session or ""))[:80]
    if not sid:
        return 0
    st = _read_json(root(state_dir) / f"{sid}.json", {})
    if not isinstance(st, dict):
        return 0
    return int(st.get("tokens", 0)) + int(st.get("code_tokens", 0))  # B25: code lines count in the session too


MAIN_HOOKS = ("recall", "offload")  # injected into the main conversation; the others go into subagent contexts


def stats(days=7, state_dir=None):
    """Injected tokens per session (approx chars/4) and the most recalled notes over the last `days`."""
    per, top = {}, {}
    today = time.strftime("%Y-%m-%d")
    today_tokens = 0
    for r in injections(days, state_dir):
        s = per.setdefault(r.get("session") or "(none)", {"session": r.get("session") or "(none)", "main": 0, "sub": 0,
                                                          "blocks": 0, "last": ""})
        s["main" if r.get("hook") in MAIN_HOOKS else "sub"] += r.get("approx_tokens", 0)
        s["blocks"] += 1; s["last"] = max(s["last"], r.get("ts", ""))
        if r.get("ts", "").startswith(today):
            today_tokens += r.get("approx_tokens", 0)
        if r.get("hook") not in ("subagent-start", "tools", "offload"):  # offload keys are not notes
            for n in r.get("notes", []):
                if n.get("held"):  # B18: only named (pointer line), not recalled
                    continue
                top[n.get("path")] = top.get(n.get("path"), 0) + 1
    return {"sessions": sorted(per.values(), key=lambda s: s["last"], reverse=True),
            "top": sorted(top.items(), key=lambda x: -x[1])[:10], "today": today_tokens}


# ------------------------------------------------------------------ 3. pause

def parse_duration(text):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhdw]?)\s*", str(text or ""))
    if not m:
        raise ValueError(f"bad duration '{text}' (use e.g. 30m, 2h, 1d)")
    return int(float(m.group(1)) * {"": 60, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)])


PAUSE_SCOPES = ("all", "project", "session")
PAUSE_UNREADABLE = "pause.json unreadable: memory hooks treated as paused everywhere until `mind resume`"


def _pauses(state_dir=None, log=True):
    """Active pauses. A pause file that exists but cannot be read fails CLOSED: everything counts as paused (and an
    error is logged unless log=False, the read-only MCP server's mode) until `mind resume` rewrites it, because a
    broken pause must never switch memory back on."""
    f = root(state_dir) / "pause.json"
    if not f.exists():
        return []
    try:
        items = json.loads(read_text(f, encoding="utf-8"))
    except (OSError, ValueError):
        items = None
    if not (isinstance(items, list) and all(isinstance(p, dict) and p.get("scope") in PAUSE_SCOPES
                                            and (p["scope"] == "all" or p.get("value")) for p in items)):
        if log:
            log_event("error", PAUSE_UNREADABLE, state_dir)
        return [{"scope": "all", "value": None, "capture_only": False, "until": None, "since": 0, "corrupt": True}]
    now = time.time()
    return [p for p in items if isinstance(p, dict) and (p.get("until") is None or p["until"] > now)]


def pause(scope="all", value=None, seconds=None, capture_only=False, state_dir=None):
    """scope: all | project | session. capture_only stops capture but keeps recall. seconds=None: until resumed."""
    if scope not in ("all", "project", "session") or (scope != "all" and not value):
        raise ValueError("pause needs --all, --project NAME or --session ID")
    entry = {"scope": scope, "value": value if scope != "all" else None, "capture_only": bool(capture_only),
             "until": time.time() + seconds if seconds is not None else None, "since": time.time()}
    with _locked(state_dir):
        keep = [p for p in _pauses(state_dir) if (p["scope"], p.get("value"), p.get("capture_only")) !=
                (entry["scope"], entry["value"], entry["capture_only"])]
        _write_json(root(state_dir) / "pause.json", keep + [entry])
    return entry


def resume(scope=None, value=None, capture_only=None, state_dir=None):
    """Remove matching pauses (no arguments: all of them, which also resets an unreadable pause file).
    Returns how many were removed."""
    def hit(p):
        return ((scope is None or p["scope"] == scope) and (value is None or _same(p.get("value"), value))
                and (capture_only is None or p.get("capture_only") == capture_only))
    with _locked(state_dir):
        items = _pauses(state_dir)
        keep = [p for p in items if not hit(p)]
        _write_json(root(state_dir) / "pause.json", keep)
    return len(items) - len(keep)


def active_pauses(state_dir=None):
    return _pauses(state_dir)


def paused(kind, project=None, session=None, state_dir=None, log=True):
    """kind: 'recall' (any injection: recall, rules, agent prompt, session card) or 'capture'. log=False never writes
    (an unreadable pause file still counts as paused)."""
    for p in _pauses(state_dir, log):
        if p.get("capture_only") and kind != "capture":
            continue
        if p["scope"] == "all" or (p["scope"] == "project" and project and _same(p["value"], project)) \
                or (p["scope"] == "session" and session and p["value"] == str(session)):
            return True
    return False


def describe_pause(p):
    if p.get("corrupt"):
        return "memory hooks paused everywhere: pause.json is unreadable (`mind resume` resets it)"
    what = "capture" if p.get("capture_only") else "memory hooks"
    who = "everywhere" if p["scope"] == "all" else f"{p['scope']} {p['value']}"
    until = "until `mind resume`" if p.get("until") is None else "until " + time.strftime("%Y-%m-%d %H:%M", time.localtime(p["until"]))
    return f"{what} paused {who} {until}"
