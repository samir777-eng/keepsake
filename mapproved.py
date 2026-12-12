"""mapproved: the approval ledger for memory notes (B6c, B26). Stdlib only.

Claude Code's auto-memory (and Claude following its memory instructions) writes notes straight into the folders keepsake
reads. keepsake records every version the owner approved (or the policy accepted) in `<state dir>/approved.json`
`{"schema_version": 2, "baseline": DATE, "notes": {<resolved path>: <sha256 of the file bytes>}, "types": {path: type},
"policy": {"wait_for": [...], "set": DATE, "by": ...}, "changes": [...], "ask": [paths]}` (paths, hashes and types only,
never note text), and the exact bytes of each recorded version in `<state dir>/copies/<sha256>` (sha-verified on every
read). A note whose bytes do not hash to its ledger entry (a new file, or one edited outside keepsake) is *waiting*
unless the policy lets it go live (B26, `wait_reason`): rules (`feedback`, `user`) and any doubt wait; a `project` or
`reference` note that passes every check goes live at once, `record_policy` records it as a change, and the owner can
undo it (mcapture.undo_changes). A waiting note stays indexed and readable on the CLI (labelled), but the recall hook,
the subagent rules, the MCP server and `mind export agents-md` leave it out while the setting `hold_unapproved` is on
(the default).

- The baseline (every current note counts as approved, once) is taken by `mind migrate` when there is no ledger yet
  (SessionStart, `mind index` and `mind init` run it). Readers never write: with no ledger every note counts as
  approved in memory, which is what the baseline would record. `record_policy` is the one recording step outside a
  keepsake write (SessionStart, `mind index`, `mind changes`, the review page's list).
- A keepsake write CARRIES approval: the note's new hash replaces the old one only when the old one was approved, so
  a keepsake write (Save on a target, `mind verify`, sync's quoting/aliases, an edit, an undo) never approves an outside
  write. A new note saved by Save is approved; a note forgotten while approved comes back approved on restore only
  to the same path with the same bytes. Every recorded version keeps its type and a copy.
- Approving a waiting note, undoing a change and loosening the policy are the owner's decisions (mcapture.approve,
  undo_changes, set_approval: behind the Mac dialog; the policy lives here, never in config.json).
- A ledger that is not readable JSON or is newer than this code is never rewritten or re-baselined: holding is off
  (nothing is held, nothing is silenced) until it is fixed; doctor reports it as an error. A schema-1 ledger (not
  migrated yet) makes every type wait, as B6c did.
"""
import hashlib, json, os, re, stat, tempfile, time
from contextlib import contextmanager
from pathlib import Path

import mstate  # B19: its FIFO-safe readers

CURRENT = 2  # B26: types, policy, changes, ask (v1: B6c)
FILE = "approved.json"
LABEL = "waiting for your approval"  # CLI label (the owner reads it)
TAG = "written outside keepsake, not approved by the user yet"  # label inside injected text (hold_unapproved off)
AUTO_TAG = "changed by Claude, not checked by the user"  # B26 (owner Q2 A): a fact/link note live by the policy
AUTO_DAYS = 7  # ... for this many days after its change, then the tag goes by itself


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


TYPES = ("user", "feedback", "project", "reference")
RULE_TYPES = ("feedback", "user")  # standing rules: they always wait for the owner (B26)
ORDER = ("feedback", "user", "project", "reference")  # how a policy lists its types
_TYPE_LINE = re.compile(r"""^\s*['"]?type['"]?\s*:""")
_FM_END = re.compile(r"^---[ \t]*$", re.M)
_FLOW_TYPE = re.compile(r"""[{,]\s*['"]?type['"]?\s*:""")


def policy_type(data):
    """B26: the note's type as every approval decision reads it, from its bytes; None ("unknown", which always waits)
    unless all of these hold: strict UTF-8; frontmatter opened by `---\\n` and closed by a `---` line, with no `\\r`
    in it; exactly ONE frontmatter line that declares a type (top level, nested, quoted key: all counted); that line is
    a top-level `type:` or a direct child of a top-level `metadata:` block; its value (spaces trimmed, one pair of
    quotes stripped) is exactly one of TYPES; and mind.note_type reads the same type (quotes stripped), so the policy
    can never disagree with rule_notes, mexport.rules, the index or MCP. The path and file name never pick the type."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, (bytes, bytearray)):
        return None
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text.startswith("---\n"):
        return None
    m = _FM_END.search(text, 4)
    if not m:
        return None
    head = text[4:m.start()]
    if "\r" in head:
        return None
    lines = head.split("\n")
    hits = [i for i, line in enumerate(lines) if _TYPE_LINE.match(line)]
    if len(hits) != 1 or any(_FLOW_TYPE.search(line) for line in lines):  # a flow map `{type: x}` declares one too
        return None
    i = hits[0]
    top = re.fullmatch(r"type:(.*)", lines[i])
    if top:
        raw = top.group(1)
    else:
        sub = re.fullmatch(r"( +)type:(.*)", lines[i])
        if not sub:
            return None
        j = i - 1
        while j >= 0 and (not lines[j].strip() or lines[j][:1] in " \t"):
            j -= 1
        if j < 0 or not re.fullmatch(r"metadata:[ \t]*", lines[j]):
            return None
        first = next(x for x in lines[j + 1:i + 1] if x.strip())
        lead = first[:len(first) - len(first.lstrip(" \t"))]
        if "\t" in lead or lead != sub.group(1):
            return None
        raw = sub.group(2)
    v = raw.strip(" ")
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    if v not in TYPES:
        return None
    import mind
    if mind.note_type(mind.frontmatter_all(text)).strip().strip("'\"") != v:
        return None
    return v


def hold_on():
    """The setting `hold_unapproved` (config.json, default true). False: waiting notes are injected with a label."""
    import mconfig
    v = mconfig.read_clean().get("hold_unapproved", True)
    return v is not False


_HEX64 = re.compile(r"[0-9a-f]{64}")
_CHANGE_ID = re.compile(r"c-[0-9a-f]{8}")
DEFAULT_WAIT = ["feedback", "user"]


def default_policy():
    return {"wait_for": list(DEFAULT_WAIT), "set": None, "by": "default"}


class Ledger:
    """status: missing | ok | corrupt | newer | lost | fallback. B26 (schema_version 2): `types` {key: type of the
    recorded version}, `policy` {wait_for, set, by}, `changes` [notes accepted by the policy, newest last], `ask` [keys
    whose outside changes always wait: the owner undid one]."""
    def __init__(self, status, notes=None, baseline=None, error=None, version=None, forgotten=None, types=None,
                 policy=None, changes=None, ask=None):
        self.status, self.notes, self.baseline, self.error, self.version = status, notes or {}, baseline, error, version
        self.forgotten = forgotten or {}  # trash id -> [resolved path, sha256] of an approved note forgotten (I3, M2)
        self.types = types or {}
        self.policy = policy or default_policy()
        self.changes = changes or []
        self.ask = ask or []

    def wait_for(self):
        """The types that wait for the owner. Rules (feedback, user) always do, whatever the stored policy says; a
        ledger older than schema 2 (not migrated yet) is B6c exactly: every type waits."""
        if self.version != CURRENT:
            return set(TYPES)
        return set(self.policy.get("wait_for") or []) | set(RULE_TYPES)


def _bad_policy(p):
    if not isinstance(p, dict):
        return True
    w = p.get("wait_for")
    return (not isinstance(w, list) or not all(isinstance(t, str) and t in TYPES for t in w) or len(set(w)) != len(w)
            or not isinstance(p.get("by"), str) or not (p.get("set") is None or isinstance(p.get("set"), str)))


def _bad_change(c):
    if not isinstance(c, dict):
        return True
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    return not (isinstance(c.get("id"), str) and _CHANGE_ID.fullmatch(c["id"]) and isinstance(c.get("path"), str)
                and c.get("kind") in ("new", "changed") and isinstance(c.get("sha"), str) and _HEX64.fullmatch(c["sha"])
                and (c.get("prev") is None or (isinstance(c["prev"], str) and _HEX64.fullmatch(c["prev"])))
                and c.get("type") in TYPES and (c.get("prev_type") is None or c["prev_type"] in TYPES)
                and num(c.get("ts")) and (c.get("undone") is None or num(c["undone"]))
                and (c.get("first") is None or num(c["first"])))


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
    types = data.get("types") or {}
    if not isinstance(types, dict) or not all(isinstance(k, str) and x in TYPES for k, x in types.items()):
        return Ledger("corrupt", version=v, error="`types` is not a map of path -> note type")
    policy = data.get("policy")
    if policy is not None and _bad_policy(policy):
        return Ledger("corrupt", version=v, error="`policy` is not {wait_for: [types], set, by}")
    changes = data.get("changes") or []
    if not isinstance(changes, list) or any(_bad_change(c) for c in changes):
        return Ledger("corrupt", version=v, error="`changes` is not a list of recorded changes")
    ask = data.get("ask") or []
    if not isinstance(ask, list) or not all(isinstance(k, str) for k in ask):
        return Ledger("corrupt", version=v, error="`ask` is not a list of paths")
    return Ledger("ok", notes, data.get("baseline"), version=v, forgotten=forgotten, types=types, policy=policy,
                  changes=changes, ask=ask)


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
            return Ledger("fallback", bak.notes, bak.baseline, error=led.error, version=bak.version, forgotten=bak.forgotten,
                          types=bak.types, policy=bak.policy, changes=bak.changes, ask=bak.ask)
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


AUTO_MAX = 64 * 1024  # bytes: a longer note waits for the owner's eyes
_RULE_STEM = re.compile(r"(?i)(?:feedback|user)[_.-]")
WHY = {"rule": "a rule: how Claude should behave, or about you",
       "policy": "your setting makes notes of this type wait (`mind approval`)",
       "update": "keepsake has not finished its update yet (`mind migrate`)",
       "unknown_type": "its type is missing or unclear",
       "asked": "you undid a change to it before, so its changes wait for you",
       "link": "it is a link, not a plain file",
       "too_large": "it is very long",
       "stem": "its file name says rule but its type says fact",
       "injection": "it has a phrase that reads like an instruction to an AI",
       "secret": "it has a line that looks like a password or key",
       "hidden": "it has hidden characters",
       "no_type": "the type of the version you approved is not known",
       "type_change": "it was a rule before and now says it is a fact",
       "no_copy": "keepsake has no copy of the version you approved, so the change could not be undone",
       "copies_full": "keepsake's copy store is full",
       "too_many": "too many notes changed by themselves this month, so new ones wait for you"}


def _hidden(text):
    import unicodedata
    return any((unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\t") or c in "\u2028\u2029" for c in text)


def wait_reason(led, p, data, state_dir=None, full=None):
    """B26: why a memory note whose bytes are not the ledger's waits for the owner, or None when the policy lets it
    go live by itself. Every check must pass; any doubt waits (fail closed)."""
    import mind
    k = key(p)
    if led.version != CURRENT:
        return "update"
    t = policy_type(data)
    if t is None:
        return "unknown_type"
    if t in RULE_TYPES:
        return "rule"
    wait = led.wait_for()
    if t in wait:
        return "policy"
    if k in set(led.ask):
        return "asked"
    try:
        st = os.lstat(p)
    except OSError:
        return "link"
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return "link"
    if len(data) > AUTO_MAX:
        return "too_large"
    if _RULE_STEM.match(Path(p).stem):
        return "stem"
    text = bytes(data).decode("utf-8")  # policy_type read it as strict UTF-8
    if mind.INJECTION.search(text):
        return "injection"
    if any(mind.secret_kind(line) for line in text.split("\n")):
        return "secret"
    if _hidden(text):
        return "hidden"
    if k in led.notes:
        before = led.types.get(k)
        if before is None:
            return "no_type"
        if before in wait:
            return "type_change"
        if get_copy(led.notes[k], state_dir) is None:
            return "no_copy"
    if copies_full(state_dir) if full is None else full:
        return "copies_full"
    if len(led.changes) >= CHANGE_MAX and not any(c["path"] == k and c.get("undone") is None for c in led.changes):
        return "too_many"  # review R1 I1: the list is never cut by count; a note with an open change merges into it
    return None


class View:
    """One read of the ledger for a call (a hook, a tool, a page request). waiting(p): a memory note whose bytes are not
    the recorded ones and that the policy does not let go live by itself (B26: wait_reason); False when there is no
    ledger, or a broken one. held(p): waiting and holding is on. auto(p): live by the policy, not recorded yet."""

    def __init__(self, cfg, state_dir=None, hold=None, ledger=None):
        import mind
        self.cfg = cfg
        self.state_dir = state_dir
        self.ledger = ledger or load(state_dir)
        self.hold = hold_on() if hold is None else bool(hold)
        self.usable = self.ledger.status in ("ok", "fallback")
        self.holding = self.hold and self.usable
        self._dirs = set()
        for d in mind.memory_dirs(cfg):
            self._dirs.add(key(d))
        self._cache = {}
        self._full = None
        self._recent = None

    def _note(self, p):
        p = Path(p)
        return p.suffix == ".md" and p.name != "MEMORY.md" and key(p.parent) in self._dirs

    def _state(self, p):
        """(differs from the ledger, why it waits or None), once per note per view."""
        k = key(p)
        if k not in self._cache:
            data = _read(p)
            h = None if data is None else digest(data)
            if data is None or self.ledger.notes.get(k) == h:
                self._cache[k] = (False, None, h)
            else:
                if self._full is None:
                    self._full = copies_full(self.state_dir)
                self._cache[k] = (True, wait_reason(self.ledger, p, data, self.state_dir, self._full), h)
        return self._cache[k]

    def waiting(self, p):
        if not self.usable or not self._note(p):
            return False
        new, why, _ = self._state(p)
        return new and why is not None

    def why(self, p):
        """The reason a waiting note waits (a WHY key), else None."""
        return self._state(p)[1] if self.waiting(p) else None

    def auto(self, p):
        """Live by the policy but not recorded yet (record_policy records it)."""
        if not self.usable or not self._note(p):
            return False
        new, why, _ = self._state(p)
        return new and why is None

    def recent(self, p):
        """B26: a fact/link note the policy let go live in the last AUTO_DAYS days, as it is now: live and not recorded
        yet, or its bytes are those of a change not undone in that window (an owner's later edit or approval ends it)."""
        if not self.usable or not self._note(p):
            return False
        if self.auto(p):
            return True
        if self._recent is None:
            cut = time.time() - AUTO_DAYS * 86400
            self._recent = {}
            for c in self.ledger.changes:
                if c["ts"] >= cut and c.get("undone") is None:
                    self._recent.setdefault(c["path"], set()).add(c["sha"])
        shas = self._recent.get(key(p))
        return bool(shas) and self._state(p)[2] in shas

    def held(self, p):
        return self.holding and self.waiting(p)

    def tag(self, p):
        """The label for an injected line: a waiting note that is not held (hold_unapproved off), or ANY memory note
        while the ledger is broken with no usable copy (fail-open, but visible: review B6c-1 M5): TAG; a fact/link note
        live by the policy for AUTO_DAYS days (B26, `recent`): AUTO_TAG; else ""."""
        if self.ledger.status in BROKEN:
            return TAG if self._note(p) else ""
        if not self.holding and self.waiting(p):
            return TAG
        return AUTO_TAG if self.recent(p) else ""

    def skip(self, other=None):
        """skip(path) for mind.search / brief and the MCP server: held notes, plus `other` (e.g. the muted check)."""
        return lambda p: self.held(p) or bool(other and other(p))


def waiting_list(cfg, state_dir=None, view=None):
    """Waiting notes, oldest write first, numbered from 1 (the N of `memory approve N`):
    [{n, path, kind: new|changed, mtime, why}] (why: a WHY key, B26)."""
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
        out.append({"path": str(f), "kind": "changed" if key(f) in v.ledger.notes else "new", "mtime": mt,
                    "why": v.why(f)})
    out.sort(key=lambda x: (x["mtime"], x["path"]))
    for n, x in enumerate(out, 1):
        x["n"] = n
    return out


# ------------------------------------------------------------------ the copy store (B26)

COPIES = "copies"
SHOWN = "changes-shown.json"  # review R1 M5: the last `mind changes` list (N -> change id, sha); guarded
SHOWN_MAX_AGE = 3600  # seconds a list's numbers stay usable for `mind changes undo N`
NEWS = "approval-policy-news"  # written by the v1 -> v2 upgrade; the next session start says it once, then removes it
COPY_CAP = 50 * 1024 * 1024  # bytes; over it, notes stop going live by themselves (fail closed); nothing is deleted
CHANGE_DAYS = 30  # `changes` entries older than this are trimmed on write
CHANGE_MAX = 500  # changes kept; at the cap a NEW fact change waits (wait_reason "too_many"), nothing is pushed out


def copies_dir(state_dir=None):
    return path(state_dir).with_name(COPIES)


def put_copy(data, state_dir=None):
    """Keep the exact bytes of a recorded version: `state/copies/<sha256>` (folder 0700, file 0600, atomic). Returns
    the sha256. A copy that is already there and verifies is left alone."""
    h = digest(data)
    d = copies_dir(state_dir)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    if get_copy(h, state_dir) is not None:
        return h
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, d / h)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return h


def get_copy(h, state_dir=None):
    """The bytes kept for sha256 `h`, verified on every read (a planted or edited copy is ignored): a regular file,
    not a link, that hashes to its own name. None otherwise."""
    if not isinstance(h, str) or not _HEX64.fullmatch(h):
        return None
    f = copies_dir(state_dir) / h
    try:
        st = os.lstat(f)
        if not stat.S_ISREG(st.st_mode) or st.st_size > COPY_CAP:
            return None
        data = mstate.read_bytes(f)
    except OSError:
        return None
    return data if digest(data) == h else None


def copies_size(state_dir=None):
    total = 0
    try:
        for f in copies_dir(state_dir).iterdir():
            try:
                st = os.lstat(f)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    except OSError:
        return 0
    return total


def copies_full(state_dir=None):
    return copies_size(state_dir) > COPY_CAP


def _prune_copies(led, state_dir=None):
    """Drop the copies no ledger entry or recent change needs (every hash in `notes`, every sha/prev in `changes`,
    every forgotten hash). Only names that are sha256 hex are ours; stray temp files older than an hour go too."""
    keep = set(led.notes.values()) | {c["sha"] for c in led.changes} | {c["prev"] for c in led.changes if c.get("prev")}
    keep |= {h for _, h in led.forgotten.values()}
    try:
        items = list(copies_dir(state_dir).iterdir())
    except OSError:
        return
    for f in items:
        try:
            if _HEX64.fullmatch(f.name) and f.name not in keep:
                f.unlink()
            elif f.name.startswith(".tmp-") and time.time() - os.lstat(f).st_mtime > 3600:
                f.unlink()
        except OSError:
            pass


def _keep(led, k, data, state_dir=None):
    """Record version `data` of note key k: a copy of its bytes and its type (unknown: no type, so a later change
    waits). The caller sets notes[k]. A failed copy is logged: the note then waits on its next change (fail closed)."""
    try:
        put_copy(data, state_dir)
    except OSError as err:
        mstate.log_error("approval copy", err, state_dir)
    t = policy_type(data)
    if t:
        led.types[k] = t
    else:
        led.types.pop(k, None)


# ------------------------------------------------------------------ writes (all under one lock, atomic)

@contextmanager
def _locked(state_dir=None, timeout=None):
    """The ledger lock. Yields True when held; False only when `timeout` seconds passed with another holder."""
    import mplatform
    p = path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with mplatform.lock(p.with_name(".approved.lock"), timeout=timeout) as held:
        yield held


def _write(led, state_dir=None):
    p = path(state_dir)
    notes = {k: v for k, v in led.notes.items() if os.path.exists(k) or not os.path.isdir(os.path.dirname(k))}
    trash = p.parent / "trash"
    forgotten = {t: h for t, h in led.forgotten.items() if (trash / f"{t}.md").exists()}  # purged entries go
    types = {k: t for k, t in led.types.items() if k in notes}
    cutoff = time.time() - CHANGE_DAYS * 86400
    changes = [c for c in led.changes if c["ts"] >= cutoff]  # by age only, never by count (review R1 I1)
    led.changes = changes
    version = CURRENT if led.version is None else min(int(led.version), CURRENT)  # an older one is upgraded, never stamped here
    data = json.dumps({"schema_version": version, "baseline": led.baseline, "notes": dict(sorted(notes.items())),
                       **({"forgotten": dict(sorted(forgotten.items()))} if forgotten else {}),
                       "types": dict(sorted(types.items())), "policy": led.policy, "changes": changes,
                       "ask": sorted(set(led.ask))},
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
    "newer", number of notes recorded). B26: a copy and the type of each, and the default policy."""
    import mind, mstate
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "missing":
            return led.status, len(led.notes)
        day = time.strftime("%Y-%m-%d")
        new = Ledger("ok", {}, day, version=CURRENT)
        new.policy["set"] = day
        for f in mind.memory_files(cfg):
            data = None if f.is_symlink() else _read(f)
            if data is not None:
                k = key(f)
                new.notes[k] = digest(data)
                _keep(new, k, data, state_dir)
        _write(new, state_dir)
        _set_marker(day, state_dir)
    mstate.log_event("info", f"approval ledger baseline: {len(new.notes)} notes count as approved", state_dir)
    return "created", len(new.notes)


def _update(fn, state_dir=None):
    """Apply fn(ledger) to an ok ledger. A missing ledger stays missing (every note counts as approved until the
    baseline records the files as they are then); a corrupt or newer one is never rewritten."""
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "ok":
            return False
        if fn(led) is False:
            return False
        _write(led, state_dir)
        return True


def rebaseline(digests, state_dir=None, baseline=None, forgotten=None, policy=None, ask=None):
    """The owner's `mind rebaseline` (mcapture.rebaseline shows the dialog): a new ledger of exactly these
    {path: sha256 or (sha256, bytes)} in place of a lost or corrupt one (its file is kept in backups/ first). Never over
    a good ledger (approve notes one by one) nor a newer one (upgrade keepsake). B26: types and copies from the bytes
    given; the policy and the `ask` list carried over from the copy when there is one."""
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
        new = Ledger("ok", {}, day, forgotten=forgotten, version=CURRENT, policy=policy, ask=list(ask or []))
        for k, v in digests.items():
            k = key(k)
            if isinstance(v, (tuple, list)):
                h, data = v
                if digest(data) != h:
                    raise ValueError("a note's bytes do not match its sha256; nothing rebaselined")
                new.notes[k] = h
                _keep(new, k, data, state_dir)
            else:
                new.notes[k] = v
        _write(new, state_dir)
        _set_marker(day, state_dir)


def carry(p, old, new, state_dir=None):
    """A keepsake write replaced `old` bytes with `new` ones: approved stays approved, waiting stays waiting."""
    if old is None or new is None or old == new:
        return False
    k, before, after = key(p), digest(old), digest(new)

    def fn(led):
        if led.notes.get(k) != before:
            return False
        led.notes[k] = after
        _keep(led, k, new, state_dir)
    return _update(fn, state_dir)


def approve_bytes(p, data, state_dir=None):
    """Record these bytes of note p as approved (a note created by Save, the owner's Approve, a restore of an approved
    note). Callers make sure the owner decided."""
    k, h = key(p), digest(data)

    def fn(led):
        led.notes[k] = h
        _keep(led, k, data, state_dir)
    return _update(fn, state_dir)


def approve_many(entries, state_dir=None):
    """B24, the owner's Approve: record every {ledger key: (sha256, bytes)} as approved in ONE ledger write (one lock,
    one atomic replace), so a group is either all approved or not at all. The keys, hashes and bytes are the ones taken
    before the dialog (review round 1: never re-resolved from a path afterwards). B26: the bytes give the copy and the
    type; a bare sha256 (older callers) records no type, so a later change of that note waits. False when the ledger
    is not ok (nothing written). Callers make sure the owner decided."""
    entries = {str(k): v for k, v in entries.items()}
    for v in entries.values():
        if isinstance(v, (tuple, list)) and digest(v[1]) != v[0]:
            raise ValueError("a note's bytes do not match the sha256 shown; nothing approved")

    def fn(led):
        for k, v in entries.items():
            if isinstance(v, (tuple, list)):
                led.notes[k] = str(v[0])
                _keep(led, k, v[1], state_dir)
            else:
                led.notes[k] = str(v)
                led.types.pop(k, None)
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
        led.types.pop(k, None)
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
            _keep(led, key(p), data, state_dir)
            _write(led, state_dir)
            return True
        if want is not None:
            _write(led, state_dir)
        return False


def set_policy(wait_for, by="owner", state_dir=None):
    """B26: which types wait for the owner (`mind approval`, after its checks and dialog). Rules always wait: a list
    without feedback and user is refused. False when the ledger is not ok (nothing written)."""
    want = set(wait_for)
    if not want <= set(TYPES):
        raise ValueError("note types are " + ", ".join(TYPES))
    if not set(RULE_TYPES) <= want:
        raise ValueError("rules (feedback, user) always wait for the owner")
    order = [t for t in ORDER if t in want]

    def fn(led):
        led.policy = {"wait_for": order, "set": time.strftime("%Y-%m-%d"), "by": by}
    return _update(fn, state_dir)


def record_policy(cfg, state_dir=None, lock_timeout=None):
    """B26: record every note that is live by the policy but not recorded yet, in ONE ledger write under the lock:
    a copy of its new bytes, a `changes` entry (prev: the ledger's sha, None for a new note), then notes[k] and
    types[k]. A note that already has an open (not undone) change is merged into it (review R1 I1/I2): its kind, prev
    and prev_type stay those of the version before the run, so the list shows, and Undo restores, the whole run; a run
    that comes back to that version drops the entry. Each note is re-hashed and re-checked under the lock. Prunes the
    copy store. Returns the new and merged entries.
    Runs at SessionStart, `mind index`, `mind changes`, the review page's list and the app's `mind app counts` /
    `changed` reads (B27); nothing else writes for it. `lock_timeout` (the app's polled reads): when another holder
    keeps the ledger lock that long, nothing is recorded now ([]); the next call records it. None waits as long as it
    takes (every other caller)."""
    import mind
    new, dirty = [], False
    with _locked(state_dir, lock_timeout) as held:
        if not held:
            return []
        led = _load(state_dir)
        if led.status != "ok" or led.version != CURRENT:
            return []
        full = copies_full(state_dir)
        for f in mind.memory_files(cfg):
            if f.is_symlink():
                continue
            data = _read(f)
            if data is None:
                continue
            k, h = key(f), digest(data)
            if led.notes.get(k) == h or wait_reason(led, f, data, state_dir, full) is not None:
                continue
            try:
                put_copy(data, state_dir)
            except OSError as err:
                mstate.log_error("approval copy", err, state_dir)
                continue  # not recorded; still live (its earlier copy is kept), retried next time
            t = policy_type(data)
            now = time.time()
            open_ = next((c for c in reversed(led.changes) if c["path"] == k and c.get("undone") is None), None)
            dirty = True
            if open_ is not None:  # review R1 I1/I2: one open change per note, from the version before the run
                led.notes[k], led.types[k] = h, t
                open_.setdefault("first", open_["ts"])
                if h == open_.get("prev"):  # back to the version before the run: nothing left to review
                    led.changes.remove(open_)
                else:
                    open_.update(sha=h, type=t, ts=now)
                    new.append(open_)
                continue
            entry = {"id": "c-" + os.urandom(4).hex(), "path": k, "kind": "changed" if k in led.notes else "new",
                     "sha": h, "prev": led.notes.get(k), "type": t,
                     "prev_type": led.types.get(k) if k in led.notes else None, "ts": now}
            led.notes[k], led.types[k] = h, t
            new.append(entry)
            led.changes.append(entry)
        if dirty:
            _write(led, state_dir)
        _prune_copies(led, state_dir)
    return new


def undo_record(items, state_dir=None, before=None, after=None):
    """B26 undo, the ledger part, under the lock: for every (change id, path) re-check that the change is the note's
    latest one not undone, that the ledger still records its sha and that the file still has those bytes; then
    `before()` (the trash copies of the current text), ONE ledger write (changed: notes/types back to prev; new:
    entry dropped; `undone` stamped; the path added to `ask`, so later outside changes wait), then `after()` (the files
    go back), still under the lock. ValueError, with nothing done, when any check fails. Callers show the dialog."""
    with _locked(state_dir):
        led = load(state_dir)
        if led.status != "ok" or led.version != CURRENT:
            raise ValueError(f"the approval ledger is {led.error or led.status}; nothing undone (`mind doctor`)")
        found = []
        for cid, p in items:
            c = next((x for x in led.changes if x["id"] == cid), None)
            name = mstate.held_name(p)
            if c is None or c.get("undone") is not None:
                raise ValueError(f"{name}: that change is not in the list any more; reload")
            latest = [x for x in led.changes if x["path"] == c["path"] and x.get("undone") is None][-1]
            if latest["id"] != cid:
                raise ValueError(f"{name}: undo the newer change first")
            data = None if Path(p).is_symlink() or key(p) != c["path"] else _read(p)
            if led.notes.get(c["path"]) != c["sha"] or data is None or digest(data) != c["sha"]:
                raise ValueError(f"{name} changed again since; reload and look again (nothing undone)")
            found.append(c)
        cleanup = before() if before else None
        try:
            now = time.time()
            for c in found:
                k = c["path"]
                if c["kind"] == "changed":
                    led.notes[k] = c["prev"]
                    if c.get("prev_type"):
                        led.types[k] = c["prev_type"]
                    else:
                        led.types.pop(k, None)
                else:
                    led.notes.pop(k, None)
                    led.types.pop(k, None)
                c["undone"] = now
                if k not in led.ask:
                    led.ask.append(k)
            _write(led, state_dir)
        except BaseException:
            if cleanup:
                cleanup()
            raise
        if after:
            after()
        return found


def changes_rows(cfg, days=7, state_dir=None, ledger=None):
    """`mind changes` and the review page: one row per note with a change accepted by the policy in the last `days`
    days, oldest first, numbered from 1 (the N of `mind changes undo N`): the note's open change (record_policy merges a
    run into one, so its prev is the version before the run and its kind that of the run's first step).
    A note whose changes are all undone is listed after them, without a number. [{n, id, path, kind, ts, type, sha,
    prev, undone}]."""
    led = ledger or load(state_dir)
    if led.status not in ("ok", "fallback"):
        return []
    cut = time.time() - days * 86400
    per = {}
    for c in led.changes:
        if c["ts"] >= cut:
            per.setdefault(c["path"], []).append(c)
    live, gone = [], []
    for k, cs in per.items():
        cur = [c for c in cs if c.get("undone") is None]
        (live if cur else gone).append(dict(cur[-1] if cur else cs[-1]))
    live.sort(key=lambda c: (c.get("first", c["ts"]), c["path"]))  # by the run's start: a merge never renumbers
    gone.sort(key=lambda c: (c["ts"], c["path"]))
    for n, c in enumerate(live, 1):
        c["n"] = n
    for c in gone:
        c["n"] = None
    return live + gone


def changed_count(cfg=None, days=7, state_dir=None, ledger=None):
    """Notes with a change accepted by the policy and not undone in the last `days` days."""
    return sum(1 for c in changes_rows(cfg, days, state_dir, ledger) if c["n"])


def policy_name(wait_for):
    w = set(wait_for)
    if w >= set(TYPES):
        return "Everything waits"
    if w == set(RULE_TYPES):
        return "Only rules wait (feedback, user)"
    return "These wait: " + ", ".join(t for t in ORDER if t in w)


def upgrade(cfg, state_dir=None):
    """mversion's approved v1 -> v2 step (after its backup): the type and a copy of every recorded version, from the
    file when its bytes still match, else from the private backup git (sha-verified); neither: no type, so that note
    waits. The default policy, by "default". Returns the ledger's note count."""
    import mind
    with _locked(state_dir):
        led = _load(state_dir)
        if led.status != "ok":
            raise ValueError(f"approval ledger is {led.error or led.status}; not upgraded")
        if led.version is not None and led.version >= CURRENT:
            return len(led.notes)
        led.types = {}
        for f in mind.memory_files(cfg):
            k = key(f)
            h = led.notes.get(k)
            if h is None or f.is_symlink():
                continue
            data = _read(f)
            if data is None or digest(data) != h:
                data = previous_bytes(cfg, f, h)
            if data is not None and digest(data) == h:
                _keep(led, k, data, state_dir)
        led.policy = default_policy()
        led.policy["set"] = time.strftime("%Y-%m-%d")
        led.version = CURRENT
        _write(led, state_dir)
        try:  # owner Q5 A: the next session start says once what changed (a new install has nothing to compare)
            path(state_dir).with_name(NEWS).write_bytes(time.strftime("%Y-%m-%d").encode())
        except OSError:
            pass
        return len(led.notes)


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
    line += f"; approval: {policy_name(led.wait_for())} (`mind approval`)"
    c = changed_count(ledger=led)
    if c:
        line += f"; {c} fact note(s) changed without asking this week (`mind changes`)"
    if copies_full(state_dir):
        line += "; the copy store is full, so fact notes wait for you too (`mind doctor`)"
    return line


def previous_bytes(cfg, p, want, limit=40):
    """The last approved copy of note p (bytes hashing to `want`) from the private backup git (mind.commit_backup);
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
                return s.stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def previous_text(cfg, p, want, limit=40, state_dir=None):
    """The last approved copy of note p as text: B26's copy store first (sha-verified), else the private backup git.
    None when neither has bytes hashing to `want`. Read-only."""
    data = get_copy(want, state_dir) if want else None
    if data is None:
        data = previous_bytes(cfg, p, want, limit)
    return None if data is None else data.decode("utf-8", "replace")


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
    out = []
    if copies_full(state_dir):
        out.append(("warn", f"the copy store {copies_dir(state_dir)} is over {COPY_CAP // (1024 * 1024)} MB: fact and "
                            "link notes wait for your approval until it is smaller (nothing was deleted)"))
    c = changed_count(ledger=led)
    if c:
        out.append(("info", f"approval: {policy_name(led.wait_for())}; {c} fact note(s) changed without asking this "
                            "week: `mind changes` (undo there or on the review page)"))
    w = waiting_list(cfg, view=v)
    if not w:
        return out
    if cleaned is None:
        import mind
        cleaned = mind._in_claude_code()
    shown = mstate.held_name if cleaned else (lambda p: Path(p).stem)
    names = ", ".join(shown(x["path"]) for x in w[:5]) + (f" +{len(w) - 5} more" if len(w) > 5 else "")
    return out + [("info", f"{len(w)} note(s) wait for your approval (written outside keepsake): {names}; "
                           "approve on the review page (`mind serve`) or type `memory approve N`")]
