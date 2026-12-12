"""mserve: `mind serve`, a local review page for Claude's memory (inbox, memories, activity) in English or Egyptian
Arabic (one page; its strings live in serve.html's i18n table, the activity explanations here, by `lang`).

Security model (see test_serve.py): bound to 127.0.0.1 only; the Host header must be exactly 127.0.0.1:<port> or
localhost:<port> (DNS rebinding); every /api call needs the per-launch token (X-Mind-Token, compared in constant
time), which the URL carries in its fragment so it never reaches a log or a Referer; state-changing calls are POST
with a JSON body, a same-origin Origin when one is sent and no cross-site Sec-Fetch-Site; strict CSP (inline script
and style allowed by hash only). Notes are addressed by server-issued ids, never by paths from the request. The
token only proves a request came from the page: every save, reject, undo, edit, forget and restore still shows a Mac dialog
from inside the mcapture function itself. `confirm` exists only so tests can stub that dialog; it is a Python
argument of MindServer and is not reachable over HTTP or from the CLI. GET endpoints never write state. The page's
language (`--lang` / config `ui_language`) is one of two fixed words written into an attribute of <html>, outside the
hashed blocks; the API's optional `lang` (en|ar, else 400) only picks the wording of the explanations.
"""
import base64, hashlib, hmac, json, re, secrets, sys, time
from contextlib import closing, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import mapproved, mind, mcapture, mstate, mversion

DEFAULT_PORT = 8767
MAX_BODY = 256 * 1024
PAGE = Path(__file__).resolve().parent / "serve.html"
NOTE_ID = re.compile(r"n[0-9a-f]{16}")
_DEFAULT = object()
FSI, PDI = "⁨", "⁩"  # Unicode isolates: Latin names inside Arabic sentences
LANGS = ("en", "ar")  # the page's languages (B7a)
LANG_SLOT = 'data-ui-lang=""'  # on serve.html's <html> tag: the server's language choice, outside every hashed block


class NotFound(LookupError):
    pass


def _hash(body):
    return "'sha256-" + base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode() + "'"


def server_lang(cli=None, raw=None):
    """The language the server imposes on the page: `mind serve --lang` (en|ar), else the config's `ui_language` when
    valid, else None (the page then uses the owner's last pick on its switch, then the browser's languages, then
    English). A bad --lang is a ValueError; a bad config value is ignored here (mind doctor reports it)."""
    if cli is not None:
        return _lang(cli)
    import mconfig
    v = mconfig.clean(mconfig.read_file() if raw is None else raw).get("ui_language")
    return v if v in LANGS else None


def load_page(path=PAGE, lang=None):
    """(html bytes, CSP) — the inline <script>/<style> blocks are allowed by their sha256 only. `lang` (en|ar|None)
    fills the data-ui-lang attribute of <html>; it is one of two fixed words, never request data, and the hashed
    blocks are untouched, so the CSP is the same for every language."""
    if lang is not None:
        _lang(lang)
    html = path.read_text(encoding="utf-8")
    if html.count(LANG_SLOT) != 1:
        raise ValueError("serve.html must carry exactly one " + LANG_SLOT)
    html = html.replace(LANG_SLOT, f'data-ui-lang="{lang or ""}"')
    scripts = " ".join(_hash(b) for b in re.findall(r"<script>(.*?)</script>", html, re.S)) or "'none'"
    styles = " ".join(_hash(b) for b in re.findall(r"<style>(.*?)</style>", html, re.S)) or "'none'"
    csp = (f"default-src 'none'; script-src {scripts}; style-src {styles}; connect-src 'self'; img-src 'none'; "
           "font-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return html.encode("utf-8"), csp


API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


class MindServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # never share a port another listener holds

    def __init__(self, cfg, port=DEFAULT_PORT, confirm=None, inbox=None, state_dir=None, embedder=_DEFAULT, lang=None):
        self.page, self.csp = load_page(lang=lang)  # before binding: a bad lang never holds a port
        super().__init__(("127.0.0.1", port), Handler)
        self.cfg, self.confirm, self.state_dir = cfg, confirm, state_dir
        self.inbox = inbox or mcapture.inbox_for(cfg)
        if embedder is _DEFAULT:
            import mindex
            embedder = mindex.embedder_from_config()
        self.embedder = embedder
        self.token = secrets.token_urlsafe(32)
        self.port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def url(self):
        return f"http://127.0.0.1:{self.port}/#t={self.token}"

    # the dialog stubs for tests, adapted to each mcapture function's own confirm signature
    def batch_confirm(self):
        return self.confirm

    def one_confirm(self, verb):
        if not self.confirm:
            return None
        return lambda info: self.confirm([{"id": info.get("name", ""), "claim": info.get("diff") or info.get("description", "")}], verb)

    def undo_confirm(self):  # B26: one stub call for the Undo of one change or a group
        if not self.confirm:
            return None
        return lambda info: self.confirm([{"id": p, "claim": info["text"]} for p in info["paths"]], "undo_change")

    def group_confirm(self):  # B24: one stub call for the whole group
        if not self.confirm:
            return None
        return lambda info: self.confirm([{"id": p, "claim": info["text"]} for p in info["paths"]], "approve_group")


def make_server(cfg, port=DEFAULT_PORT, **kw):
    """The asked port, or any free one when it is busy."""
    try:
        return MindServer(cfg, port, **kw)
    except OSError:
        return MindServer(cfg, 0, **kw)


# ------------------------------------------------------------------ helpers

def note_id(path):
    return "n" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:16]


def _note(srv, nid):
    """Resolve a server-issued id to a memory note under cfg.projects/*/memory/, or NotFound."""
    if not isinstance(nid, str) or not NOTE_ID.fullmatch(nid):
        raise NotFound("no such note")
    for f in mind.memory_files(srv.cfg):
        if note_id(f) == nid and mcapture.is_memory_note(srv.cfg, f):
            return f
    raise NotFound("no such note")


def _id_if_note(srv, path):
    return _id_if_memory(srv.cfg, path)


def _id_if_memory(cfg, path):
    p = Path(str(path or ""))
    return note_id(p) if path and mcapture.is_memory_note(cfg, p) and p.exists() else None


def _project(cfg, f):
    return mcapture._project_of(cfg, f)


def _unq(s):
    return str(s or "").strip().strip("'\"")


def _db(srv):
    import mindex
    return closing(mindex.default_db(srv.cfg))


def _ids(v):
    if not isinstance(v, list) or not all(isinstance(x, (str, int)) and not isinstance(x, bool) for x in v):
        raise ValueError("ids must be a list of candidate ids")
    return [str(x) for x in v]


def _str(b, key, n=200):
    v = b.get(key)
    if not isinstance(v, str) or not v or len(v) > n:
        raise ValueError(f"'{key}' must be a short string")
    return v


def _age_days(created):
    try:
        return max(0, int((time.time() - time.mktime(time.strptime(created, "%Y-%m-%d %H:%M"))) // 86400))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ 1. inbox

def api_inbox(srv, q):
    items = []
    for i in srv.inbox.pending():
        ev = i.get("evidence") or {}
        para, problem = mcapture.evidence_view(i)  # the paragraph the Save dialog will show (read-only)
        tgt = i.get("target")
        items.append({"id": i["id"], "op": i.get("op"), "type": i.get("type"), "scope": i.get("scope", "global"),
                      "scope_guess": i.get("scope_guess"), "claim": i.get("claim", ""), "claim_original": i.get("claim_original"),
                      "quote": str(ev.get("quote", "")), "paragraph": para, "evidence_problem": problem, "line": ev.get("line"), "message": str(i.get("message", "")),
                      "created": i.get("created"), "age_days": _age_days(i.get("created")),
                      "session": str(i.get("session", ""))[:8],
                      "target": {"name": Path(str(tgt)).stem, "id": _id_if_note(srv, tgt)} if tgt else None})
    return {"items": items, "projects": ["global"] + mind.projects(srv.cfg), "max_batch": mcapture.BATCH_MAX}


def _saved(srv, res):
    return [{"cid": s["id"], "id": _id_if_note(srv, s["path"]), "name": Path(s["path"]).stem} for s in res.get("saved", [])]


def api_accept(srv, b):
    edits = b.get("edits")
    edits = {} if edits is None else edits
    if not isinstance(edits, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in edits.items()):
        raise ValueError("edits must map a candidate id to the edited claim")
    res = mcapture.accept_batch(srv.cfg, srv.inbox, _ids(b.get("ids")), edits=edits, confirm=srv.batch_confirm(),
                                state_dir=srv.state_dir)
    return {"decision": res["decision"], "saved": _saved(srv, res), "skipped": res.get("skipped", [])}


def api_reject(srv, b):
    return mcapture.reject_batch(srv.cfg, srv.inbox, _ids(b.get("ids")), confirm=srv.batch_confirm(), state_dir=srv.state_dir)


def api_scope(srv, b):
    cid = _str(b, "id", 8)
    if not cid.isdigit():
        raise ValueError("bad candidate id")
    return {"id": cid, "scope": mcapture.set_scope(srv.cfg, cid, _str(b, "scope", 80), inbox=srv.inbox)}


def api_decisions(srv, q):
    out = []
    for d in mcapture.decisions(srv.state_dir)[:40]:
        if d.get("what") not in ("accept", "reject", "undo"):
            continue
        out.append({"id": d["id"], "what": d["what"], "ts": d.get("ts"), "undone": d["undone"], "undoable": d["undoable"],
                    "items": [{"cid": x.get("cid"), "claim": x.get("claim", ""), "kind": x.get("kind"),
                               "result": x.get("result"), "name": mstate.held_name(x["path"]) if x.get("path") else None}
                              for x in d.get("items", [])]})
    return {"items": out, "undo_days": mcapture.UNDO_DAYS}


def api_undo(srv, b):
    with _db(srv) as db:
        res = mcapture.undo(srv.cfg, srv.inbox, _str(b, "decision", 40), confirm=srv.batch_confirm(), db=db,
                            state_dir=srv.state_dir)
    return {"decision": res["decision"], "undone": [{k: x.get(k) for k in ("cid", "kind", "result")} for x in res["undone"]]}


# ------------------------------------------------------------------ 2. memories

def api_memories(srv, q):
    cfg, muted, notes = srv.cfg, mstate.muted(srv.state_dir), []
    approval = mapproved.View(cfg, srv.state_dir)
    import moffload
    offload, run = moffload.load(cfg), time.perf_counter() + 3600  # one listing per folder per request (B12)
    for f in mind.memory_files(cfg):
        try:
            text = f.read_text(errors="replace", encoding="utf-8")
        except OSError:
            continue
        fm = mind.frontmatter_all(text)
        notes.append({"id": note_id(f), "name": _unq(fm.get("name")) or f.stem, "file": f.name, "type": mind.note_type(fm),
                      "project": _project(cfg, f), "description": _unq(fm.get("description")),
                      "verified": _unq(fm.get("metadata.verified")), "created": _unq(fm.get("metadata.created")),
                      "source": _unq(fm.get("metadata.source")), "missing": mind.missing_cited(  # B12: B11's cited-path rule, offload-aware
                          cfg, f, text, mind.note_project(cfg, f, text), limit=5,
                          deadline=run, offload=offload), "muted": str(f) in muted,
                      "waiting": approval.waiting(f)})
    return {"notes": notes, "projects": sorted({n["project"] for n in notes}, key=lambda p: (p != "global", p.lower())),
            "types": sorted({n["type"] for n in notes if n["type"]})}


def search_ids(cfg, term, embedder, db=None):
    """(mode, ids) for a search box: "meaning" via mindex.recall when the embedder answers (not degraded, a cosine
    score), else "text" (every word of the term in the note); "all" with no ids for an empty term. The term's
    whitespace runs are one space, cut at 300 characters. `db` is opened (and closed) here when None. Shared by the
    review page and `mind app search`."""
    import mindex
    term = " ".join(str(term or "").split())[:300]
    if not term:
        return "all", []
    if embedder is not None:
        diag = {}
        try:
            with (closing(mindex.default_db(cfg)) if db is None else nullcontext(db)) as d:
                hits = mindex.recall(cfg, term, k=15, db=d, embedder=embedder, diag=diag)
            if not diag.get("degraded") and any(h.get("cos") is not None for h in hits):
                return "meaning", [i for i in (_id_if_memory(cfg, h["path"]) for h in hits) if i]
        except Exception:
            pass  # fall back to the text filter below
    words = mindex.norm_text(term).casefold().split()
    ids = []
    for f in mind.memory_files(cfg):
        try:
            hay = mindex.norm_text(f.read_text(errors="replace", encoding="utf-8")).casefold()
        except OSError:
            continue
        if all(w in hay for w in words):
            ids.append(note_id(f))
    return "text", ids


def api_search(srv, q):
    mode, ids = search_ids(srv.cfg, (q.get("q") or [""])[0], srv.embedder)
    return {"mode": mode, "ids": ids}


def api_body(srv, q):
    f = _note(srv, (q.get("id") or [""])[0])
    text = f.read_text(errors="replace", encoding="utf-8")
    where = str(f.relative_to(srv.cfg.projects)) if f.is_relative_to(srv.cfg.projects) else str(f)
    return {"id": note_id(f), "text": text, "sha": mcapture.sha(text), "where": where,
            "symlink": f.is_symlink()}


def api_edit(srv, b):
    f = _note(srv, b.get("id"))
    text = b.get("text")
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    out = mcapture.edit_note(srv.cfg, f, text, _str(b, "base", 64), confirm=srv.one_confirm("edit"), state_dir=srv.state_dir)
    return {"id": note_id(f), "sha": out["sha"], "changed": out["changed"]}


# B24 review round 2: /api/waiting sizes at most SIZE_MAX notes for a group (each one runs approve_row); the rest are
# marked alone "too_many", so a flood of waiting notes cannot make one page load do unbounded work
SIZE_MAX = 200


def api_waiting(srv, q):
    """Notes written outside keepsake that wait for the owner's approval (B6c): full text, and for a changed note a
    diff against the last approved copy when the private backup git has it. Read-only. B24: per note what it adds to
    a group dialog (`group`, built by the dialog's own approve_row, an upper bound) or why it must be approved on its
    own (`alone`), and the group cap (`group_max`). Only the first SIZE_MAX notes are sized; the rest are alone
    ("too_many")."""
    import difflib
    cfg = srv.cfg
    v = mapproved.View(cfg, srv.state_dir)
    items, sized = [], 0
    for x in mapproved.waiting_list(cfg, view=v):
        f = Path(x["path"])
        try:
            data = mstate.read_bytes(f)  # never blocks on a FIFO
        except OSError:
            continue
        text = data.decode("utf-8", "replace")
        diff = old = None
        if x["kind"] == "changed":
            old = mapproved.previous_text(cfg, f, v.ledger.notes.get(mapproved.key(f)), state_dir=srv.state_dir)
            if old is not None:
                rows = list(difflib.unified_diff(old.splitlines(), text.splitlines(), "approved", "now", n=1, lineterm=""))
                diff = "\n".join(rows[2:202]) + ("\n…" if len(rows) > 202 else "")
        fm = mind.frontmatter_all(text)
        item = {"id": note_id(f), "n": x["n"], "name": f.stem, "title": _unq(fm.get("name")) or f.stem,
                "project": _project(cfg, f), "kind": x["kind"], "text": text, "sha": mapproved.digest(data),
                "diff": diff, "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(x["mtime"]))}
        if sized >= SIZE_MAX:
            item["alone"] = "too_many"
        else:
            sized += 1
            try:  # sized as the last of a full group (the longest boundary line): an upper bound
                row = mcapture.approve_row(cfg, f, data, x["kind"], x["n"], mcapture.BATCH_MAX, mcapture.BATCH_MAX, old)
                item["group"] = mcapture.group_size(row)
            except mcapture.NotGroupable as err:
                item["alone"] = err.reason
        items.append(item)
    return {"items": items, "ledger": v.ledger.status, "hold": v.hold, "group_max": mcapture.group_limits()}


def api_approve(srv, b):
    f = _note(srv, b.get("id"))
    p = mcapture.approve(srv.cfg, f, confirm=srv.one_confirm("approve"), base=_str(b, "base", 64),
                         state_dir=srv.state_dir, lock_timeout=1)
    return {"id": note_id(p), "name": p.stem}


def api_approve_batch(srv, b):
    """B24: approve up to 10 waiting notes after ONE scrolling dialog; body {"items": [{"id", "base"}, ...]}."""
    items = b.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= mcapture.BATCH_MAX:
        raise ValueError(f"'items' must list 1 to {mcapture.BATCH_MAX} notes")
    if not all(isinstance(x, dict) for x in items):
        raise ValueError("each item must be an object with 'id' and 'base'")
    bases = [_str(x, "base", 64) for x in items]
    paths = [_note(srv, x.get("id")) for x in items]
    done = mcapture.approve_batch(srv.cfg, paths, bases=bases, confirm=srv.group_confirm(), state_dir=srv.state_dir,
                                  lock_timeout=1)
    return {"approved": [{"id": note_id(p), "name": p.stem} for p in done]}


CHANGE_ID = re.compile(r"c-[0-9a-f]{8}")
CHANGE_DAYS = 7


def _change_diff(cfg, f, c, state_dir):
    """The change itself: the earlier version against the version the policy accepted (both from the sha-verified
    copy store, the earlier one else from the backup git). None when either is gone."""
    import difflib
    new = mapproved.get_copy(c["sha"], state_dir)
    old = mapproved.get_copy(c["prev"], state_dir) if c.get("prev") else None
    if old is None and c.get("prev"):
        old = mapproved.previous_bytes(cfg, f, c["prev"])
    if new is None or old is None:
        return None
    rows = list(difflib.unified_diff(old.decode("utf-8", "replace").splitlines(),
                                     new.decode("utf-8", "replace").splitlines(), "before", "after", n=1, lineterm=""))
    return "\n".join(rows[2:202]) + ("\n…" if len(rows) > 202 else "")


def api_changes(srv, q):
    """B26: the fact/link notes the approval policy let go live in the last CHANGE_DAYS days, one row per note
    (mapproved.changes_rows), with the change's diff, the note's text and the sha its Undo must match. Records first
    (record_policy), so a note written a moment ago is listed."""
    cfg = srv.cfg
    try:
        mapproved.record_policy(cfg, srv.state_dir)
    except Exception as err:
        mstate.log_error("approval record", err, srv.state_dir)
    led = mapproved.load(srv.state_dir)
    files = {mapproved.key(f): f for f in mind.memory_files(cfg)}
    items = []
    for c in mapproved.changes_rows(cfg, CHANGE_DAYS, ledger=led):
        f = files.get(c["path"])  # review R1 M3: only a current memory note is read, never a path from the ledger
        data = None
        if f is not None and mcapture.is_memory_note(cfg, f) and not f.is_symlink():
            try:
                data = mstate.read_bytes(f)
            except OSError:
                data = None
        text = data.decode("utf-8", "replace") if data is not None else ""
        fm = mind.frontmatter_all(text)
        name = f.stem if f is not None else mstate.held_name(c["path"])
        f = f if f is not None else Path(c["path"])
        items.append({"id": c["id"], "n": c["n"], "note": note_id(f), "name": name,
                      "title": _unq(fm.get("name")) or f.stem, "project": _project(cfg, f), "kind": c["kind"],
                      "type": c["type"], "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(c["ts"])),
                      "sha": c["sha"], "undone": c.get("undone") is not None,
                      "changed_again": data is None or mapproved.digest(data) != c["sha"],
                      "diff": _change_diff(cfg, f, c, srv.state_dir) if c["kind"] == "changed" and data is not None
                      else None, "text": text})
    return {"items": items, "days": CHANGE_DAYS, "ledger": led.status,
            "policy": mapproved.policy_name(led.wait_for()) if led.status in ("ok", "fallback") else None}


def api_changes_undo(srv, b):
    """B26: undo 1 to 10 changes after ONE short dialog; body {"items": [{"id": "c-…", "base": sha256}, ...]}."""
    items = b.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= mcapture.BATCH_MAX:
        raise ValueError(f"'items' must list 1 to {mcapture.BATCH_MAX} changes")
    if not all(isinstance(x, dict) for x in items):
        raise ValueError("each item must be an object with 'id' and 'base'")
    pairs = []
    for x in items:
        cid, base = _str(x, "id", 12), _str(x, "base", 64)
        if not CHANGE_ID.fullmatch(cid) or not re.fullmatch(r"[0-9a-f]{64}", base):
            raise ValueError("bad change id or base")
        pairs.append((cid, base))
    done = mcapture.undo_changes(srv.cfg, pairs, confirm=srv.undo_confirm(), state_dir=srv.state_dir, lock_timeout=1)
    return {"undone": [{"name": p.stem} for p in done]}


def api_mute(srv, b):
    f = _note(srv, b.get("id"))
    if not isinstance(b.get("muted"), bool):
        raise ValueError("'muted' must be true or false")
    if b["muted"]:
        mstate.mute(srv.cfg, str(f), state_dir=srv.state_dir)
    else:  # exactly this note (CLI unmute also matches same-named notes in other projects)
        mstate._write_json(mstate.root(srv.state_dir) / "muted.json", sorted(mstate.muted(srv.state_dir) - {str(f)}))
    return {"id": note_id(f), "muted": b["muted"]}


def api_forget(srv, b):
    f = _note(srv, b.get("id"))
    with _db(srv) as db:
        t = mcapture.forget(srv.cfg, f, confirm=srv.one_confirm("forget"), db=db, state_dir=srv.state_dir)
    return {"trash": t["id"]}


def api_trash(srv, q):
    items = []
    for t in mcapture.list_trash(srv.cfg, srv.state_dir):
        p = Path(str(t.get("path", "")))
        days = int((time.time() - float(t.get("deleted_ts", 0))) // 86400)
        items.append({"id": t["id"], "name": _unq(t.get("name")) or p.stem, "description": _unq(t.get("description")),
                      "deleted": t.get("deleted"), "days_left": max(0, mcapture.TRASH_DAYS - days),
                      "project": _trash_project(srv, t, p)})
    return {"items": items}


def _trash_project(srv, t, p):
    """A trashed note's project: its folder, or (B21) the `metadata.project` of the trashed copy when it lay in a
    shared autoMemoryDirectory."""
    if p.parent != srv.cfg.global_memory:
        return mind.project_name(p.parent.parent.name, srv.cfg.home_slug, srv.cfg.roots)
    try:
        text = (mcapture._trash(srv.state_dir) / f"{t['id']}.md").read_text(encoding="utf-8", errors="replace")
    except (OSError, KeyError):
        return "global"
    return mind.shared_project(srv.cfg, p, text) or "global"


def api_restore(srv, b):
    tid = _str(b, "id", 40)
    if not mcapture.TRASH_ID.fullmatch(tid):
        raise ValueError("bad trash id")
    p = mcapture.restore(srv.cfg, tid, confirm=srv.one_confirm("restore"), state_dir=srv.state_dir)
    return {"id": note_id(p), "name": p.stem}


# ------------------------------------------------------------------ 3. activity

HOOK_AR = {"recall": "رسالتك", "subagent-start": "بداية وكيل فرعي", "agent-prompt": "مهمة وكيل فرعي",
           "agent-rules": "قواعد لمهمة وكيل فرعي", "offload": "ملفات على هارد تاني",
           "tools": "أدواتك اللي وافقت عليها"}  # B23 M2: the tools receipt (B13) had no label
HOOK_EN = {"recall": "Your message", "subagent-start": "Subagent start", "agent-prompt": "Subagent task",
           "agent-rules": "Rules for a subagent task", "offload": "Files on another drive",
           "tools": "Your approved tools"}
# The activity explanations, one table per language. In Arabic every {x} value is wrapped in Unicode isolates (Latin
# inside Arabic); English needs none. "sep" joins the why and the where of one note.
TEXT = {
    "ar": {"sep": "، ", "rule_all": "قاعدة ثابتة من قواعدك، وكل وكيل فرعي بياخدها.",
           "held": "مستنية موافقتك؛ اسمها بس اللي اتقال، من غير نصها.",
           "offload": "ملف رسالتك بتذكره واتنقل من الجهاز ده (سجل الملفات المنقولة)، و{cmd} بيقولك التفاصيل.",
           "offload_copy": "ملف رسالتك بتذكره وليه نسخة احتياطية على هارد تاني (الأصلي لسه هنا)، و{cmd} بيقولك التفاصيل.",
           "rule_cos": "قاعدة ثابتة اتبعتت كاملة للوكيل لأنها قريبة من مهمته بالمعنى ({cos}).",
           "rule_kw": "قاعدة ثابتة اتبعتت كاملة للوكيل لأنها قريبة من مهمته بالكلمات.",
           "rule_none": "قاعدة ثابتة اتبعتت مع كل القواعد التانية، لأن البحث بالمعنى ماكانش شغال.",
           "cos_gate": "اتطابقت بالمعنى {cos} والعادي بتاعها {gate}", "z": "، وباينة عن باقي الملاحظات ({z})",
           "cos_new": "اتطابقت بالمعنى {cos} (ملاحظة جديدة، فاتقارنت بكل الملاحظات)",
           "kw_gate": "اتطابقت بالكلمات {bm25} والحد بتاعها {gate}",
           "kw_degraded": "اتطابقت بالكلمات بس (البحث بالمعنى ماكانش شغال)",
           "kw_setup": "اتطابقت بالكلمات (الاسترجاع بالكلمات بس)",
           "global": "وهي ملاحظة عامة", "same": "وهي من نفس المشروع", "other": "وهي من مشروع {proj}",
           "other_bar": "، فكان لازم تعدّي حد أعلى",
           "what_capture": "الحفظ بس (التذكير شغال)", "what_all": "الذاكرة", "who_all": "في كل حتة",
           "who_project": "في مشروع {v}", "who_session": "في جلسة {v}", "until_resume": "لحد ما ترجّعها",
           "until": "لحد {t}", "pause": "{what} واقفة {who} {until}"},
    "en": {"sep": "; ", "rule_all": "A standing rule; every subagent gets it.",
           "held": "Waits for approval; only its name was shown.",
           "offload": "A file the prompt names that was moved off this computer (offload registry); {cmd} gives details.",
           "offload_copy": "A file the prompt names that has a backup copy on another drive (the original is still here) "
                           "(offload registry); {cmd} gives details.",
           "rule_cos": "A standing rule, sent in full to the subagent because it is close in meaning to its task ({cos}).",
           "rule_kw": "A standing rule, sent in full to the subagent because it shares keywords with its task.",
           "rule_none": "A standing rule, sent with all the others because meaning search was not available.",
           "cos_gate": "Matched by meaning {cos} (its usual bar is {gate})", "z": ", and stands out from the other notes ({z})",
           "cos_new": "Matched by meaning {cos} (a new note, so it was compared with all notes)",
           "kw_gate": "Matched by keywords {bm25} (its bar is {gate})",
           "kw_degraded": "Matched by keywords only (meaning search was not available)",
           "kw_setup": "Matched by keywords (keyword-only recall)",
           "global": "it is a global note", "same": "it is from this project", "other": "it is from project {proj}",
           "other_bar": ", so it had to clear a higher bar",
           "what_capture": "Capturing new memories (recall still works)", "what_all": "Memory", "who_all": "everywhere",
           "who_project": "in project {v}", "who_session": "in session {v}", "until_resume": "until you resume it",
           "until": "until {t}", "pause": "{what} is paused {who} {until}"},
}


def _lang(lang):
    if lang not in LANGS:
        raise ValueError("lang must be en or ar")
    return lang


def _iso(s):
    return f"{FSI}{s}{PDI}"


def _say(lang, key, **vals):
    """TEXT[lang][key] with its {x} filled; in Arabic each value is isolated."""
    wrap = _iso if lang == "ar" else str
    return TEXT[lang][key].format(**{k: wrap(v) for k, v in vals.items()})


def hook_name(hook, lang="en"):
    return (HOOK_AR if _lang(lang) == "ar" else HOOK_EN).get(hook, hook)


def _tool_name(path):
    """A tools receipt's name as the page has always shown it ("tool:<name>"), or "a tool" when the name breaks the
    tools registry's name rule (B19 R1 M3)."""
    return Path(str(path or "")).stem if mstate.tool_shown(path) != "a tool" else "a tool"


def explain(rec, lang="en"):
    """mstate.explain for the page, in plain English or plain Egyptian Arabic: [{name, text}] per note of one receipt."""
    lang = _lang(lang)
    say = lambda key, **v: _say(lang, key, **v)
    out = []
    for n in rec.get("notes", []):
        name = (_tool_name(n.get("path")) if rec.get("hook") == "tools"  # B19: a tool keeps its own name (R1 M3: if valid)
                else mstate.held_name(n.get("path")))  # a plain, harmless stem, else "a note"
        if rec.get("hook") == "offload":  # B16: the path is "offload:<original>", not a note
            out.append({"name": mstate.offload_shown(n.get("path")),
                        "text": say("offload_copy" if n.get("copy") else "offload", cmd="`mind offload where`")})
            continue
        if n.get("held"):  # B18: a pointer line named it (sanitised, as the pointer did); its text stayed out
            out.append({"name": mstate.held_name(n.get("path")), "text": say("held")})
            continue
        if rec.get("hook") == "subagent-start":
            out.append({"name": name, "text": say("rule_all")})
            continue
        if rec.get("hook") == "agent-rules":  # mirrors mstate.explain
            cos = n.get("cos")
            if isinstance(cos, (int, float)):
                text = say("rule_cos", cos=f"{cos:.2f}")
            elif n.get("bm25") is not None:
                text = say("rule_kw")
            else:
                text = say("rule_none")
            out.append({"name": name, "text": text})
            continue
        cos, gate, z = n.get("cos"), n.get("gate"), n.get("z")
        if cos is not None and gate is not None:
            why = say("cos_gate", cos=f"{cos:.2f}", gate=f"{gate:.2f}")
            if z is not None:
                why += say("z", z=f"z {z:.1f}")
        elif cos is not None:
            why = say("cos_new", cos=f"{cos:.2f}")
        elif n.get("bm25") is not None and gate is not None:  # the keyword-only gate (B5)
            why = say("kw_gate", bm25=f"bm25 {n['bm25']:.1f}", gate=f"{gate:.1f}")
            if z is not None:
                why += say("z", z=f"z {z:.1f}")
        elif rec.get("keyword_only"):  # a degraded run (Ollama down / no vectors yet)
            why = say("kw_degraded")
        else:  # keyword-only recall is the setup (no embedding model)
            why = say("kw_setup")
        proj = n.get("project")
        if not proj or str(proj).startswith("-"):
            where = say("global")
        elif rec.get("cwd_project") and mstate._same(proj, rec["cwd_project"]):
            where = say("same")
        else:
            where = say("other", proj=proj) + (say("other_bar") if rec.get("cwd_project") else "")
        out.append({"name": name, "text": f"{why}{TEXT[lang]['sep']}{where}."})
    return out


def explain_ar(rec):
    return explain(rec, "ar")


def describe_pause(p, lang="en"):
    lang = _lang(lang)
    say = lambda key, **v: _say(lang, key, **v)
    what = say("what_capture") if p.get("capture_only") else say("what_all")
    scope = p.get("scope")
    who = (say("who_all") if scope == "all" else say("who_project", v=p.get("value")) if scope == "project"
           else say("who_session", v=str(p.get("value"))[:8]) if scope == "session" else "")
    until = (say("until_resume") if p.get("until") is None
             else say("until", t=time.strftime("%Y-%m-%d %H:%M", time.localtime(p["until"]))))
    return TEXT[lang]["pause"].format(what=what, who=who, until=until)


def describe_pause_ar(p):
    return describe_pause(p, "ar")


def _query_lang(q):
    """The optional `lang` query value: en (the default) or ar; anything else is a 400."""
    v = q.get("lang") or []
    if len(v) > 1:
        raise ValueError("lang must be given once")
    return _lang(v[0]) if v else "en"


def api_activity(srv, q):
    lang = _query_lang(q)
    sd = srv.state_dir
    receipts = []
    for r in reversed(mstate.injections(days=7, state_dir=sd)[-80:]):
        receipts.append({"id": r.get("id"), "ts": r.get("ts"), "session": str(r.get("session") or "")[:8], "hook": r.get("hook"),
                         "hook_ar": HOOK_AR.get(r.get("hook"), r.get("hook")), "hook_name": hook_name(r.get("hook"), lang),
                         "tokens": r.get("approx_tokens", 0),
                         "keyword_only": bool(r.get("keyword_only")), "cwd_project": r.get("cwd_project"),
                         "notes": [{"name": mstate.offload_shown(n.get("path"), srv.cfg) if r.get("hook") == "offload"
                                    else mstate.held_name(n.get("path")) if n.get("held")
                                    else _tool_name(n.get("path")) if r.get("hook") == "tools"
                                    else mstate.held_name(n.get("path")), "id": _id_if_note(srv, n.get("path")),
                                    "project": n.get("project"), "cos": n.get("cos"), "gate": n.get("gate"), "z": n.get("z")}
                                   for n in r.get("notes", [])],
                         "why": explain(r, lang)})
    st = mstate.stats(7, sd)
    h = mstate.health_summary(sd)
    return {"receipts": receipts,
            "stats": {"today": st["today"], "sessions": len(st["sessions"]), "main": sum(s["main"] for s in st["sessions"]),
                      "sub": sum(s["sub"] for s in st["sessions"]), "top": [[mstate.held_name(p), n] for p, n in st["top"]]},
            "health": {"ok": not (h["degraded"] or h["errors"] or h["hooks_err"]),
                       "keyword_only": sum(n for m, n in h["degraded"].items() if "keyword-only" in m),
                       "errors": len(h["errors"]) + (1 if h["hooks_err"] else 0), "line": mstate.health_line(sd)},
            "pauses": [{"text": describe_pause(p, lang), "scope": p.get("scope"), "until": p.get("until"),
                        "capture_only": bool(p.get("capture_only"))} for p in mstate.active_pauses(sd)],
            "muted": len(mstate.muted(sd)), "pending": len(srv.inbox.pending())}


def api_pause(srv, b):
    dur = b.get("for")
    lang = _lang(b.get("lang", "en"))
    if dur is not None and not isinstance(dur, str):
        raise ValueError("'for' must be a duration like 1h")
    seconds = mstate.parse_duration(dur) if dur else None
    if seconds is not None and not 0 < seconds <= 30 * 86400:
        raise ValueError("a pause lasts between 1 minute and 30 days")
    p = mstate.pause("all", None, seconds, bool(b.get("capture_only")), state_dir=srv.state_dir)
    return {"text": describe_pause(p, lang)}


def api_resume(srv, b):
    return {"resumed": mstate.resume(state_dir=srv.state_dir)}


GET_ROUTES = {"/api/inbox": api_inbox, "/api/decisions": api_decisions, "/api/memories": api_memories,
              "/api/memories/search": api_search, "/api/memories/body": api_body, "/api/trash": api_trash,
              "/api/activity": api_activity, "/api/waiting": api_waiting, "/api/changes": api_changes}
POST_ROUTES = {"/api/inbox/accept": api_accept, "/api/inbox/reject": api_reject, "/api/inbox/scope": api_scope,
               "/api/undo": api_undo, "/api/memories/edit": api_edit, "/api/memories/mute": api_mute,
               "/api/memories/forget": api_forget, "/api/trash/restore": api_restore, "/api/pause": api_pause,
               "/api/resume": api_resume, "/api/memories/approve": api_approve,
               "/api/memories/approve-batch": api_approve_batch, "/api/changes/undo": api_changes_undo}


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "mind"
    sys_version = ""
    timeout = 30  # seconds a client may sit on a socket read/write; a slow or idle client cannot hold a thread forever

    def log_message(self, *args):
        pass  # nothing about requests is logged

    def _send(self, code, body, ctype, csp=API_CSP):
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("Content-Security-Policy", csp), ("Referrer-Policy", "no-referrer"),
                     ("X-Frame-Options", "DENY"), ("Cross-Origin-Opener-Policy", "same-origin"),
                     ("Cross-Origin-Resource-Policy", "same-origin")):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _host_ok(self):
        hosts = self.headers.get_all("Host") or []
        return len(hosts) == 1 and hosts[0] in self.server.hosts

    def _origin_ok(self):
        origin = self.headers.get_all("Origin") or []
        if len(origin) > 1 or (origin and origin[0] != "http://" + self.headers.get("Host", "")):
            return False
        site = self.headers.get("Sec-Fetch-Site")
        return site is None or site in ("same-origin", "none")

    def _token_ok(self):
        return hmac.compare_digest(self.headers.get("X-Mind-Token", "").encode("utf-8"), self.server.token.encode("utf-8"))

    def _gate(self, path, routes, other):
        """Common checks; returns the handler or None after answering."""
        if not self._host_ok():
            self._json(403, {"error": "bad Host"}); return None
        if path not in routes:
            self._json(405 if path in other else 404, {"error": "not here"}); return None
        if not self._origin_ok() or not self._token_ok():
            self._json(403, {"error": "forbidden: open the link `mind serve` printed"}); return None
        return routes[path]

    def _run(self, fn, arg):
        try:
            self._json(200, fn(self.server, arg))
        except mcapture.NeedsUser as err:
            self._json(409, {"error": str(err), "cancelled": True})
        except mcapture.EvidenceRefused as err:
            self._json(400, {"error": str(err)[:500], "evidence_refused": True})
        except mcapture.NotGroupable as err:  # B24: this note must be approved on its own
            self._json(400, {"error": str(err)[:500], "alone": err.reason})
        except mcapture.DialogTooLong as err:
            self._json(400, {"error": str(err)[:500], "too_long": err.kind})
        except mcapture.NoteChanged as err:  # the page keeps the typed text and reloads the note's base
            self._json(409, {"error": str(err), "stale": True})
        except mcapture.ScopeUnknown as err:
            self._json(409, {"error": str(err), "scope_unknown": True})
        except mcapture.Busy as err:
            self._json(409, {"error": str(err), "busy": True})
        except mversion.Refused as err:  # a newer inbox: read-only until mind is upgraded
            self._json(409, {"error": str(err)[:500]})
        except NotFound as err:
            self._json(404, {"error": str(err)})
        except (ValueError, SystemExit, KeyError, TypeError) as err:
            self._json(400, {"error": str(err)[:500]})
        except Exception as err:
            mstate.log_error("serve", err, self.server.state_dir)
            self._json(500, {"error": type(err).__name__})

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in ("/", "/index.html"):
            if not self._host_ok():
                return self._json(403, {"error": "bad Host"})
            return self._send(200, self.server.page, "text/html; charset=utf-8", self.server.csp)
        if path == "/favicon.ico" and self._host_ok():
            return self._send(204, b"", "image/x-icon")
        if not path.startswith("/api/"):
            return self._json(404 if self._host_ok() else 403, {"error": "not here"})
        fn = self._gate(path, GET_ROUTES, POST_ROUTES)
        if fn:
            self._run(lambda srv, _: fn(srv, parse_qs(query, max_num_fields=10)), None)

    def do_POST(self):
        path = self.path.partition("?")[0]
        fn = self._gate(path, POST_ROUTES, GET_ROUTES)
        if not fn:
            return
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self._json(415, {"error": "Content-Type must be application/json"})
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._json(411, {"error": "Content-Length required"})
        if n < 0 or n > MAX_BODY:
            if 0 < n <= 4 * MAX_BODY:
                self.rfile.read(n)  # drain, so the client reads our answer instead of a reset
            return self._json(413, {"error": "body too large"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"error": "body must be JSON"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "body must be a JSON object"})
        self._run(fn, body)

    def _no(self):
        self._json(405 if self._host_ok() else 403, {"error": "method not allowed"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _no


def main(cfg, port, open_browser, lang=None):
    srv = make_server(cfg, port, lang=server_lang(lang))
    url = srv.url()
    import mplatform
    here = "this Mac" if mplatform.system() == "darwin" else "this computer"  # B19
    print(f"mind review page: {url}\n(only {here} can open it; the link works until you stop the server with Ctrl+C)")
    sys.stdout.flush()
    if open_browser:
        import mplatform
        mplatform.open_url(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
