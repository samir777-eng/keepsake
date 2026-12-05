"""mapproved: the approval ledger for memory notes (B6c). Stdlib only.

Claude Code's auto-memory (and Claude following its memory instructions) writes notes straight into the folders keepsake
reads. keepsake injects only notes the owner approved: `<state dir>/approved.json`
`{"schema_version": 1, "baseline": DATE, "notes": {<resolved path>: <sha256 of the file bytes>}}` (paths and hashes
only, never note text). A note whose bytes do not hash to its ledger entry (a new file, or one edited outside
keepsake) is *waiting*: it stays indexed and readable on the CLI (labelled), but the recall hook, the subagent rules,
the MCP server and `mind export agents-md` leave it out while the setting `hold_unapproved` is on (the default).

- The baseline (every current note counts as approved, once) is taken by `mind migrate` when there is no ledger yet
  (SessionStart, `mind index` and `mind init` run it). Readers never write: with no ledger every note counts as
  approved in memory, which is what the baseline would record.
- A keepsake write CARRIES approval: the note's new hash replaces the old one only when the old one was approved, so
  a keepsake write (Save on a target, `mind verify`, sync's quoting/aliases, an edit, an undo) never approves an outside
  write. A new note saved by Save is approved; a note forgotten while approved comes back approved on restore only
  to the same path with the same bytes.
- Approving a waiting note is the owner's decision (mcapture.approve: review page or typed `memory approve N`, behind
  the Mac dialog).
- A ledger that is not readable JSON or is newer than this code is never rewritten or re-baselined: holding is off
  (nothing is held, nothing is silenced) until it is fixed; doctor reports it as an error.
"""
import hashlib, json, os, tempfile, time
from contextlib import contextmanager
from pathlib import Path

import mstate  # B19: its FIFO-safe readers

CURRENT = 1
FILE = "approved.json"
LABEL = "waiting for your approval"  # CLI label (the owner reads it)
TAG = "written outside keepsake, not approved by the user yet"  # label inside injected text (hold_unapproved off)


def path(state_dir=None):
    import mstate
    return mstate.root(state_dir) / FILE


MARKER_KEY = "approved_baseline"  # in state/schema.json: a baseline was taken (review B6c-1 I1)


def baseline_marker(state_dir=None):
    """Evidence that a baseline was taken, kept OUTSIDE the ledger: its date in state/schema.json, else an existing
    approved.json.bak (review B6c-2 I1-bis: deleting the ledger and schema.json together is not a fresh install). None
    only for a state folder that never had a ledger. A ledger missing while this is set was deleted: it is never
    re-created by a new baseline, which would approve every note written since."""
    day = _schema_marker(state_dir)
    if day:
        return day
    bak = path(state_dir).with_name(FILE + ".bak")
    if bak.exists():
        try:
            return _parse(mstate.read_text(bak, encoding="utf-8")).baseline or "an earlier day (approved.json.bak exists)"
        except (OSError, UnicodeDecodeError):
            return "an earlier day (approved.json.bak exists)"
    return None


def heal_marker(state_dir=None):
    """`mind migrate`: a good ledger whose date is missing from state/schema.json (deleted, or rewritten without it)
    gets it back, so deleting the ledger later is still recognised."""
    with _locked(state_dir):
        led = _load(state_dir)
        if led.status == "ok" and not _schema_marker(state_dir):
            _set_marker(led.baseline or time.strftime("%Y-%m-%d"), state_dir)
            return True
    return False


def _schema_marker(state_dir=None):
    try:
        data = json.loads(mstate.read_text(path(state_dir).with_name("schema.json"), encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    v = data.get(MARKER_KEY) if isinstance(data, dict) else None
    return v if isinstance(v, str) and v else None


def _set_marker(day, state_dir=None):
    import mstate
    m = path(state_dir).with_name("schema.json")
    try:
        data = json.loads(mstate.read_text(m, encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[MARKER_KEY] = day
    mstate._write_json(m, data)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def key(p):
    try:
        return str(Path(p).resolve())
    except (OSError, RuntimeError, ValueError):  # ValueError: a NUL in the path (B18 R3)
        return str(p)


def hold_on():
    """The setting `hold_unapproved` (config.json, default true). False: waiting notes are injected with a label."""
    import mconfig
    v = mconfig.read_clean().get("hold_unapproved", True)
    return v is not False


class Ledger:
    """status: missing | ok | corrupt | newer."""
    def __init__(self, status, notes=None, baseline=None, error=None, version=None, forgotten=None):
        self.status, self.notes, self.baseline, self.error, self.version = status, notes or {}, baseline, error, version
        self.forgotten = forgotten or {}  # trash id -> [resolved path, sha256] of an approved note forgotten (I3, M2)


def _parse(raw):
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as err:
        return Ledger("corrupt", error=f"not valid JSON ({type(err).__name__})")
    if not isinstance(data, dict):
        return Ledger("corrupt", error="not a JSON object")
    v = data.get("schema_version")
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return Ledger("corrupt", error=f"schema_version {v!r} is not a number")
    if v > CURRENT:
        return Ledger("newer", version=v, error=f"data version {v}, newer than this keepsake (v{CURRENT})")
    notes = data.get("notes")
    if not isinstance(notes, dict) or not all(isinstance(k, str) and isinstance(x, str) for k, x in notes.items()):
        return Ledger("corrupt", version=v, error="`notes` is not a map of path -> sha256")
    forgotten = data.get("forgotten") or {}
    if not isinstance(forgotten, dict) or not all(
            isinstance(k, str) and isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x)
            for k, x in forgotten.items()):
        return Ledger("corrupt", version=v, error="`forgotten` is not a map of trash id -> [path, sha256]")
    return Ledger("ok", notes, data.get("baseline"), version=v, forgotten=forgotten)


BROKEN = ("lost", "corrupt", "newer")


def load(state_dir=None):
    """Read the ledger; never writes. A broken one (lost, corrupt, newer) falls back to the last good copy
    approved.json.bak (review B6c-1 M5): status "fallback", which holds as before but is never written."""
    led = _load(state_dir)
    if led.status in BROKEN:
        try:
            bak = _parse(mstate.read_text(path(state_dir).with_name(FILE + ".bak"), encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            bak = None
        if bak is not None and bak.status == "ok":
            return Ledger("fallback", bak.notes, bak.baseline, error=led.error, version=bak.version)
    return led


def _load(state_dir=None):
    p = path(state_dir)
    try:
        raw = mstate.read_text(p, encoding="utf-8")
    except FileNotFoundError:
        day = baseline_marker(state_dir)
        if day:
            return Ledger("lost", error=f"missing, though a baseline was taken on {day} (deleted?)")
        return Ledger("missing")
    except (OSError, UnicodeDecodeError) as err:
        return Ledger("corrupt", error=f"unreadable ({type(err).__name__})")
    return _parse(raw)


def _read(p):
    try:
        return mstate.read_bytes(p)
    except OSError:
        return None


class View:
    """One read of the ledger for a call (a hook, a tool, a page request). waiting(p): a memory note whose bytes are not
    the approved ones (False when there is no ledger, or a broken one). held(p): waiting and holding is on."""

    def __init__(self, cfg, state_dir=None, hold=None, ledger=None):
        import mind
        self.cfg = cfg
        self.ledger = ledger or load(state_dir)
        self.hold = hold_on() if hold is None else bool(hold)
        self.usable = self.ledger.status in ("ok", "fallback")
        self.holding = self.hold and self.usable
        self._dirs = set()
        for d in mind.memory_dirs(cfg):
            self._dirs.add(key(d))
        self._cache = {}

    def _note(self, p):
        p = Path(p)
        return p.suffix == ".md" and p.name != "MEMORY.md" and key(p.parent) in self._dirs

    def waiting(self, p):
        if not self.usable or not self._note(p):
            return False
        k = key(p)
        if k not in self._cache:
            data = _read(p)
            self._cache[k] = data is not None and self.ledger.notes.get(k) != digest(data)
        return self._cache[k]

    def held(self, p):
        return self.holding and self.waiting(p)

    def tag(self, p):
        """The label for an injected line: a waiting note that is not held (hold_unapproved off), or ANY memory note
        while the ledger is broken with no usable copy (fail-open, but visible: review B6c-1 M5); else ""."""
        if self.ledger.status in BROKEN:
            return TAG if self._note(p) else ""
        return TAG if not self.holding and self.waiting(p) else ""

    def skip(self, other=None):
        """skip(path) for mind.search / brief and the MCP server: held notes, plus `other` (e.g. the muted check)."""
        return lambda p: self.held(p) or bool(other and other(p))


def waiting_list(cfg, state_dir=None, view=None):
    """Waiting notes, oldest write first, numbered from 1 (the N of `memory approve N`):
    [{n, path, kind: new|changed, mtime}]."""
    import mind
    v = view or View(cfg, state_dir)
    out = []
    for f in mind.memory_files(cfg):
        if f.is_symlink() or not v.waiting(f):
            continue
        try:
            mt = f.stat().st_mtime
        except OSError:
            continue
        out.append({"path": str(f), "kind": "changed" if key(f) in v.ledger.notes else "new", "mtime": mt})
    out.sort(key=lambda x: (x["mtime"], x["path"]))
    for n, x in enumerate(out, 1):
        x["n"] = n
    return out


# ------------------------------------------------------------------ writes (all under one lock, atomic)

@contextmanager
def _locked(state_dir=None):
    import mplatform
    p = path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with mplatform.lock(p.with_name(".approved.lock")):
        yield


def _write(led, state_dir=None):
    p = path(state_dir)
    notes = {k: v for k, v in led.notes.items() if os.path.exists(k) or not os.path.isdir(os.path.dirname(k))}
    trash = p.parent / "trash"
    forgotten = {t: h for t, h in led.forgotten.items() if (trash / f"{t}.md").exists()}  # purged entries go
    data = json.dumps({"schema_version": CURRENT, "baseline": led.baseline, "notes": dict(sorted(notes.items())),
                       **({"forgotten": dict(sorted(forgotten.items()))} if forgotten else {})},
                      ensure_ascii=False, indent=0)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(data + "\n"); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _copy(p, data)


def _copy(p, data):
    """approved.json.bak: the last good ledger, the fallback when approved.json is deleted or damaged (M5)."""
    b = p.with_name(FILE + ".bak")
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{b.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(data + "\n"); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, b)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def baseline(cfg, state_dir=None):
    """Create the ledger with every current note approved, only when there is none. ("created" | "ok" | "corrupt" |
    "newer", number of notes recorded)."""
    import mind, mstate
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "missing":
            return led.status, len(led.notes)
        notes = {}
        for f in mind.memory_files(cfg):
            data = None if f.is_symlink() else _read(f)
            if data is not None:
                notes[key(f)] = digest(data)
        day = time.strftime("%Y-%m-%d")
        _write(Ledger("ok", notes, day), state_dir)
        _set_marker(day, state_dir)
    mstate.log_event("info", f"approval ledger baseline: {len(notes)} notes count as approved", state_dir)
    return "created", len(notes)


def _update(fn, state_dir=None):
    """Apply fn(notes) to an ok ledger. A missing ledger stays missing (every note counts as approved until the baseline
    records the files as they are then); a corrupt or newer one is never rewritten."""
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "ok":
            return False
        if fn(led.notes) is False:
            return False
        _write(led, state_dir)
        return True


def rebaseline(digests, state_dir=None, baseline=None, forgotten=None):
    """The owner's `mind rebaseline` (mcapture.rebaseline shows the dialog): a new ledger of exactly these
    {path: sha256} in place of a lost or corrupt one (its file is kept in backups/ first). Never over a good ledger (approve
    notes one by one) nor a newer one (upgrade keepsake)."""
    import mversion
    with _locked(state_dir):
        led = _load(state_dir)
        if led.status not in ("lost", "corrupt"):
            raise ValueError({"ok": "the approval ledger is fine: approve waiting notes one by one (`mind waiting`)",
                              "missing": "there is no baseline yet: `mind migrate` takes it",
                              "newer": "the approval ledger is from a newer keepsake: upgrade keepsake"}.get(
                                  led.status, f"the approval ledger is {led.status}"))
        p = path(state_dir)
        if p.exists():
            mversion.backup_file("approved", p, "x", state_dir)
        day = baseline or time.strftime("%Y-%m-%d")
        _write(Ledger("ok", {key(k): v for k, v in digests.items()}, day, forgotten=forgotten), state_dir)
        _set_marker(day, state_dir)


def stamp(state_dir=None):
    """Rewrite an older (readable) ledger at the current schema_version (mversion's migration step)."""
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "ok":
            raise ValueError(f"approval ledger is {led.error or led.status}; not stamped")
        _write(led, state_dir)


def carry(p, old, new, state_dir=None):
    """A keepsake write replaced `old` bytes with `new` ones: approved stays approved, waiting stays waiting."""
    if old is None or new is None or old == new:
        return False
    k, before, after = key(p), digest(old), digest(new)

    def fn(notes):
        if notes.get(k) != before:
            return False
        notes[k] = after
    return _update(fn, state_dir)


def approve_bytes(p, data, state_dir=None):
    """Record these bytes of note p as approved (a note created by Save, the owner's Approve, a restore of an approved
    note). Callers make sure the owner decided."""
    k, h = key(p), digest(data)

    def fn(notes):
        notes[k] = h
    return _update(fn, state_dir)


def approve_many(entries, state_dir=None):
    """B24, the owner's Approve: record every {ledger key: sha256} as approved in ONE ledger write (one lock, one
    atomic replace), so a group is either all approved or not at all. The keys and hashes are the ones taken before
    the dialog (review round 1: never re-resolved from a path afterwards). False when the ledger is not ok (nothing
    written). Callers make sure the owner decided."""
    entries = {str(k): str(h) for k, h in entries.items()}

    def fn(notes):
        notes.update(entries)
    return _update(fn, state_dir)


def drop(p, state_dir=None, trash_id=None, data=None):
    """A note was deleted: its entry goes. With trash_id and the deleted bytes, an approved note's hash is kept under
    "forgotten" so a restore of exactly those bytes is approved again (review B6c-1 I3: the trash folder and its
    sidecars are agent-writable, so they are never trusted)."""
    k = key(p)
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "ok" or k not in led.notes:
            return False
        if trash_id and data is not None and led.notes[k] == digest(data):
            led.forgotten[trash_id] = [k, led.notes[k]]  # where it was, and what it was (review B6c-2 M2)
        del led.notes[k]
        _write(led, state_dir)
        return True


def restored(p, trash_id, data, state_dir=None):
    """A note came back from the trash: approved again only when it is back at the path it was forgotten from and its
    bytes are exactly the approved ones (the trash sidecar names the path and is agent-writable). True when approved."""
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "ok":
            return False
        want = led.forgotten.pop(str(trash_id), None)
        if want is not None and want == [key(p), digest(data)]:
            led.notes[key(p)] = want[1]
            _write(led, state_dir)
            return True
        if want is not None:
            _write(led, state_dir)
        return False


# ------------------------------------------------------------------ status

def describe(cfg, state_dir=None, view=None):
    """One line for `mind status`."""
    v = view or View(cfg, state_dir)
    led = v.ledger
    if led.status == "missing":
        return "approval ledger: not created yet (the next session start or `mind migrate` takes the baseline)"
    if led.status in BROKEN:
        return (f"approval ledger {path(state_dir)} is {led.error} and approved.json.bak is not usable: notes written "
                "outside keepsake are not held until it is fixed, and every injected note is labelled (`mind doctor`; "
                "`mind rebaseline` in your own terminal)")
    if led.status == "fallback":
        return (f"approval ledger {path(state_dir)} is {led.error}: holding goes on from the last good copy "
                "approved.json.bak, and nothing can be approved until it is fixed (`mind doctor`; `mind rebaseline` in "
                "your own terminal)")
    n = len(waiting_list(cfg, view=v))
    line = f"approval ledger: baseline {led.baseline} ({len(led.notes)} approved notes); "
    line += (f"{n} note(s) wait for your approval (written outside keepsake): `mind waiting`" if n else
             "no note waits for your approval")
    if n and not v.hold:
        line += "; hold_unapproved is off, so they are injected with a label"
    return line


def previous_text(cfg, p, want, limit=40):
    """The last approved copy of note p (bytes hashing to `want`) from the private backup git (mind.commit_backup), as text;
    None when the backup module is off, git is missing, or no copy in the last `limit` commits matches. Read-only."""
    import subprocess, mind
    b = getattr(cfg, "backup", None)
    if not want or not b or not mind.GIT or not (Path(b) / ".git").is_dir():
        return None
    d = Path(p).parent
    folder = d.parent.name if d.parent.parent == cfg.projects else "autoMemoryDirectory"
    rel = f"memory/{folder}/{Path(p).name}"
    g = [mind.GIT, "-C", str(b), "-c", "core.fsmonitor=false"]
    env = {**mind.GIT_ENV, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        r = subprocess.run(g + ["log", f"-{int(limit)}", "--format=%H", "--", rel], capture_output=True, env=env, timeout=3)
        for h in r.stdout.decode("ascii", "replace").split():
            s = subprocess.run(g + ["show", f"{h}:{rel}"], capture_output=True, env=env, timeout=3)
            if s.returncode == 0 and digest(s.stdout) == want:
                return s.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def doctor_issues(cfg, state_dir=None, cleaned=None):
    """`cleaned` (None: inside Claude Code, mind._in_claude_code): waiting notes named by held_name's rule; else by
    their raw file stems, as before (the owner's own terminal)."""
    v = View(cfg, state_dir)
    led = v.ledger
    if led.status == "fallback":
        k = len(waiting_list(cfg, view=v))
        return [("error", f"approval ledger {path(state_dir)} is {led.error}: notes written outside keepsake are held "
                          f"from the last good copy {path(state_dir).with_name(FILE + '.bak')} and nothing can be approved; "
                          f"`mind rebaseline` (your own terminal, after a dialog) rebuilds it from that copy and keeps the {k} waiting "
                          "note(s) waiting; approve those one by one")]
    if led.status in BROKEN:
        return [("error", f"approval ledger {path(state_dir)} is {led.error}: notes written outside keepsake are not "
                          "held and every injected note is labelled until it is fixed; review the notes (`mind waiting`, the review page `mind serve`), then run `mind rebaseline` in your own terminal: after a dialog it approves every current note")]
    if led.status != "ok":
        return []
    w = waiting_list(cfg, view=v)
    if not w:
        return []
    if cleaned is None:
        import mind
        cleaned = mind._in_claude_code()
    shown = mstate.held_name if cleaned else (lambda p: Path(p).stem)
    names = ", ".join(shown(x["path"]) for x in w[:5]) + (f" +{len(w) - 5} more" if len(w) > 5 else "")
    return [("info", f"{len(w)} note(s) wait for your approval (written outside keepsake): {names}; "
                     "approve on the review page (`mind serve`) or type `memory approve N`")]
