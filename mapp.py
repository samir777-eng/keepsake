"""mapp: `mind app <command>`, the versioned JSON interface the keepsake desktop app calls (contract v1, B27). Stdlib only.

The app never re-implements keepsake's rules and never touches the ledger or note files itself: every read and every
change goes through one `mind app <command>` call. The request is one JSON object on stdin (at most 1 MiB):
`{"v": 1, "args": {...}, "confirmed": {"method": "..."}, "lang": "en"}`. The answer is exactly one JSON object on
stdout, always, also on error: `{"v": 1, "ok": true, "data": {...}}` or `{"v": 1, "ok": false, "error": {"code",
"message"}}`, `code` from the closed set ERRORS. Exit code 0 ok, 1 refused, 2 bad_request / unknown_command / contract.
Anything keepsake's code prints while a command runs goes to stderr. Read commands are READ, change commands CHANGE.

How the CLI knows "the app confirmed" (v1, no cryptographic proof):
1. The confirmation exists only inside the stdin request; no argv flag, env variable or config key skips a dialog.
2. Any change command is refused when CLAUDECODE is set, before the request is parsed (`inside_claude_code`). Read
   commands are refused there too, except `version` and `counts`, so a waiting note's text never reaches the model.
   Second layer (security reviews r2-r3): a change command is `refused` when a process above it is Claude Code
   (_under_claude_code), so clearing CLAUDECODE is not enough; a walk that fails refuses too (WalkerMissing aside).
3. guard.py denies every change command name after `mind app` in the forms it parses, and fails closed on a
   subcommand, command word or whole command built by a substitution it cannot read (security reviews r1-r2). A
   tripwire: a detached or run-later process with a form it does not read is the residual (THREAT-MODEL.md).
4. The gate table GATES: a `confirmed.method` outside the command's allowed set is `gate_required`. STRONG
   (Touch ID / Windows Hello, the OS password, keepsake's own dialog) for approving rules and inbox keep; ANY (STRONG
   or the app's own "Are you sure?") for the rest; edit and settings-set tighten to STRONG at run time.
5. `keepsake_dialog` passes confirm=None, so keepsake shows today's dialog itself (the Linux fallback).
6. Every decision record a `mind app` change writes carries "via": "<method>", so the decision log names the gate.

This is NOT a security boundary against code running as the user: anything that runs as you can call keepsake's
Python functions with a fake confirmation (THREAT-MODEL.md). It stops forged or injected input reaching the obvious
commands, the same level as keepsake's own dialog.
"""
import contextlib, difflib, hmac, json, os, re, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))  # -I drops the script dir; mind and mcapture live beside us

import mapproved, mcapture, mind, mserve, mstate  # noqa: E402

CONTRACT = 1
MAX_REQUEST = 1 << 20  # bytes of stdin; one more is bad_request
READ = ("version", "counts", "rules", "changed", "inbox", "notes", "search", "note", "preview", "settings", "health")
CHANGE = ("approve", "reject", "inbox-keep", "inbox-drop", "undo", "edit", "delete", "settings-set", "fix")
OUTSIDE_CLAUDE_CODE_TOO = ("version", "counts")  # the only commands answered inside Claude Code: no note text
STRONG = frozenset({"biometric", "password", "keepsake_dialog"})
ANY = STRONG | {"in_app"}
GATES = {"approve": STRONG, "inbox-keep": STRONG, "reject": ANY, "inbox-drop": ANY, "undo": ANY, "edit": ANY,
         "delete": ANY, "settings-set": ANY, "fix": ANY}  # edit / settings-set tighten to STRONG in their handler
ERRORS = frozenset({"bad_request", "unknown_command", "contract", "inside_claude_code", "gate_required", "not_found",
                    "not_waiting", "note_changed", "too_many", "duplicate", "alone", "too_long", "busy", "ledger",
                    "needs_user", "scope_unknown", "not_pending", "policy_changed", "refused"})
EXIT_2 = frozenset({"bad_request", "unknown_command", "contract"})
MESSAGE_MAX = 300


class AppError(Exception):
    """A refusal with a code from ERRORS; the message is plain words for the person."""
    def __init__(self, code, message):
        if code not in ERRORS:
            raise ValueError(f"not a contract error code: {code!r}")
        super().__init__(message)
        self.code, self.message = code, message


def display_lines(text):
    """B24 trusted view: a note-derived text as the lines the app may draw. Only \\n breaks a line (any other separator
    is drawn inside it); an empty line stays ""; every other line is mcapture._visible (nothing invisible) then
    mcapture._group_drawn (every character outside the group dialog's allow-list as its code point)."""
    return [mcapture._group_drawn(mcapture._visible(line)) if line else "" for line in str(text).split("\n")]


def display_one(text, n=120):
    """One drawn line: the text on one line (whitespace runs as one space), cut at n characters, then drawn."""
    return display_lines(mcapture._one_line(text, n))[0]


def diff_rows(old, new):
    """Every changed line of an edit as rows for the app: {"op": "@", "text": "line N"}, then "-" / "+" rows. Replaced
    lines go through mcapture._pair (a window around the change, look-alikes in the changed span as code points),
    added or removed lines through _visible; every row then through _group_drawn. mcapture.edit_diff's walk without
    its size limit: the app scrolls. Equal texts give []."""
    a, b = str(old).split("\n"), str(new).split("\n")
    rows, drawn = [], mcapture._group_drawn
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        rows.append({"op": "@", "text": f"line {i1 + 1}"})
        n = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        pairs = [mcapture._pair(a[i1 + k], b[j1 + k]) for k in range(n)]
        rows += [{"op": "-", "text": drawn(x)} for x, _ in pairs]
        rows += [{"op": "-", "text": drawn(mcapture._visible(l))} for l in a[i1 + n:i2]]
        rows += [{"op": "+", "text": drawn(y)} for _, y in pairs]
        rows += [{"op": "+", "text": drawn(mcapture._visible(l))} for l in b[j1 + n:j2]]
    return rows


def _gate(command, req, need, dialog):
    """The confirm callable a handler passes to keepsake for `command`: None for `keepsake_dialog` (keepsake shows its
    own dialog), the test stub `dialog` when given, else a yes (the app already asked). A method outside `need` is
    gate_required: handlers that tighten at run time (edit, settings-set) call this with STRONG."""
    conf = req.get("confirmed")
    method = conf.get("method") if isinstance(conf, dict) else None
    if not isinstance(method, str) or method not in need:
        raise AppError("gate_required", f"{command} needs one of: {', '.join(sorted(need))}")
    if dialog is not None:
        return dialog
    if method == "keepsake_dialog":
        return None
    return lambda *a, **k: True


def _version(cfg, args, req, state_dir, dialog):
    try:
        v = (HERE / "VERSION").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        v = "0"
    return {"contract": CONTRACT, "keepsake": v, "commands": list(READ + CHANGE), "b26": True}


def _line(text):
    """A note-derived one-line field the owner may approve (an inbox claim): drawn like display_lines, nothing
    collapsed or cut; a \n inside it is drawn as its code point, so it stays one Line."""
    return "<U+000A>".join(display_lines(text))


def _opt(x, n=40):
    """A short optional field (a note type, an inbox op): drawn on one line, None when missing or not text."""
    return display_one(x, n) or None if isinstance(x, str) else None


def _modified(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _why(view, p):
    """B26's reason a note waits (View.why: a mapproved.WHY key)."""
    return view.why(p)


def resolve(cfg, nid):
    """An app note id (mserve.note_id) -> the memory note it names, or mserve.NotFound. Only ids of
    mind.memory_files(cfg) resolve: a path, '..' or anything else never reaches the file system."""
    if not isinstance(nid, str) or not mserve.NOTE_ID.fullmatch(nid):
        raise mserve.NotFound("no such note")
    for f in mind.memory_files(cfg):
        if mserve.note_id(f) == nid and mcapture.is_memory_note(cfg, f):
            return f
    raise mserve.NotFound("no such note")


RECORD_LOCK_WAIT = 0.5  # seconds a polled read waits for the ledger lock before it answers without recording


def _record_policy(cfg, state_dir):
    """B26 record_policy first, as `mind changes` and the review page do, so a fact written a moment ago is counted and
    listed. A failure is logged, never an error: the ledger then simply has not recorded it yet. A ledger lock held
    past RECORD_LOCK_WAIT (Task 9 review) skips recording: `counts` is polled, it must never hang behind a stuck
    holder; the next call records it."""
    try:
        mapproved.record_policy(cfg, state_dir, lock_timeout=RECORD_LOCK_WAIT)
    except Exception as err:
        mstate.log_error("approval record", err, state_dir)


def policy_short(wait_for):
    """The approval policy's short name for the app: "rules" (only feedback and user wait, B26's default),
    "everything" (all four types wait) or "custom"."""
    w = set(wait_for)
    if w >= set(mapproved.TYPES):
        return "everything"
    return "rules" if w == set(mapproved.RULE_TYPES) else "custom"


def _counts(cfg, args, req, state_dir, dialog):
    """Polled by the app (and the menu-bar count): numbers only, no note text, so it also answers inside Claude Code.
    `changed`: the notes changed by the policy and not undone in the last 7 days (the `mind status` number);
    `policy`: the ledger's real policy (a broken or old ledger: everything waits)."""
    _record_policy(cfg, state_dir)
    v = mapproved.View(cfg, state_dir)
    return {"rules": len(mapproved.waiting_list(cfg, view=v)),
            "changed": mapproved.changed_count(cfg, state_dir=state_dir, ledger=v.ledger),
            "inbox": len(mcapture.inbox_for(cfg).pending()), "notes": len(list(mind.memory_files(cfg))),
            "ledger": v.ledger.status, "policy": policy_short(v.ledger.wait_for())}


def _rules(cfg, args, req, state_dir, dialog):
    """Waiting notes as mserve.api_waiting lists them (same order, numbers, SIZE_MAX sizing and `alone` reasons), but
    every note-derived string drawn: `lines` and `diff` (DiffRow) instead of raw text, and `sha` of the bytes read."""
    v = mapproved.View(cfg, state_dir)
    items, sized = [], 0
    for x in mapproved.waiting_list(cfg, view=v):
        f = Path(x["path"])
        try:
            data = mstate.read_bytes(f)  # never blocks on a FIFO
        except OSError:
            continue
        text = data.decode("utf-8", "replace")
        old = diff = None
        if x["kind"] == "changed":
            old = mapproved.previous_text(cfg, f, v.ledger.notes.get(mapproved.key(f)), state_dir=state_dir)
            if old is not None:
                diff = diff_rows(old, text)
        fm = mind.frontmatter_all(text)
        item = {"id": mserve.note_id(f), "n": x["n"], "title": display_one(mserve._unq(fm.get("name")) or f.stem),
                "project": display_one(mserve._project(cfg, f)), "type": _opt(mind.note_type(fm)),
                "kind": x["kind"], "modified": _modified(x["mtime"]), "sha": mapproved.digest(data),
                "lines": display_lines(text), "diff": diff, "alone": None, "why": _why(v, f)}
        if sized >= mserve.SIZE_MAX:
            item["alone"] = "too_many"
        else:
            sized += 1
            try:  # sized as the last of a full group (the longest boundary line), as the review page does
                mcapture.approve_row(cfg, f, data, x["kind"], x["n"], mcapture.BATCH_MAX, mcapture.BATCH_MAX, old)
            except mcapture.NotGroupable as err:
                item["alone"] = err.reason
        items.append(item)
    return {"items": items, "ledger": v.ledger.status, "max": mcapture.BATCH_MAX}


def _raw_claim(claim):
    """R11: the raw claim for the app's editor; None when it is not valid UTF-8 (a lone surrogate), like note.text, so
    the app never edits a "?"-replaced copy and saves it back altered."""
    if not isinstance(claim, str):
        return ""
    try:
        claim.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return claim


def _inbox(cfg, args, req, state_dir, dialog):
    items = []
    for i in mcapture.inbox_for(cfg).pending():
        ev = i.get("evidence") if isinstance(i.get("evidence"), dict) else {}
        para, problem = mcapture.evidence_view(i)  # the paragraph keepsake's Save dialog will show
        tgt = i.get("target")
        items.append({"id": str(i["id"]), "op": _opt(i.get("op")), "type": _opt(i.get("type")),
                      "scope": display_one(i.get("scope", "global")),
                      "claim": _line(i.get("claim", "")),  # R11: claim_text raw, for the app's editor only
                      "claim_text": _raw_claim(i.get("claim")),
                      "quote": display_lines(ev.get("quote", "")),
                      "paragraph": display_lines(para) if para is not None else [],
                      "problem": display_one(problem, 300) if problem else None,
                      "target": {"id": mserve._id_if_memory(cfg, tgt), "title": display_one(Path(str(tgt)).stem)}
                      if tgt else None,
                      "created": _opt(i.get("created")), "age_days": mserve._age_days(i.get("created"))})
    return {"items": items, "projects": [display_one(x) for x in ["global"] + mind.projects(cfg)],
            "max": mcapture.BATCH_MAX}


def _notes(cfg, args, req, state_dir, dialog):
    v, muted, items = mapproved.View(cfg, state_dir), mstate.muted(state_dir), []
    for f in mind.memory_files(cfg):
        try:
            text = mstate.read_bytes(f).decode("utf-8", "replace")
            mt = f.stat().st_mtime
        except OSError:
            continue
        fm = mind.frontmatter_all(text)
        items.append({"id": mserve.note_id(f), "title": display_one(mserve._unq(fm.get("name")) or f.stem),
                      "type": _opt(mind.note_type(fm)), "project": display_one(mserve._project(cfg, f)),
                      "description": display_one(mserve._unq(fm.get("description")), 300),
                      "waiting": v.waiting(f), "muted": str(f) in muted, "modified": _modified(mt)})
    return {"items": items}


def _search(cfg, args, req, state_dir, dialog):
    q = args.get("q", "")
    if not isinstance(q, str):
        raise AppError("bad_request", "q must be text")
    if not q.split():
        return {"mode": "text", "ids": []}
    import mindex
    mode, ids = mserve.search_ids(cfg, q, mindex.embedder_from_config())  # local Ollama only, or the text filter
    return {"mode": mode, "ids": ids}


HISTORY_MAX = 20


def _history(f, state_dir):
    """Decisions whose items name note f (resolved paths), newest first, at most HISTORY_MAX."""
    k, out = mapproved.key(f), []
    for d in mcapture.decisions(state_dir):
        items = d.get("items") if isinstance(d.get("items"), list) else []
        if any(isinstance(x, dict) and isinstance(x.get("path"), str) and mapproved.key(x["path"]) == k for x in items):
            via = d.get("via")
            out.append({"date": str(d.get("ts", ""))[:10], "what": display_one(d.get("what", ""), 40),
                        "via": via if isinstance(via, str) and via in ANY else None})
            if len(out) >= HISTORY_MAX:
                break
    return out


def _raw(data):
    """R11: a note's raw text for the app's editor (owner only: every read but version/counts is refused inside Claude
    Code), so a note drawn with <U+…> codes is edited as it is. None when the bytes are not UTF-8."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _note(cfg, args, req, state_dir, dialog):
    f = resolve(cfg, args.get("id"))
    data = mstate.read_bytes(f)
    text = data.decode("utf-8", "replace")
    fm = mind.frontmatter_all(text)
    v = mapproved.View(cfg, state_dir)
    waiting, diff = v.waiting(f), None
    k = mapproved.key(f)
    if waiting and k in v.ledger.notes:
        old = mapproved.previous_text(cfg, f, v.ledger.notes.get(k), state_dir=state_dir)
        if old is not None:
            diff = diff_rows(old, text)
    return {"id": mserve.note_id(f), "title": display_one(mserve._unq(fm.get("name")) or f.stem),
            "type": _opt(mind.note_type(fm)), "project": display_one(mserve._project(cfg, f)),
            "file": display_one(f.name), "sha": mapproved.digest(data), "lines": display_lines(text),
            "text": _raw(data), "waiting": waiting, "why": _why(v, f) if waiting else None, "diff": diff,
            "history": _history(f, state_dir)}


# ------------------------------------------------------------------ preview, approve, reject (Task 5)

REASON_MAX = 100  # characters of the Touch ID / Windows Hello reason before the closing "…"
REASON_EN = {"approve": ("Approve {n} rule: {items}", "Approve {n} rules: {items}"),
             "keep": ("Save {n} memory suggestion: {items}", "Save {n} memory suggestions: {items}"),
             "edit": ("Save {n} edit: {items}", "Save {n} edits: {items}")}
REASON_AR = {"approve": "\u0627\u0639\u062a\u0645\u0627\u062f \u0627\u0644\u0642\u0648\u0627\u0639\u062f ({n}): {items}",
             "keep": "\u062d\u0641\u0638 \u0627\u0642\u062a\u0631\u0627\u062d\u0627\u062a \u0627\u0644\u0630\u0627\u0643\u0631\u0629 ({n}): {items}",
             "edit": "\u062d\u0641\u0638 \u062a\u0639\u062f\u064a\u0644 \u0627\u0644\u0645\u0644\u0627\u062d\u0638\u0629 ({n}): {items}"}  # the owner checks the wording
_PART_MARK = re.compile(r"<(?:U(?:\+[0-9A-F]{0,6})?)?$")  # the start of a drawn <U+XXXX> the cut fell inside


def _reason(action, lang, texts):
    """The Touch ID / Windows Hello reason: count + drawn titles (or claims), whole string at most REASON_MAX
    characters then "…". A cut never leaves half of a drawn <U+XXXX> marker."""
    n = len(texts)
    tmpl = REASON_AR[action] if lang == "ar" else REASON_EN[action][n != 1]
    text = tmpl.format(n=n, items=", ".join(texts))
    if len(text) > REASON_MAX:
        text = _PART_MARK.sub("", text[:REASON_MAX]) + "\u2026"
    return text


def _items(cfg, args, state_dir, approving=False):
    """args.items -> [(path, sha, bytes)] after every check approve / reject run, in this order: a list of 1..BATCH_MAX
    objects {id: str, sha: str} (too_many / bad_request), each id a memory note (not_found), no note twice
    (duplicate), a usable ledger (ledger; approving needs it "ok"), each note waiting (not_waiting), each sha the
    sha256 of the note's bytes now (note_changed, hmac.compare_digest). Shared by preview, approve and reject."""
    raw = args.get("items")
    if not isinstance(raw, list) or not raw:
        raise AppError("bad_request", "items must be a list of {id, sha}")
    if len(raw) > mcapture.BATCH_MAX:
        raise AppError("too_many", f"at most {mcapture.BATCH_MAX} notes at once")
    if not all(isinstance(x, dict) and isinstance(x.get("id"), str) and isinstance(x.get("sha"), str) for x in raw):
        raise AppError("bad_request", "each item is {id, sha} with text values")
    paths = [resolve(cfg, x["id"]) for x in raw]
    keys = [mapproved.key(f) for f in paths]
    if len(set(keys)) != len(keys):
        raise AppError("duplicate", "the same note is selected twice")
    v = mapproved.View(cfg, state_dir)
    if not v.usable or (approving and v.ledger.status != "ok"):
        raise AppError("ledger", f"the approval ledger is {v.ledger.error or v.ledger.status}; nothing changed "
                                 "(`mind doctor`)")
    out = []
    for f, x in zip(paths, raw):
        if not v.waiting(f):
            raise AppError("not_waiting", f"{display_one(f.stem, 60)} does not wait for approval")
        data = mstate.read_bytes(f)
        if not hmac.compare_digest(mapproved.digest(data), x["sha"]):
            raise AppError("note_changed", f"{display_one(f.stem, 60)} changed since the app showed it; look again")
        out.append((f, x["sha"], data))
    return out


def _title(f, data):
    return display_one(mserve._unq(mind.frontmatter_all(data.decode("utf-8", "replace")).get("name")) or f.stem)


def _preview(cfg, args, req, state_dir, dialog):
    """What a strong gate (Touch ID) will be asked about, after the same checks as the change, so the owner is never
    asked to confirm a request keepsake will refuse. Changes nothing. approve takes {items}, keep takes {ids, edits}:
    the same args as the change it previews."""
    action = args.get("action")
    if action == "keep":  # the claims inbox-keep would save, edits applied: Touch ID names what is kept
        items = _keep_check(cfg, mcapture.inbox_for(cfg), _ids(args), _edits(args))
        claims = [i["claim"] for i in items]
        return {"count": len(claims), "reason": _reason(action, req.get("lang", "en"), [_line(c) for c in claims]),
                "digest": keep_digest(items)}
    if action == "edit":  # the drawn change and whether edit will need a strong gate; edit_note's checks run too
        f, sha, old, text, strong = _edit_check(cfg, args, state_dir)
        try:
            mcapture.edit_note(cfg, f, text, sha, confirm=_stop_at_dialog, state_dir=state_dir)
        except _AtDialog:
            pass
        return {"count": 1, "reason": _reason(action, req.get("lang", "en"), [_title(f, old)]), "strong": strong,
                "diff": diff_rows(old.decode("utf-8"), text)}
    if action != "approve":
        raise AppError("bad_request", "action must be approve, keep or edit")
    items = _items(cfg, args, state_dir, approving=True)
    if len(items) > 1:  # approve_batch's own pre-dialog refusals (alone, too_long), before any gate
        v = mapproved.View(cfg, state_dir)
        mcapture.group_text(cfg, mcapture.group_notes(cfg, [(f, d) for f, _, d in items], v), v, state_dir=state_dir)
    return {"count": len(items), "reason": _reason(action, req.get("lang", "en"), [_title(f, d) for f, _, d in items])}


def _method(req):
    return req["confirmed"]["method"]  # run() has passed the gate: a string from the command's set


def _approve(cfg, args, req, state_dir, dialog):
    """Approve 1..BATCH_MAX waiting notes: keepsake re-checks the sha the app sent (base / bases) and the bytes again
    after the gate, and records the decision with "via": the gate the app used."""
    items = _items(cfg, args, state_dir, approving=True)
    confirm = _gate("approve", req, STRONG, dialog)
    with mcapture.recorded_via(_method(req)):
        if len(items) == 1:
            f, sha, _ = items[0]
            mcapture.approve(cfg, f, confirm=confirm, base=sha, state_dir=state_dir, lock_timeout=1)
        else:
            mcapture.approve_batch(cfg, [f for f, _, _ in items], bases=[s for _, s, _ in items], confirm=confirm,
                                   state_dir=state_dir, lock_timeout=1)
    return {"approved": [mserve.note_id(f) for f, _, _ in items]}


def _reject(cfg, args, req, state_dir, dialog):
    """Move 1..BATCH_MAX waiting notes to keepsake's trash (30-day restore), one forget each. Every check runs for
    every note before the first one moves; forget's expect (mtime, size) refuses a write while its dialog is open."""
    raw = args.get("items")
    if _method(req) == "keepsake_dialog" and isinstance(raw, list) and len(raw) > 1:  # one keepsake dialog per note:
        raise AppError("bad_request", "with keepsake's own dialog, reject one note at a time")  # never half a group
    items = _items(cfg, args, state_dir)
    confirm = _gate("reject", req, ANY, dialog)
    done = []
    with mcapture.recorded_via(_method(req)):
        for f, sha, _ in items:
            try:
                if not hmac.compare_digest(mapproved.digest(mstate.read_bytes(f)), sha):
                    raise AppError("note_changed", f"{display_one(f.stem, 60)} changed since the app showed it")
                t = mcapture.forget(cfg, f, confirm=confirm, state_dir=state_dir)
            except (Exception, SystemExit) as err:
                if not done:
                    raise
                raise AppError(_mapped(err), f"{len(done)} of {len(items)} moved to the trash, then: "
                                             f"{_message(err)}") from None
            done.append({"id": mserve.note_id(f), "trash": t["id"]})
    return {"trashed": done}


# ------------------------------------------------------------------ inbox keep and drop (Task 6)

_CID = re.compile(r"\d{1,6}")


def _ids(args):
    """args.ids -> 1..BATCH_MAX candidate ids, each a string of 1-6 digits, none twice (bad_request / too_many /
    duplicate). Shared by preview keep, inbox-keep and inbox-drop."""
    raw = args.get("ids")
    if not isinstance(raw, list) or not raw:
        raise AppError("bad_request", "ids must be a list of candidate ids")
    if len(raw) > mcapture.BATCH_MAX:
        raise AppError("too_many", f"at most {mcapture.BATCH_MAX} suggestions at once")
    if not all(isinstance(x, str) and _CID.fullmatch(x) for x in raw):
        raise AppError("bad_request", "each candidate id is a string of digits")
    if len(set(raw)) != len(raw):
        raise AppError("duplicate", "the same suggestion is selected twice")
    return raw


def _edits(args):
    """args.edits -> {candidate id: edited claim}, {} when missing (as mserve.api_accept)."""
    edits = args.get("edits")
    edits = {} if edits is None else edits
    if not isinstance(edits, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in edits.items()):
        raise AppError("bad_request", "edits must map a candidate id to the edited claim")
    return edits


def _keep_check(cfg, inbox, ids, edits):
    """accept_batch's refusals before its dialog, without writing anything: an edit of an unselected id or a claim
    clean_claim refuses (refused), a candidate not pending (not_pending), an unknown scope (scope_unknown), a dialog
    or its later undo too long (too_long). -> the items as accept_batch will show and save them (edits applied)."""
    if set(edits) - set(ids):
        raise ValueError("an edit names a candidate that is not selected")
    clean = {k: mcapture.clean_claim(v) for k, v in edits.items()}
    inbox.check_writable()
    items = []
    for item in mcapture._pending_items(cfg, inbox, ids):
        cid = item["id"]
        has_target = item["op"] in ("UPDATE", "SUPERSEDE", "NOOP") and item.get("target") and Path(item["target"]).exists()
        if item.get("scope") == mcapture.UNKNOWN and not has_target:
            raise mcapture.ScopeUnknown(f"#{cid} has no known scope; pick a project first")
        if cid in clean:
            item = {**item, "claim": clean[cid]}
        items.append(mcapture._with_paragraph(item))
    mcapture.batch_text(items, "save")
    mcapture._reserve_undo(cfg, items)
    return items


# what accept_batch writes from a candidate (the note, its evidence line, the decision record): keep's digest covers it
KEEP_FIELDS = ("id", "op", "type", "scope", "claim", "target", "session", "session_dir", "evidence", "message",
               "message_full")


def keep_digest(items):
    """sha256 of the candidates exactly as inbox-keep will save them (KEEP_FIELDS, edits applied, evidence paragraph
    re-derived), canonical JSON. `preview keep` returns it; inbox-keep compares it inside accept_batch's confirm step,
    under its accept lock, with the very items it then saves (security review r1 I1)."""
    rows = [{k: i.get(k) for k in KEEP_FIELDS} for i in items]
    blob = json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return mapproved.digest(blob.encode("utf-8", "surrogatepass"))


def _pending(inbox, ids):
    return {i for i in ids if (inbox.get(i) or {}).get("status") == "pending"}


def _partly(inbox, ids, before, status, verb, err):
    """After keepsake raised mid-group: re-raise when nothing changed, else say how many already changed. `before`:
    the ids pending before the call, so one decided earlier is never counted as done by this call."""
    done = [i for i in ids if i in before and (inbox.get(i) or {}).get("status") == status]
    if not done:
        raise err
    raise AppError(_mapped(err), f"{len(done)} of {len(ids)} {verb}, then: {_message(err)}") from None


def _inbox_keep(cfg, args, req, state_dir, dialog):
    """Save 1..BATCH_MAX inbox suggestions as memory notes after ONE strong gate (keepsake_dialog: keepsake's one
    batch dialog for the group). Edits replace a claim before the gate. `digest` (required) is `preview keep`'s: the
    items accept_batch is about to save must hash to it, checked in its confirm step under its accept lock, before any
    dialog (note_changed, nothing saved). Recorded with "via" for the 30-day undo."""
    ids, edits = _ids(args), _edits(args)
    digest = args.get("digest")
    if not isinstance(digest, str) or not _SHA.fullmatch(digest):
        raise AppError("bad_request", "digest must be the one preview keep returned")
    inbox = mcapture.inbox_for(cfg)
    confirm = _gate("inbox-keep", req, STRONG, dialog)

    def checked(items, verb, *a, **k):
        if not hmac.compare_digest(keep_digest(items), digest):
            raise AppError("note_changed", "a suggestion changed since the app showed it; look again")
        return (confirm or mcapture.mac_confirm_batch)(items, verb, *a, **k)
    before = _pending(inbox, ids)
    with mcapture.recorded_via(_method(req)):
        try:
            res = mcapture.accept_batch(cfg, inbox, ids, edits=edits, confirm=checked, state_dir=state_dir)
        except (Exception, SystemExit) as err:
            _partly(inbox, ids, before, "accepted", "saved", err)
    return {"decision": res["decision"],
            "saved": [{"cid": s["id"], "id": mserve._id_if_memory(cfg, s["path"]),
                       "title": display_one(Path(s["path"]).stem)} for s in res["saved"]],
            "skipped": list(res.get("skipped", []))}


def _inbox_drop(cfg, args, req, state_dir, dialog):
    """Reject 1..BATCH_MAX inbox suggestions after one gate (in_app is enough). Recorded with "via"."""
    ids = _ids(args)
    inbox = mcapture.inbox_for(cfg)
    confirm = _gate("inbox-drop", req, ANY, dialog)
    before = _pending(inbox, ids)
    with mcapture.recorded_via(_method(req)):
        try:
            res = mcapture.reject_batch(cfg, inbox, ids, confirm=confirm, state_dir=state_dir)
        except (Exception, SystemExit) as err:
            _partly(inbox, ids, before, "rejected", "dropped", err)
    return {"decision": res["decision"], "rejected": list(res["rejected"]), "skipped": list(res.get("skipped", []))}


# ------------------------------------------------------------------ edit and delete (Task 7)

FACT_TYPES = ("project", "reference")  # every other type, and every doubtful one, is treated as a rule


def _is_rule(old_text, new_text, waiting):
    """True when an edit needs the strong gate: the note waits (saving it approves it), or its type before or after is
    not plainly a fact (feedback / user, or unknown: fail closed). So a fact turned into a rule, or a rule into a
    fact, is a rule edit too."""
    return bool(waiting) or any(mapproved.policy_type(t) not in FACT_TYPES for t in (old_text, new_text))


def _normal(text):
    """The text edit_note will write (CRLF as LF, one closing newline), so the gate is decided on those bytes."""
    text = text.replace("\r\n", "\n")
    return text if text.endswith("\n") else text + "\n"


def _note_args(cfg, args):
    """args {id, sha} -> (memory note, sha); the id resolves only to a current memory note (not_found)."""
    if not isinstance(args.get("id"), str) or not isinstance(args.get("sha"), str):
        raise AppError("bad_request", "id and sha are required text values")
    return resolve(cfg, args["id"]), args["sha"]


def _same(f, sha, data=None):
    """note_changed unless the note's bytes now are the bytes the app showed (sha256, hmac.compare_digest)."""
    data = mstate.read_bytes(f) if data is None else data
    if not hmac.compare_digest(mapproved.digest(data), sha):
        raise AppError("note_changed", f"{display_one(f.stem, 60)} changed since the app showed it; look again")
    return data


def _edit_check(cfg, args, state_dir):
    """edit's checks before any gate, shared with preview edit: args {id, sha, text} (bad_request / not_found), a
    working ledger (ledger: status "ok", as approve needs), the sha of the bytes now
    (note_changed). -> (note, sha, old bytes, text as it will be written, strong gate needed)."""
    f, sha = _note_args(cfg, args)
    text = args.get("text")
    if not isinstance(text, str):
        raise AppError("bad_request", "text must be the note's whole new text")
    v = mapproved.View(cfg, state_dir)
    if v.ledger.status != "ok":  # the edit is recorded as approved: with no working ledger it would end up waiting
        raise AppError("ledger", f"the approval ledger is {v.ledger.error or v.ledger.status}; nothing changed "
                                 "(`mind doctor`)")
    old = _same(f, sha)
    # waiting judged on the bytes just checked too (View reads the file again): an unapproved one is never in_app
    waiting = v.waiting(f) or v.ledger.notes.get(mapproved.key(f)) != mapproved.digest(old)
    text = _normal(text)
    return f, sha, old, text, _is_rule(old, text, waiting)


class _AtDialog(Exception):
    """preview edit: edit_note reached its dialog, so every check before it passed."""


def _stop_at_dialog(*a, **k):
    raise _AtDialog()


def _edit(cfg, args, req, state_dir, dialog):
    """Replace a memory note's text (keepsake's edit_note: its checks, the base sha, the old version kept). A rule edit
    (see _is_rule) needs a strong gate. A saved edit is the owner's decision, so the bytes written are approved; an
    edit that changes nothing approves nothing, and bytes that differ from the ones written are never approved."""
    f, sha, _, text, strong = _edit_check(cfg, args, state_dir)
    confirm = _gate("edit", req, STRONG if strong else ANY, dialog)
    with mcapture.recorded_via(_method(req)):
        out = mcapture.edit_note(cfg, f, text, sha, confirm=confirm, state_dir=state_dir)
    if out["changed"]:
        data = mstate.read_bytes(f)
        if hmac.compare_digest(mapproved.digest(data), out["sha"]) and not mapproved.approve_bytes(f, data, state_dir):
            raise AppError("ledger", "the edit is saved, but the approval ledger could not record it, so the note "
                                     "still waits for you (`mind doctor`)")
    return {"id": mserve.note_id(f), "sha": out["sha"], "changed": bool(out["changed"])}


def _delete(cfg, args, req, state_dir, dialog):
    """Move one memory note to keepsake's trash (30-day restore) with keepsake's forget. The sha is checked before the
    gate and again when forget has read the note (inside its dialog step); forget's own check refuses a note changed
    while the dialog is open."""
    f, sha = _note_args(cfg, args)
    _same(f, sha)
    confirm = _gate("delete", req, ANY, dialog)

    def checked(info):
        _same(f, sha)
        return confirm(info) if confirm else mcapture.mac_confirm(info, mcapture.forget_message(info), "Delete")
    with mcapture.recorded_via(_method(req)):
        t = mcapture.forget(cfg, f, confirm=checked, state_dir=state_dir)
    return {"trash": t["id"]}


def _approval(state_dir):
    """B26's approval policy as the app shows it: the types that wait (rules always do) and keepsake's own name for
    it (mapproved.policy_name, as `mind approval` and the review page say it); None when the ledger cannot be read."""
    led = mapproved.load(state_dir)
    if led.status not in ("ok", "fallback"):
        return None
    w = led.wait_for()
    return {"wait_for": [t for t in mapproved.ORDER if t in w], "name": mapproved.policy_name(w)}


def _settings(cfg, args, req, state_dir, dialog):
    """The settings the app shows and may change (mconfig.APP_KEYS, plus B26's approval policy): ui_language None =
    the app decides; notifications are on unless the config file says false."""
    import mconfig
    raw = mconfig.read_clean()
    return {"approval": _approval(state_dir), "ui_language": raw.get("ui_language"),
            "app_notifications": raw.get("app_notifications", True)}


POLICY_LOCK_WAIT = 1  # seconds settings-set waits for an open approval dialog before `busy`


def _loosening_refused(*a, **k):
    """settings-set's confirm for an in_app change keepsake found loosening after all (the policy moved since mapp read
    it): keepsake asks for a confirmation only when fewer types would wait, and in_app is never enough for that."""
    raise AppError("gate_required", "letting fewer notes wait needs one of: " + ", ".join(sorted(STRONG)))


def _types(x, name):
    """A list of 1..len(TYPES) known note type names (exact, no case folding), else bad_request."""
    if (not isinstance(x, list) or not x or not all(isinstance(t, str) for t in x)
            or len(x) > len(mapproved.TYPES)):
        raise AppError("bad_request", f"{name} is a list of note types: " + ", ".join(mapproved.TYPES))
    return x


_UNSET = object()  # settings-set sent no expect_wait_for (null is a bad value, not "absent")


def _set_policy(cfg, want, req, state_dir, dialog, expect=_UNSET):
    """B26 approval policy through keepsake's own `mind approval` path (mcapture.set_approval: its checks, its lock, its
    dialog for keepsake_dialog, its decision record), recorded with "via". F6: when ANY type would stop waiting the
    gate is STRONG, even when another type starts waiting (a swap); only a pure tightening may use in_app. keepsake
    re-checks under its lock: should it find a loosening anyway, an in_app call is refused (gate_required). `expect`
    (optional, the wait_for list the app showed) binds the write to that policy: keepsake compares it under the same
    lock and refuses (policy_changed) when the policy moved, so Touch ID never frees a type its reason did not name."""
    _types(want, "approval_wait_for")
    if expect is _UNSET:
        expect = None
    else:
        _types(expect, "expect_wait_for")
        if set(expect) - set(mapproved.TYPES):
            raise AppError("bad_request", "expect_wait_for is a list of note types: " + ", ".join(mapproved.TYPES))
    bad = sorted(set(want) - set(mapproved.TYPES))
    if bad:
        raise AppError("refused", f"unknown note type(s): {', '.join(bad)}; nothing changed")
    if not set(mapproved.RULE_TYPES) <= set(want):
        raise AppError("refused", "rules (feedback, user) always wait for you; nothing changed")
    led = mapproved.load(state_dir)
    if led.status != "ok" or led.version != mapproved.CURRENT:
        raise AppError("ledger", f"the approval ledger is {led.error or led.status}; nothing changed (`mind doctor`)")
    loosening = bool(led.wait_for() - set(want))
    if loosening or _method(req) in STRONG:
        confirm = _gate("settings-set", req, STRONG, dialog)
    else:
        confirm = _loosening_refused
    with mcapture.recorded_via(_method(req)):
        try:
            mcapture.set_approval(cfg, want, confirm=confirm, state_dir=state_dir, lock_timeout=POLICY_LOCK_WAIT,
                                  expect=expect)
        except mcapture.LedgerBroken as err:
            raise AppError("ledger", str(err)) from None


def _settings_set(cfg, args, req, state_dir, dialog):
    """Change app settings with mconfig.update (only APP_KEYS, each validated; every other key kept; atomic), or the
    B26 approval policy (`approval_wait_for`, alone in its call so one call is all or nothing; only the optional
    `expect_wait_for` may come with it). The app settings never make fewer notes wait, so in_app is enough for them; the
    policy's gate is in _set_policy."""
    if not args:
        raise AppError("bad_request", "args must name at least one setting")
    if "approval_wait_for" in args or "expect_wait_for" in args:
        if "approval_wait_for" not in args or set(args) - {"approval_wait_for", "expect_wait_for"}:
            raise AppError("bad_request", "change approval_wait_for on its own, in its own call (expect_wait_for may "
                                          "come with it)")
        _set_policy(cfg, args["approval_wait_for"], req, state_dir, dialog, args.get("expect_wait_for", _UNSET))
        return _settings(cfg, {}, req, state_dir, dialog)
    import mconfig
    try:
        mconfig.update(args)
    except ValueError as err:
        raise AppError("refused", f"{err}; nothing changed") from None
    return _settings(cfg, {}, req, state_dir, dialog)


# doctor message -> the fix keepsake already has for it (health.items[].fix: the first key that matches, else None)
FIXES = {"reindex": re.compile(r"run `mind index`"), "migrate": re.compile(r"`mind migrate`")}
HEALTH_AR = {"ok": "كل شيء سليم", "look": "عدد الأمور التي تحتاج إلى مراجعة: {n}"}
NEEDS_LOOK = ("error", "warn")  # an "info" line is a note, not a problem


def _ollama():
    """'off' (no embedding model configured), 'running' (Ollama answers a 1 s probe on 127.0.0.1), 'not_running'."""
    import mindex
    e = mindex.embedder_from_config()
    if e is None:
        return "off"
    import minit
    return "running" if minit.ollama_state(e.name, url=e.url, timeout=1.0) in ("ok", "no-model") else "not_running"


def _health(cfg, args, req, state_dir, dialog):
    """`mind doctor` for the app: each line's level, its text drawn on one line (keepsake's English words in v1: a
    known limit) and the fix the app may offer; whether Ollama runs; a one-line summary in the request's language."""
    items = []
    for level, msg in mind.doctor(cfg):
        fix = next((k for k, rx in FIXES.items() if rx.search(str(msg))), None)
        items.append({"level": _opt(level, 10), "text": _line(" ".join(str(msg).split())), "fix": fix})
    n = sum(1 for i in items if i["level"] in NEEDS_LOOK)
    if req.get("lang") == "ar":
        summary = HEALTH_AR["look"].format(n=n) if n else HEALTH_AR["ok"]
    else:
        summary = f"{n} thing(s) need a look" if n else "All good"
    return {"items": items, "ollama": _ollama(), "summary": summary}


def _fix(cfg, args, req, state_dir, dialog):
    """Run one fix keepsake already has (FIXES: `mind index`'s own function, mversion.migrate), then answer fresh
    health. busy when another index run holds the lock; refused when the fix did not finish."""
    name = args.get("fix")
    if not isinstance(name, str) or name not in FIXES:
        raise AppError("bad_request", f"fix must be one of: {', '.join(FIXES)}")
    with contextlib.redirect_stdout(sys.stderr):  # keepsake's report lines never reach the one JSON answer
        if name == "reindex":
            try:
                ran = mind.index_cmd(cfg)
            except SystemExit:
                raise AppError("refused", "the index could not be refreshed; see health") from None
            if not ran:
                raise AppError("busy", "another index run is in progress; try again in a minute")
        else:
            import mversion
            if any(r.get("action") == "failed" for r in mversion.migrate(cfg)):
                raise AppError("refused", "a data store could not be migrated; see health")
    return {"fix": name, "done": True, "health": _health(cfg, {}, req, state_dir, dialog)}


# ------------------------------------------------------------------ changed and undo (Task 9, B26)

CHANGED_DAYS = (1, 30)  # the app may ask for 1 to 30 days (the ledger keeps mapproved.CHANGE_DAYS)
_CHANGE = re.compile(r"c-[0-9a-f]{8}")
_SHA = re.compile(r"[0-9a-f]{64}")


def _days(args):
    d = args.get("days", 7)
    if type(d) is not int or not CHANGED_DAYS[0] <= d <= CHANGED_DAYS[1]:  # type(): True is an int in Python
        raise AppError("bad_request", f"days must be a whole number from {CHANGED_DAYS[0]} to {CHANGED_DAYS[1]}")
    return d


def _change_diff(cfg, f, c, data, state_dir):
    """The change itself as DiffRows: the earlier version (sha-verified copy store, else the backup git) against the
    version the policy accepted (its copy, else the file when it still has those bytes). None for a new note or when
    either version is gone (as mserve._change_diff)."""
    if c["kind"] != "changed" or not c.get("prev"):
        return None
    new = mapproved.get_copy(c["sha"], state_dir)
    if new is None and data is not None and mapproved.digest(data) == c["sha"]:
        new = data
    old = mapproved.get_copy(c["prev"], state_dir)
    if old is None and f is not None:
        old = mapproved.previous_bytes(cfg, f, c["prev"])
    if new is None or old is None:
        return None
    return diff_rows(old.decode("utf-8", "replace"), new.decode("utf-8", "replace"))


def _why_not(led, c, data):
    """Why the app must not offer Undo for a row, None when it may (undo_changes re-checks all of it anyway):
    undone; newer_first (a later open change of the same note); changed_again (the file or the ledger moved on)."""
    if c.get("undone") is not None:
        return "undone"
    latest = [x for x in led.changes if x["path"] == c["path"] and x.get("undone") is None]
    if latest and latest[-1]["id"] != c["id"]:
        return "newer_first"
    if data is None or mapproved.digest(data) != c["sha"] or led.notes.get(c["path"]) != c["sha"]:
        return "changed_again"
    return None


def _changed(cfg, args, req, state_dir, dialog):
    """B26: the fact and link notes the approval policy let go live in the last `days` days, one row per note as
    `mind changes` and the review page list them (mapproved.changes_rows, after record_policy), every note-derived
    string drawn. Only a current memory note is read, never a path from the ledger."""
    days = _days(args)
    _record_policy(cfg, state_dir)
    led = mapproved.load(state_dir)
    files = {mapproved.key(f): f for f in mind.memory_files(cfg)}
    items = []
    for c in mapproved.changes_rows(cfg, days, state_dir, ledger=led):
        f, data = files.get(c["path"]), None
        if f is not None and mcapture.is_memory_note(cfg, f) and not f.is_symlink():
            try:
                data = mstate.read_bytes(f)
            except OSError:
                data = None
        else:
            f = None
        text = data.decode("utf-8", "replace") if data is not None else ""
        why_not = _why_not(led, c, data)
        title = mserve._unq(mind.frontmatter_all(text).get("name")) or (f.stem if f else mstate.held_name(c["path"]))
        items.append({"change": c["id"], "id": mserve.note_id(f) if f is not None else None,
                      "title": display_one(title), "project": display_one(mserve._project(cfg, f or Path(c["path"]))),
                      "type": _opt(c.get("type")), "kind": _opt(c.get("kind")),
                      "date": time.strftime("%Y-%m-%d", time.localtime(c["ts"])),
                      "sha": c["sha"], "lines": display_lines(text) if data is not None else [],
                      "diff": _change_diff(cfg, f, c, data, state_dir), "undoable": why_not is None,
                      "why_not": why_not})
    return {"items": items, "days": days}


def _undo(cfg, args, req, state_dir, dialog):
    """B26: undo 1..BATCH_MAX changes the policy accepted with keepsake's undo_changes (all or nothing, ONE dialog for
    a group; keepsake_dialog: keepsake shows it). Each item names the change and the sha of the version the app
    showed; keepsake re-checks both, the file and the ledger before and after the gate. Recorded with "via"."""
    raw = args.get("items")
    if not isinstance(raw, list) or not raw:
        raise AppError("bad_request", "items must be a list of {change, sha}")
    if len(raw) > mcapture.BATCH_MAX:
        raise AppError("too_many", f"at most {mcapture.BATCH_MAX} changes at once")
    if not all(isinstance(x, dict) and isinstance(x.get("change"), str) and _CHANGE.fullmatch(x["change"])
               and isinstance(x.get("sha"), str) and _SHA.fullmatch(x["sha"]) for x in raw):
        raise AppError("bad_request", "each item is {change: \"c-…\", sha: 64 hex}")
    pairs = [(x["change"], x["sha"]) for x in raw]
    if len({c for c, _ in pairs}) != len(pairs):
        raise AppError("duplicate", "the same change is selected twice")
    confirm = _gate("undo", req, ANY, dialog)
    with mcapture.recorded_via(_method(req)):
        mcapture.undo_changes(cfg, pairs, confirm=confirm, state_dir=state_dir, lock_timeout=1)
    return {"undone": [c for c, _ in pairs]}


# name -> fn(cfg, args, req, state_dir, dialog) -> data dict; one handler for every name in READ + CHANGE
HANDLERS = dict(version=_version, counts=_counts, rules=_rules, changed=_changed, inbox=_inbox, notes=_notes,
                search=_search, note=_note, preview=_preview, approve=_approve, reject=_reject, undo=_undo,
                edit=_edit, delete=_delete, settings=_settings, health=_health, fix=_fix,
                **{"inbox-keep": _inbox_keep, "inbox-drop": _inbox_drop, "settings-set": _settings_set})


def _ok(data):
    return 0, {"v": CONTRACT, "ok": True, "data": data}


def _refuse(code, message):
    n, text = MESSAGE_MAX, ""
    while n > 0:  # drawn code points make a line longer: cut the source until the drawn message fits
        text = display_one(message, n)
        if len(text) <= MESSAGE_MAX:
            break
        n = min(n - 1, n * MESSAGE_MAX // len(text))
    message = (text if n > 0 else "") or code.replace("_", " ")
    return (2 if code in EXIT_2 else 1), {"v": CONTRACT, "ok": False, "error": {"code": code, "message": message}}


def _mapped(err):
    """One place for every keepsake exception -> contract error code. Order matters: NotPending is a SystemExit,
    NeedsUser an OSError."""
    if isinstance(err, AppError):
        return err.code
    for cls, code in ((mcapture.NotPending, "not_pending"), (mcapture.Busy, "busy"), (mcapture.NeedsUser, "needs_user"),
                      (mcapture.NoteChanged, "note_changed"), (mcapture.NotGroupable, "alone"),
                      (mcapture.DialogTooLong, "too_long"), (mcapture.ScopeUnknown, "scope_unknown"),
                      (mcapture.PolicyChanged, "policy_changed"), (mserve.NotFound, "not_found")):
        if isinstance(err, cls):
            return code
    return "refused"  # SystemExit (mcapture._note_path, forget), ValueError, OSError, anything else


def _message(err):
    if isinstance(err, AppError):
        return err.message
    if isinstance(err, SystemExit):
        return err.code if isinstance(err.code, str) else ""
    return str(err)


def _request(stdin):
    """stdin (str or bytes) -> the request dict, or AppError."""
    if isinstance(stdin, bytes):
        if len(stdin) > MAX_REQUEST:
            raise AppError("bad_request", "the request is larger than 1 MiB")
        try:
            stdin = stdin.decode("utf-8")
        except UnicodeDecodeError:
            raise AppError("bad_request", "the request is not UTF-8") from None
    elif not isinstance(stdin, str) or len(stdin.encode("utf-8", "surrogatepass")) > MAX_REQUEST:
        raise AppError("bad_request", "the request is larger than 1 MiB")
    try:
        req = json.loads(stdin)
    except (ValueError, RecursionError):
        raise AppError("bad_request", "the request is not one JSON object") from None
    if not isinstance(req, dict):
        raise AppError("bad_request", "the request is not one JSON object")
    v = req.get("v")
    if type(v) is not int or v != CONTRACT:  # type(): True == 1 in Python
        raise AppError("contract", f"this keepsake speaks contract {CONTRACT}")
    if not isinstance(req.setdefault("args", {}), dict):
        raise AppError("bad_request", "args must be an object")
    if req.get("lang", "en") not in ("en", "ar"):
        raise AppError("bad_request", "lang must be en or ar")
    return req


# ------------------------------------------------------------------ under Claude Code? (security review r2, e)

# set by Claude Code in the environment of what it runs; used only when there is no way to walk the processes at all
CLAUDE_SIGNALS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_EXECPATH", "CLAUDE_PID")
ANCESTOR_MAX = 64  # hops; a longer chain (or a loop) stops the walk there


class WalkerMissing(OSError):
    """This system has no way to list processes (no `ps`, no /proc, no Toolhelp32): the only case in which the
    process check falls back to Claude Code's environment variables (security review r3)."""


def _is_claude(name, arg1=""):
    """A Claude Code process: its executable is `claude` (the native build, also the desktop app's copy under
    "Application Support", the desktop app `Claude`, `claude.exe`), or node / bun running a script whose path has a
    `claude`, `claude-code…` or `claude-agent-sdk…` part (the npm packages)."""
    def parts(x):
        return [p for p in re.split(r"[/\\]", str(x).lower()) if p]
    b = (parts(name) or [""])[-1]
    b = b[:-4] if b.endswith(".exe") else b
    if b == "claude":
        return True
    return b in ("node", "bun") and any(p == "claude" or p.startswith(("claude-code", "claude-agent-sdk"))
                                        for p in parts(arg1))


def _ancestors():
    """[(pid, executable, first argument)] from this process up to the root: /proc on Linux; `ps` on macOS and other
    Unix (the executable as one field, `comm`, never split on spaces; a second `ps` for the script of a node / bun
    ancestor); Toolhelp32 on Windows (executable names only). WalkerMissing when the system has no walker; any other
    failure (no file descriptors, no fork, a timeout, output without this process) raises too, and refuses."""
    import subprocess
    me = os.getpid()
    table = {}
    if sys.platform == "win32":
        table = _windows_processes()
    elif os.path.isdir("/proc/self"):
        pid = me
        for _ in range(ANCESTOR_MAX):
            try:
                with open(f"/proc/{pid}/stat", "rb") as f:
                    stat = f.read().decode("utf-8", "replace")
                ppid = int(stat[stat.rindex(")") + 2:].split()[1])
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    argv = f.read().decode("utf-8", "replace").split("\0")
            except OSError:
                # r4 minor: /proc mounted with hidepid hides another user's process above ours (a root sshd): the
                # visible part of the chain decides when Claude Code is in it, else no walker (the env rule)
                if pid == me or not _hidepid():
                    raise
                if any(_is_claude(n, a) for p, (_, n, a) in table.items() if p != me):
                    break
                raise WalkerMissing(f"hidepid hides process {pid}") from None
            table[pid] = (ppid, argv[0] if argv else "", _script(argv[1:]))
            if ppid <= 1:
                break
            pid = ppid
    else:
        def ps(fields, *more):
            try:
                return subprocess.run(["ps", "-o", fields, *more], capture_output=True, timeout=2, check=True,
                                      env={"PATH": "/bin:/usr/bin", "LC_ALL": "C"}).stdout.decode("utf-8", "replace")
            except FileNotFoundError as err:
                raise WalkerMissing(str(err)) from None
        for line in ps("pid=,ppid=,comm=", "-A").splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                table[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "", "")
        mine = set(_chain(table, me))  # r4 minor: the second `ps` reads only this process's ancestors
        script = [p for p in table if p in mine and re.split(r"[/\\]", table[p][1])[-1].lower() in ("node", "bun")]
        if script:
            for line in ps("pid=,args=", "-p", ",".join(map(str, script))).splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) in table:
                    pp, name, _ = table[int(parts[0])]
                    rest = parts[1][len(name):] if parts[1].startswith(name) else parts[1].split(" ", 1)[-1]
                    table[int(parts[0])] = (pp, name, _script(rest.strip().split(" "), whole=True))
    if me not in table:
        raise OSError("this process is not in the process list")
    return [(pid,) + tuple(table[pid][1:]) for pid in _chain(table, me)]


def _chain(table, me):
    """The pids from `me` up through `table` ({pid: (ppid, …)}), at most ANCESTOR_MAX, stopping at a loop."""
    chain, pid = [], me
    while pid in table and len(chain) < ANCESTOR_MAX and pid not in chain:
        chain.append(pid)
        pid = table[pid][0]
    return chain


NODE_VALUE_OPTS = ("-r", "--require", "--import", "--loader", "--experimental-loader", "--env-file", "--title",
                   "-C", "--conditions", "--input-type", "--inspect-port", "--cpu-prof-dir", "--heap-prof-dir")
SCRIPT_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx")


def _script(args, whole=False):
    """The script a node / bun process runs: its first argument that is not an option (nor an option's value, `-r
    pre.js`); only that path decides, never a later argument (r5: `node server.js /data/claude/cache` is not Claude
    Code). With `whole` the words come from `ps -o args=` split on single spaces, so a path with spaces ("My Tools") is
    joined back up to the first word that ends in a script suffix (.js, .mjs, .ts …); without one, up to the next
    option (r6)."""
    i = 0
    while i < len(args) and (args[i].startswith("-") or args[i] == ""):
        i += 2 if args[i] in NODE_VALUE_OPTS else 1
    if i >= len(args):
        return ""
    if not whole:
        return args[i]
    for k in range(i, len(args)):
        if args[k].lower().endswith(SCRIPT_SUFFIXES):
            return " ".join(args[i:k + 1])
    out = []  # r6: no suffix (an npm bin symlink such as …/Application Support/nvm/bin/claude): up to the next option
    for a in args[i:]:
        if out and a.startswith("-"):
            break
        out.append(a)
    return " ".join(out)


def _hidepid():
    """Is /proc mounted with hidepid (other users' processes hidden or unreadable)?"""
    try:
        with open("/proc/self/mountinfo", "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return False
    for line in text.splitlines():
        parts = line.split(" ")
        if len(parts) > 4 and parts[4] == "/proc" and re.search(r"hidepid=(?!0\b|off\b)", line):
            return True
    return False


def _windows_processes():
    """{pid: (parent pid, exe name, "")} from a Toolhelp32 snapshot (kernel32 through ctypes, argtypes set)."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (ImportError, AttributeError, OSError) as err:
        raise WalkerMissing(str(err)) from None

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    entry = ctypes.POINTER(PROCESSENTRY32W)
    k32.CreateToolhelp32Snapshot.argtypes, k32.CreateToolhelp32Snapshot.restype = [wintypes.DWORD, wintypes.DWORD], \
        wintypes.HANDLE
    for fn in (k32.Process32FirstW, k32.Process32NextW):
        fn.argtypes, fn.restype = [wintypes.HANDLE, entry], wintypes.BOOL
    k32.CloseHandle.argtypes, k32.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        raise OSError("CreateToolhelp32Snapshot failed")
    table = {}
    try:
        e = PROCESSENTRY32W(); e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            table[int(e.th32ProcessID)] = (int(e.th32ParentProcessID), e.szExeFile, "")
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return table


def _under_claude_code():
    """Is any process above this one Claude Code (a second layer behind the CLAUDECODE check and the guard: a
    command Claude runs with CLAUDECODE cleared is still its child)? A failed walk refuses (a caller inside the tree
    can make it fail: `ulimit -n`, `ulimit -u`); only where the system has no walker at all do Claude Code's own
    environment variables decide, so the owner's app keeps working there."""
    try:
        return any(_is_claude(name, arg1) for _, name, arg1 in _ancestors()[1:])
    except WalkerMissing:
        return any(os.environ.get(k) for k in CLAUDE_SIGNALS)
    except Exception:
        return True


def run(argv, stdin, cfg=None, state_dir=None, dialog=None):
    """One `mind app` call -> (exit code, response dict). Never raises (but KeyboardInterrupt). The order of the checks
    is fixed: argv shape, CLAUDECODE, the request, the gate, the handler. `dialog` stubs keepsake's dialogs (tests)."""
    try:
        if not isinstance(argv, (list, tuple)) or len(argv) != 1:
            raise AppError("bad_request", "mind app takes exactly one command word; arguments go in the JSON request")
        cmd = argv[0]
        if cmd not in READ and cmd not in CHANGE:
            raise AppError("unknown_command", f"no command {str(cmd)[:40]!r}")
        if mind._in_claude_code() and cmd not in OUTSIDE_CLAUDE_CODE_TOO:  # every change, most reads
            raise AppError("inside_claude_code", "mind app does not run inside Claude Code; use the keepsake app")
        if cmd in CHANGE and _under_claude_code():  # also when CLAUDECODE was cleared on the way (security r2 e)
            raise AppError("refused", "mind app changes do not run under Claude Code; use the keepsake app")
        req = _request(stdin)
        if cmd in CHANGE:
            _gate(cmd, req, GATES[cmd], dialog)
        if cfg is None and cmd != "version":
            cfg = mind.default_config()
        data = HANDLERS[cmd](cfg, req["args"], req, state_dir, dialog)
        if not isinstance(data, dict):
            raise TypeError(f"{cmd} answered {type(data).__name__}, not an object")
        resp = _ok(data)
        _dump(resp[1])  # inside the try: a Path, set, NaN or a cycle in data becomes `refused`, never a traceback
        return resp
    except Exception as err:
        return _refuse(_mapped(err), _message(err))
    except SystemExit as err:  # mcapture raises it for "no such note" (F1): still one JSON answer
        return _refuse(_mapped(err), _message(err))


# main's last resort when a response cannot be encoded (never expected: run checks the encoding first)
FALLBACK = '{"v": 1, "ok": false, "error": {"code": "refused", "message": "keepsake could not encode its answer"}}'


def _dump(resp):
    """The one JSON line of an answer. allow_nan=False: NaN and Infinity are not JSON (the app's parser refuses them)."""
    return json.dumps(resp, ensure_ascii=False, allow_nan=False)


@contextlib.contextmanager
def _stdout_to_stderr():
    """While a command runs, everything printed (by Python or a child process) goes to stderr, never stdout."""
    try:
        sys.stdout.flush()
    except Exception:
        pass
    saved = None
    try:
        saved = os.dup(1)
        os.dup2(2, 1)
    except OSError:
        saved = None
    try:
        with contextlib.redirect_stdout(sys.stderr):
            yield
    finally:
        if saved is not None:
            try:
                sys.stderr.flush()
            except Exception:
                pass
            os.dup2(saved, 1)
            os.close(saved)


def main(argv):
    """`mind app <command>`: read the request, run it, write exactly one JSON object (UTF-8, one line) to stdout."""
    try:
        src = getattr(sys.stdin, "buffer", None)
        data = src.read(MAX_REQUEST + 1) if src is not None else sys.stdin.read(MAX_REQUEST + 1)
    except (OSError, ValueError, AttributeError):
        data = b""
    with _stdout_to_stderr():
        code, resp = run(list(argv), data)
    try:
        text = _dump(resp)
    except (TypeError, ValueError, RecursionError):
        code, text = 1, FALLBACK
    payload = (text + "\n").encode("utf-8", "replace")
    out = getattr(sys.stdout, "buffer", None)
    if out is not None:
        sys.stdout.flush()
        out.write(payload)
        out.flush()
    else:
        sys.stdout.write(payload.decode("utf-8"))
        sys.stdout.flush()
    return code
