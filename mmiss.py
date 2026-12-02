"""mmiss: keepsake's miss log (B18). Stdlib only.

A miss is a memory note the session needed that keepsake's recall did not show:
- "held": the recall hook named a held note (B6c, waiting for the owner's approval) in a pointer line instead of
  injecting it (mindex.recall_hook logs it);
- "opened": Claude opened a memory note by hand (a Read, or a Bash command that only reads) that this session's recall
  had not shown. The PostToolUse hook (`python3 -I mmiss.py`, matcher Read|Bash) logs it.

One JSON line per miss in <state dir>/misses.jsonl (rotates like injections.jsonl):
`{ts, session, path, kind, held, muted, cwd_project}`. Never prompt or command text. Each (session, note) once.

The hook must cost nothing on the tool calls it does not care about: it reads its input as a string and, unless the
string contains ".md", leaves before importing anything of keepsake's (no index, no config). It never blocks or fails
the tool: no output, exit code 0, errors go to mind.log by type and line only. It is matched to Read and Bash only, so a
note read through PowerShell (or any other tool) is never logged as "opened".
"""
import json, os, re, shlex, sys, time
from pathlib import Path

FILE = "misses.jsonl"
KINDS = ("held", "opened")
CMD_MAX = 4096  # review B18 R1 I3: a longer command (or path) is skipped before any parsing, so the hook stays cheap
# a Bash command that might write is never a read: redirection, tee, in-place edits, moves, copies, deletes, editors,
# git commands that change files, and keepsake's own mute/unmute (each word only in command position)
_CMD = r"(?:^|[|;&(`\n]|\$\()[ \t]*(?:sudo[ \t]+|command[ \t]+|xargs[ \t]+(?:-\S+[ \t]+)*)?"
_WRITES = re.compile(r">|\s-delete\b|\s-exec\b|--in-place\b|\s-i[ \t]+inplace\b|" + _CMD +
                     r"(?:(?:sed|perl)\b[^|;&\n]*\s-[A-Za-z]*i|"
                     r"git(?:[ \t]+-\S+(?:[ \t]+[^-\s]\S*)?)*[ \t]+(?:mv|rm|checkout|restore)\b|mind[ \t]+(?:mute|unmute)\b|"
                     r"(?:tee|mv|rm|cp|touch|ln|chmod|truncate|dd|install|rsync|vi|vim|nvim|nano|emacs|ed|code|subl|"
                     r"open)\b)")
_DEVNULL = re.compile(r"\d?>>?[ \t]*/dev/null|\d?>&\d")  # discarding output writes no note
_SPLIT = re.compile(r"[\s|;&<>()`'\"]+")  # the fallback word split when a command does not parse (unbalanced quotes)


def _words(cmd, windows=None):
    """The command's words, shell-quoting removed (linear in the command's length). On Windows a backslash is a path
    separator, never an escape (C:\\m\\a.md stays whole)."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        if (os.name == "nt") if windows is None else windows:
            lex.escape = ""
        return list(lex)
    except ValueError:
        return _SPLIT.split(cmd)


def _cands(payload):
    """The .md files a Read or a read-only Bash command names (absolute; ~ and $HOME expanded; relative to cwd)."""
    tool, inp = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(inp, dict):
        return []
    if tool == "Read":
        raw = [inp.get("file_path")] if isinstance(inp.get("file_path"), str) else []
    elif tool == "Bash":
        cmd = inp.get("command")
        if not isinstance(cmd, str) or len(cmd) > CMD_MAX or _WRITES.search(_DEVNULL.sub(" ", cmd)):
            return []
        raw = [w for w in _words(cmd) if w.endswith(".md")]
    else:
        return []
    cwd, out = payload.get("cwd"), []
    for r in raw:
        if len(r) > CMD_MAX:
            continue
        if r.startswith("$HOME/") or r.startswith("${HOME}/"):
            r = "~/" + r.split("/", 1)[1]
        p = Path(os.path.expanduser(r))
        if not p.is_absolute():
            if not isinstance(cwd, str) or not cwd:
                continue
            p = Path(cwd) / p
        if p.suffix == ".md" and p.name != "MEMORY.md" and p not in out:
            out.append(p)
    return out


def _maintenance(cfg, cwd):
    """A session working on keepsake itself (its code folder, a checkout of it, or its data dir): every note read
    there is maintenance, not a miss."""
    import mconfig
    try:
        here = Path(cwd).resolve()
    except (OSError, TypeError, ValueError):
        return False
    roots = [Path(__file__).resolve().parent, mconfig.data_dir()]
    for r in roots:
        try:
            if here == r.resolve() or here.is_relative_to(r.resolve()):
                return True
        except (OSError, ValueError):
            pass
    for d in [here, *here.parents]:  # a keepsake checkout (the dev repo, a worktree of it)
        if (d / "mindex.py").is_file() and (d / "mapproved.py").is_file():
            return True
    return False


def _seen(state_dir, session):
    """Paths this session's recall showed (approved lines) or named (pointer lines), as ledger keys."""
    import mapproved, mstate
    sid = re.sub(r"[^A-Za-z0-9_-]", "", str(session or ""))[:80]
    try:
        st = json.loads(mstate.read_text(mstate.root(state_dir) / f"{sid}.json", encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    st = {"shown": st} if isinstance(st, list) else st
    shown = st.get("shown", []) if isinstance(st, dict) else []
    return {mapproved.key(x[len("held:"):] if x.startswith("held:") else x) for x in shown if isinstance(x, str)}


def misses(days=None, state_dir=None):
    """Logged misses, oldest first (the last `days` only, when given)."""
    import mstate
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400)) if days else ""
    out = []
    for name in (FILE + ".1", FILE):
        try:
            lines = mstate.read_text(mstate.root(state_dir) / name, encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if _valid(r) and r["ts"] >= cutoff:
                out.append(r)
    return out


_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
_SID = re.compile(r"[A-Za-z0-9_-]{1,80}")  # mstate's session-id rule


def _path_ok(p):
    """review B18 R3 I-R3-1: a path as record() writes it: absolute, ending ".md", at most CMD_MAX characters, no NUL,
    valid UTF-8 (no lone surrogate), every segment at most 255 bytes (longer ones make the file system raise)."""
    if not isinstance(p, str) or not p or len(p) > CMD_MAX or "\x00" in p or not p.endswith(".md"):
        return False
    if not (p.startswith("/") or os.path.isabs(p)):
        return False
    try:
        return all(len(seg.encode("utf-8")) <= 255 for seg in re.split(r"[\\/]", p))
    except UnicodeEncodeError:
        return False


def _valid(r):
    """review B18 R1 I2 / R2 I-R2-1: the log is a plain file anything can append to; a row read back must have exactly
    the shape record() writes (a timestamp, a session id, a known kind, strings and booleans), else it is ignored."""
    return (isinstance(r, dict) and isinstance(r.get("ts"), str) and bool(_TS.fullmatch(r["ts"]))
            and isinstance(r.get("session"), str) and bool(_SID.fullmatch(r["session"]))
            and _path_ok(r.get("path")) and isinstance(r.get("kind"), str) and r["kind"] in KINDS and isinstance(r.get("held"), bool) and isinstance(r.get("muted"), bool)
            and (r.get("cwd_project") is None or isinstance(r.get("cwd_project"), str)))


def record(session, path, kind, held=False, muted=False, cwd_project=None, state_dir=None):
    """Append one miss unless this (session, note) is already logged. Returns True when written. (Two hooks running
    at the same moment for the same note can both write it: a rare duplicate line, accepted; review B18 R1 M8.)"""
    import mapproved, mstate
    session, k = re.sub(r"[^A-Za-z0-9_-]", "", str(session or ""))[:80], mapproved.key(path)
    if not session or kind not in KINDS:
        return False
    if any(r.get("session") == session and mapproved.key(r.get("path", "")) == k for r in misses(state_dir=state_dir)):
        return False
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": session, "path": str(path), "kind": kind,
           "held": bool(held), "muted": bool(muted), "cwd_project": cwd_project}
    mstate._append(mstate.root(state_dir) / FILE, json.dumps(rec, ensure_ascii=False))
    return True


def handle(payload, cfg=None, state_dir=None):
    """The PostToolUse hook's work, after the fast path. Returns the paths logged."""
    sid = payload.get("session_id")
    if not isinstance(sid, str) or not sid:
        return []
    cands = _cands(payload)
    if not cands:
        return []
    import mapproved, mind, mstate
    cfg = cfg or mind.default_config()
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else ""
    at = mind.repo_at(cfg, cwd) if cwd else None
    proj = at[1] if at else None
    if (cwd and _maintenance(cfg, cwd)) or mstate.paused("recall", proj, sid, state_dir):
        return []
    import mindex
    if mindex.auto_memory_off(cwd):
        return []  # B21: Claude Code's auto memory is off here and keepsake follows it
    dirs = {mapproved.key(d) for d in mind.memory_dirs(cfg)}
    notes = [p for p in cands if mapproved.key(p.parent) in dirs and p.is_file()]
    if not notes:
        return []
    seen, view, mute = _seen(state_dir, sid), mapproved.View(cfg, state_dir), mstate.muted(state_dir)
    logged = []
    for p in notes:
        if mapproved.key(p) in seen:
            continue
        if record(sid, p, "opened", held=view.held(p), muted=str(p) in mute or mapproved.key(p) in
                  {mapproved.key(m) for m in mute}, cwd_project=proj, state_dir=state_dir):
            logged.append(str(p))
    return logged


# ------------------------------------------------------------------ reading the log (`mind misses`, status, session start)

def summary(cfg, days=30, state_dir=None):
    """Per note, newest first: {path, count, kinds: {kind: n}, last, now: held|muted|ok|gone}."""
    import mapproved, mstate
    view, mute = mapproved.View(cfg, state_dir), {mapproved.key(m) for m in mstate.muted(state_dir)}
    per = {}
    for r in misses(days, state_dir):
        p = str(r.get("path", ""))
        s = per.setdefault(mapproved.key(p), {"path": p, "count": 0, "kinds": {}, "last": ""})
        s["count"] += 1
        s["kinds"][r.get("kind", "?")] = s["kinds"].get(r.get("kind", "?"), 0) + 1
        s["last"] = max(s["last"], r.get("ts", ""))
    for k, s in per.items():
        try:
            s["now"] = ("gone" if not Path(s["path"]).exists() else "held" if view.held(s["path"]) else
                        "muted" if k in mute else "ok")
        except (OSError, ValueError):  # a path the file system refuses (review B18 R3)
            s["now"] = "gone"
    return sorted(per.values(), key=lambda s: s["last"], reverse=True)


def text(cfg, days=30, state_dir=None):
    """`mind misses [--days N]`. Each note is named as a pointer names it (mstate.held_name): its stem when that is a
    plain name, else "a note" (review B18 R1 I2: Claude runs this command; a file name must not speak to it)."""
    import mstate
    rows = summary(cfg, days, state_dir)
    if not rows:
        return f"no missed notes in the last {days} days"
    out = [f"Missed notes, last {days} days (held: named by a pointer while waiting for approval; opened: read by hand "
           "after recall did not show it):", "", "count  kinds                last seen         now    note"]
    for s in rows:
        kinds = ", ".join(f"{k} {n}" for k, n in sorted(s["kinds"].items()))
        out.append(f"{s['count']:5}  {kinds:20} {s['last'][:16].replace('T', ' '):17} {s['now']:6} {mstate.held_name(s['path'])} #{note_id(s['path'])}")
    n = sum(s["count"] for s in rows)
    out += ["", f"{n} miss(es) on {len(rows)} note(s). A held note comes back once approved (`mind waiting`); a muted "
            "one with `mind unmute`."]
    return "\n".join(out)


def note_id(path):
    """A short stable id for a logged note (review B18 R2 m3): a note shown as "a note" can still be told apart and
    matched by its owner; the first 8 hex digits of the sha1 of its path."""
    import hashlib
    return hashlib.sha1(str(path).encode("utf-8", "replace")).hexdigest()[:8]


def week_count(state_dir=None):
    """Distinct notes missed in the last 7 days (the session-start line and `mind status`); None when the log cannot
    be read (shown as "unknown", never as 0)."""
    try:
        import mapproved
        return len({mapproved.key(r.get("path", "")) for r in misses(7, state_dir)})
    except Exception:
        return None


def main():
    """PostToolUse(Read|Bash). Fast path: no ".md" in the raw input, nothing imported, nothing done."""
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    except Exception:
        return
    if ".md" not in raw or os.environ.get("MIND_CAPTURE") == "1":
        return
    try:
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)  # -I drops the script dir; keepsake's modules live beside us
        payload = json.loads(raw)
        if isinstance(payload, dict):
            handle(payload)
    except Exception as err:
        try:
            import mstate
            mstate.log_error("miss hook", err)
        except Exception:
            pass


if __name__ == "__main__":
    try:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", newline="")  # never a word on stderr: a hook that talks is noise
        main()
    except BaseException:
        pass
    os._exit(0)
