"""mversion: data versions for mind's stores (index.db, inbox.json, state/, offload.json) and forward-only migrations. Stdlib only.

Each store carries a schema version: index.db a `meta('schema_version')` row, inbox.json `{"schema_version": N, "items": [...]}`
(a bare list is v0), state/ one marker file `schema.json`. A store with no version is v0. `migrate()` runs the steps
from the store's version up to CURRENT, after a backup under `<state>/backups/<store>-v<from>-<YYYYmmdd-HHMMSS>Z[-n].<ext>`
(UTC, so clock/DST changes keep the order; no colons: Windows-safe), keeping the 3 newest per store. A failed step leaves the store unchanged and the backup in
place. A store NEWER than this code is never written: readers keep working, writers raise `Refused`.
"""
import json, os, re, shutil, sqlite3, tempfile, time, urllib.parse
from pathlib import Path

CURRENT = {"index": 1, "inbox": 1, "state": 1, "approved": 2, "offload": 1, "tools": 1, "graph": 2}  # graph 2: edges.lazy (B25)
STORES = ("index", "inbox", "state", "approved", "offload", "tools", "graph")  # approved: after state (it lives in state/); tools: B13
# graph (B25): one derived cache per project in <data dir>/graphs/; never migrated: an older one is dropped and rebuilt
# by mgraph, a newer one is read but not written. Listed for status and doctor only (not in _paths / migrate).
KEEP_BACKUPS = 3
MARKER = "schema.json"
_BACKUP_RE = re.compile(r"^(index|inbox|state|approved|offload|tools)-v(\d+|x)-(\d{8}-\d{6})Z?(?:-(\d+))?(?:\.\w+)?$")  # vx: not JSON
TMP_MAX_AGE = 3600  # a .tmp-* left in backups/ by a hard kill is removed after this many seconds


class Refused(RuntimeError):
    """A write to a store this code does not understand (newer version, or an unreadable version marker)."""


class Unreadable(ValueError):
    """The store's version marker is not a version number."""


def _int_version(v):
    if isinstance(v, bool):
        raise Unreadable(f"schema_version {v!r} is not a number")
    if isinstance(v, int) and v >= 0:
        return v
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    raise Unreadable(f"schema_version {v!r} is not a number")


def _state_root(state_dir=None):
    import mstate
    return mstate.root(state_dir)


def _backups_dir(state_dir=None):
    d = _state_root(state_dir) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _refused_msg(store, path, v):
    return (f"{store} ({path}) is data version {v}, newer than this mind understands (v{CURRENT[store]}); "
            f"not written. Upgrade mind, or restore a backup from {_state_root() / 'backups'}")


# ------------------------------------------------------------------ index.db

def index_version(db):
    """The stored meta('schema_version') when there is one (whatever other tables exist); else 0 for an index with
    tables but no version row, None for an empty database (neither docs nor meta). Unreadable when the row is not a
    number."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "meta" in tables:
        row = db.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
        if row is not None:
            return _int_version(row[0])
    return 0 if tables & {"docs", "meta"} else None


def set_index_version(db, v):
    db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('schema_version', ?)", (str(v),))


def index_writable(db):
    """True unless the index is newer than this code or its version is unreadable."""
    try:
        v = index_version(db)
    except Unreadable:
        return False
    return v is None or v <= CURRENT["index"]


def index_current(db):
    """True when the index is empty or exactly the current version: the only state update()/maintain() may write
    (an older one lacks columns they use until `mind migrate` runs)."""
    try:
        v = index_version(db)
    except Unreadable:
        return False
    return v is None or v == CURRENT["index"]


def _index_0_1(db):
    """The ad-hoc ALTERs that lived in mindex.connect() before B3."""
    db.execute("CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT)")
    vec = {r[1] for r in db.execute("PRAGMA table_info(vec)")}  # empty: no such table (connect() creates it later)
    if vec and "doc_mtime" not in vec:
        db.execute("ALTER TABLE vec ADD COLUMN doc_mtime INTEGER DEFAULT 0")  # vectors count as stale; `mind index` refreshes
    if "proj" not in {r[1] for r in db.execute("PRAGMA table_info(bg)")}:
        db.execute("DROP TABLE IF EXISTS bg")
        db.execute("DELETE FROM meta WHERE k LIKE 'calibrated:%'")
        db.execute("CREATE TABLE bg(model TEXT, i INTEGER, v BLOB, proj TEXT DEFAULT '', PRIMARY KEY(model, i))")


# ------------------------------------------------------------------ inbox.json

def inbox_version(data, store="inbox"):
    """0 for a bare list (v0), else the dict's schema_version. Unreadable for anything else. Also offload.json's."""
    if isinstance(data, list):
        return 0
    if isinstance(data, dict):
        return _int_version(data.get("schema_version"))
    raise Unreadable(f"{store} is neither a list nor an object")


def inbox_writable_version(path, data):
    """The version of an inbox about to be written (None = missing or not JSON: written fresh, as before B3).
    Refused when it is newer than this code or its version is unreadable."""
    if data is None:
        return None
    try:
        v = inbox_version(data)
    except Unreadable as err:
        raise Refused(f"inbox ({path}): data version unreadable ({err}); not written. Restore a backup from "
                      f"{_state_root() / 'backups'}") from None
    if v > CURRENT["inbox"]:
        raise Refused(_refused_msg("inbox", path, v))
    return v


def _read_json(path):
    try:
        import mstate
        return json.loads(mstate.read_text(path, encoding="utf-8"))  # B19: a FIFO is unreadable, never waited on
    except (OSError, ValueError, RecursionError):
        return None


# ------------------------------------------------------------------ state/

def _state_files(root):
    """The state files a v0→v1 backup copies: top-level json/jsonl (not the marker) and capture/*.json."""
    out = [p for p in sorted(root.glob("*.json")) + sorted(root.glob("*.jsonl")) if p.is_file() and p.name != MARKER]
    return out + sorted(p for p in root.glob("capture/*.json") if p.is_file())


def state_version(state_dir=None):
    """None for a fresh state folder (nothing in it yet), 0 for one without a marker, else the marker's version."""
    root = _state_root(state_dir)
    m = root / MARKER
    if m.exists():
        data = _read_json(m)
        if not isinstance(data, dict):
            raise Unreadable(f"{MARKER} is not a JSON object")
        return _int_version(data.get("schema_version"))
    if not root.is_dir() or not any(not p.name.startswith(".") and p.name != "backups" for p in root.iterdir()):
        return None
    return 0


def _write_marker(root, v):
    """Stamp the state version; other keys in the marker (the approval baseline date, B6c) are kept."""
    import mstate
    data = _read_json(root / MARKER)
    data = data if isinstance(data, dict) else {}
    mstate._write_json(root / MARKER, {**data, "schema_version": v})


# ------------------------------------------------------------------ backups

def _backup_name(store, from_v, ext, d):
    base = f"{store}-v{from_v}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}Z"
    name, n = base + ext, 1
    while (d / name).exists():
        n += 1
        name = f"{base}-{n}{ext}"
    return d / name


def backup_file(store, src, from_v, state_dir=None):
    """Copy one file into the backups folder (via a hidden temp name, then rename). Returns the backup path.
    from_v is the store's version, or "x" for a file that is not readable JSON."""
    d = _backups_dir(state_dir)
    dst = _backup_name(store, from_v, Path(src).suffix, d)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    prune_backups(store, state_dir)
    return dst


def _backup_sqlite(db, from_v, state_dir=None):
    d = _backups_dir(state_dir)
    dst = _backup_name("index", from_v, ".db", d)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    os.close(fd)
    try:
        out = sqlite3.connect(tmp)
        try:
            db.backup(out)  # sqlite's online backup: a consistent copy even with other readers/writers
        finally:
            out.close()
        os.replace(tmp, dst)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    prune_backups("index", state_dir)
    return dst


def _backup_state(root, from_v, state_dir=None):
    d = _backups_dir(state_dir)
    dst = _backup_name("state", from_v, "", d)
    tmp = Path(tempfile.mkdtemp(dir=d, prefix=".tmp-"))
    try:
        for f in _state_files(root):
            t = tmp / f.relative_to(root)
            t.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(f, t)
            except FileNotFoundError:
                pass  # removed meanwhile (e.g. rotated)
        os.replace(tmp, dst)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    prune_backups("state", state_dir)
    return dst


def backups(store, state_dir=None):
    """This store's backups, oldest first."""
    d = _state_root(state_dir) / "backups"
    if not d.is_dir():
        return []
    found = []
    for p in d.iterdir():
        m = _BACKUP_RE.match(p.name)
        if m and m.group(1) == store:
            # every local-time name (no Z) predates the UTC names, so it sorts first whatever its clock reading
            utc = p.name[m.end(3):m.end(3) + 1] == "Z"
            found.append(((utc, m.group(3), int(m.group(4) or 1)), p))
    return [p for _, p in sorted(found)]


def _remove(p):
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def prune_backups(store, state_dir=None, keep=KEEP_BACKUPS):
    """Keep the `keep` newest backups of this store; also drop any .tmp-* older than TMP_MAX_AGE (a hard kill)."""
    found = backups(store, state_dir)
    for group in ([p for p in found if "-vx-" not in p.name], [p for p in found if "-vx-" in p.name]):
        for p in group[:-keep]:  # unreadable copies (vx) are kept apart so they never push out a real backup
            _remove(p)
    d = _state_root(state_dir) / "backups"
    if d.is_dir():
        for p in d.glob(".tmp-*"):
            try:
                if time.time() - p.stat().st_mtime > TMP_MAX_AGE:
                    _remove(p)
            except OSError:
                pass


# ------------------------------------------------------------------ status / migrate

STEPS = {"index": {0: _index_0_1}, "inbox": {}, "state": {}, "approved": {}, "offload": {}, "tools": {}}  # inbox, state, offload v0→v1 only add the version marker


def _paths(cfg, state_dir=None):
    import mind, mcapture, moffload
    return {"index": Path(mind.index_path(cfg)), "inbox": mcapture.inbox_for(cfg).path, "state": _state_root(state_dir),
            "approved": _state_root(state_dir) / "approved.json", "offload": moffload.store_path(cfg),
            "tools": _tools_path(cfg)}


def _tools_path(cfg):
    import mtools
    return mtools.path(getattr(cfg, "data_dir", None))


def _version_of(store, path, state_dir=None):
    """(version or None when missing/empty). Raises Unreadable."""
    if store == "index":
        if not path.exists():
            return None
        try:
            import mstate
            mstate.sqlite_files_ok(path)  # B19: sqlite's open would block on a FIFO there or beside it
        except OSError:
            raise Unreadable("not a regular file") from None
        try:
            db = sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True, timeout=2)
            try:
                return index_version(db)
            finally:
                db.close()
        except sqlite3.Error as err:
            raise Unreadable(f"not a readable SQLite index ({err})") from None
    if store in ("inbox", "offload"):  # offload.json: same shape (a bare list is v0)
        if not path.exists():
            return None
        data = _read_json(path)
        if data is None:
            raise Unreadable("not valid JSON")
        return inbox_version(data, store)
    if store == "tools":
        if not path.exists():
            return None
        data = _read_json(path)
        if not isinstance(data, dict):
            raise Unreadable("not a JSON object")
        return _int_version(data.get("schema_version"))
    if store == "approved":
        if not path.exists():
            import mapproved
            day = mapproved.baseline_marker(state_dir)
            if day:  # deleted after a baseline: never re-baselined (that would approve every outside write)
                raise Unreadable(f"missing, though a baseline was taken on {day}")
            return None
        data = _read_json(path)
        if not isinstance(data, dict):
            raise Unreadable("not a JSON object")
        return _int_version(data.get("schema_version"))
    return state_version(state_dir)


def status(cfg=None, state_dir=None):
    """[{store, path, version, current, state}] — state: missing | current | older | newer | unreadable (+ error)."""
    import mind
    cfg = cfg or mind.default_config()
    out = []
    for store, path in _paths(cfg, state_dir).items():
        row = {"store": store, "path": str(path), "version": None, "current": CURRENT[store]}
        try:
            v = _version_of(store, path, state_dir)
        except Unreadable as err:
            row.update(state="unreadable", error=str(err)); out.append(row); continue
        row["version"] = v
        row["state"] = ("missing" if v is None else "current" if v == CURRENT[store] else
                        "older" if v < CURRENT[store] else "newer")
        out.append(row)
    return out


def _run_steps(store, db, v):
    for k in range(v, CURRENT[store]):
        step = STEPS[store].get(k)
        if step:
            step(db)


def _migrate_index(path, dry_run, state_dir):
    import mstate
    mstate.sqlite_files_ok(path)  # B19: OSError (a failed row) rather than a wait on a FIFO beside the index
    db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
    try:
        v = index_version(db)
        if v is None or v >= CURRENT["index"]:
            return v, None
        if dry_run:
            return v, None
        b = _backup_sqlite(db, v, state_dir)
        db.execute("BEGIN IMMEDIATE")
        try:
            if index_version(db) == v:  # another process may have migrated between the read and the lock
                _run_steps("index", db, v)
                set_index_version(db, CURRENT["index"])
            db.execute("COMMIT")
        except BaseException as err:
            db.execute("ROLLBACK")
            err.backup = b
            raise
        return v, b
    finally:
        db.close()


def _migrate_inbox(path, dry_run, state_dir):
    import mcapture
    box = mcapture.Inbox(path)
    with mcapture._locked(box.lock):
        data = _read_json(path)
        if data is None:
            return None, None
        v = inbox_version(data)
        if v >= CURRENT["inbox"] or dry_run:
            return v, None
        b = backup_file("inbox", path, v, state_dir)
        try:
            _run_steps("inbox", data, v)
            items = data if isinstance(data, list) else data.get("items", [])
            mcapture._atomic_json(path, {"schema_version": CURRENT["inbox"], "items": items})  # atomic: old file or new
        except BaseException as err:
            err.backup = b
            raise
        return v, b


def _migrate_state(root, dry_run, state_dir):
    v = state_version(state_dir)
    if v is not None and v >= CURRENT["state"]:
        return v, None
    if dry_run:
        return v, None
    if v is None:  # fresh install: nothing to keep, just stamp
        root.mkdir(parents=True, exist_ok=True)
        _write_marker(root, CURRENT["state"])
        return None, None
    b = _backup_state(root, v, state_dir)
    try:
        _run_steps("state", root, v)
        _write_marker(root, CURRENT["state"])
    except BaseException as err:
        err.backup = b
        raise
    return v, b


def _migrate_approved(path, dry_run, state_dir, cfg=None):
    """No ledger: the one-time baseline (every current note counts as approved). Never for an unreadable or newer one
    (migrate() stops before this): re-baselining would approve every note written outside keepsake. B26 (v1 -> v2):
    backup first, then mapproved.upgrade, then record_policy (today's fact/link notes become `changes`)."""
    import mapproved, mstate
    if not path.exists():
        if not dry_run:
            mapproved.baseline(cfg, state_dir)
        return None, None
    v = _version_of("approved", path, state_dir)
    if v >= CURRENT["approved"] or dry_run:
        return v, None
    b = backup_file("approved", path, v, state_dir)
    try:
        _run_steps("approved", path, v)
        mapproved.upgrade(cfg, state_dir)  # B26 v1 -> v2: types and copies of every recorded version, the policy
    except BaseException as err:
        err.backup = b
        raise
    try:  # B26: fact and link notes changed meanwhile are accepted now, listed in `mind changes` (undo there)
        n = len(mapproved.record_policy(cfg, state_dir))
        mstate.log_event("info", f"approval policy: only rules wait; {n} fact/link notes accepted, listed in "
                         "`mind changes`", state_dir)
    except Exception as err:
        mstate.log_error("approval record", err, state_dir)
    return v, b


def _migrate_offload(path, dry_run, state_dir):
    import mind, mplatform, moffload
    with mplatform.lock(Path(path).parent / ".offload.lock"):
        data = _read_json(path)
        if data is None:
            return None, None
        v = inbox_version(data, "offload")
        if v >= CURRENT["offload"] or dry_run:
            return v, None
        b = backup_file("offload", path, v, state_dir)
        try:
            _run_steps("offload", data, v)
            items = data if isinstance(data, list) else data.get("items", [])
            mind._atomic_write(Path(path), json.dumps({"schema_version": CURRENT["offload"], "items": items}, indent=1,
                                                      ensure_ascii=False) + "\n")
            moffload._cache.clear()
        except BaseException as err:
            err.backup = b
            raise
        return v, b


def _migrate_tools(path, dry_run, state_dir):
    """tools.json older than CURRENT (only a hand-written v0 so far): restamp after a backup."""
    import mtools
    v = _version_of("tools", path, state_dir)
    if v is None or v >= CURRENT["tools"] or dry_run:
        return v, None
    st = mtools.load(path.parent)
    if st.status != "ok":  # e.g. "schema_version": "0": restamping what mtools cannot read would empty it (review M1)
        raise Unreadable(f"tools.json is {st.error or st.status}; not migrated")
    b = backup_file("tools", path, v, state_dir)
    try:
        with mtools._locked(path.parent):
            st = mtools.load(path.parent)
            _run_steps("tools", path, v)
            mtools._write(st.tools, path.parent)
    except BaseException as err:
        err.backup = b
        raise
    return v, b


_MIGRATORS = {"index": _migrate_index, "inbox": _migrate_inbox, "state": _migrate_state, "approved": _migrate_approved,
              "offload": _migrate_offload, "tools": _migrate_tools}


def migrate(cfg=None, dry_run=False, state_dir=None):
    """Bring every store up to CURRENT. Returns one row per store: {store, path, from, to, action, backup, error};
    action: missing | current | stamped | would | migrated | newer | unreadable | failed | busy. Never raises for a
    store problem: a failure is logged (mind.log), the store is unchanged and its backup kept."""
    import mind, mplatform, mstate
    cfg = cfg or mind.default_config()
    root = _state_root(state_dir)
    root.mkdir(parents=True, exist_ok=True)
    out = []
    with mplatform.lock(root / ".migrate.lock", blocking=False) as held:
        if not held:
            return [{"store": s, "action": "busy"} for s in STORES]
        for store, path in _paths(cfg, state_dir).items():
            row = {"store": store, "path": str(path), "from": None, "to": CURRENT[store], "backup": None}
            try:
                before = _version_of(store, path, state_dir)
            except Unreadable as err:
                row.update(action="unreadable", error=str(err)); out.append(row); continue
            row["from"] = before
            if before is not None and before > CURRENT[store]:
                row["action"] = "newer"; out.append(row); continue
            if before == CURRENT[store]:
                if store == "approved" and not dry_run:
                    try:
                        import mapproved
                        mapproved.heal_marker(state_dir)  # its date back into schema.json (review B6c-2 I1-bis)
                    except Exception as err:  # as a failing step below: a failed row, the other stores still run
                        row.update(action="failed", error=f"{type(err).__name__}: {err}")
                        mstate.log_event("error", f"migrate {store}: marker heal failed: {type(err).__name__}", state_dir)
                        out.append(row); continue
                row["action"] = "current"; out.append(row); continue
            if before is None and store not in ("state", "approved"):
                row["action"] = "missing"; out.append(row); continue
            if dry_run:
                row["action"] = "would"; out.append(row); continue
            try:
                extra = (cfg,) if store == "approved" else ()  # the baseline needs the memory folders
                v, b = _MIGRATORS[store](path, False, state_dir, *extra)
                row["backup"] = str(b) if b else None
                row["action"] = ("baseline" if store == "approved" else "stamped") if v is None else \
                    "migrated" if b else "current"
            except Exception as err:
                b = getattr(err, "backup", None)
                row.update(action="failed", error=f"{type(err).__name__}: {err}", backup=str(b) if b else None)
                mstate.log_event("error", f"migrate {store} v{before}→v{CURRENT[store]} failed: {type(err).__name__}"
                                 + (f"; backup kept: {Path(b).name}" if b else ""), state_dir)
            out.append(row)
    return out


def describe(row):
    """One line for `mind migrate`."""
    s, a = row["store"], row["action"]
    frm, to = row.get("from"), row.get("to")
    if a == "migrated":
        return f"{s}: v{frm} → v{to} (backup {row['backup']})"
    if a == "would":
        if frm is None and s == "approved":
            return f"{s}: would take the baseline (every current memory note counts as approved once)"
        return f"{s}: would migrate v{frm if frm is not None else 0} → v{to}" + (" (marker only)" if frm is None else " (after a backup)")
    if a == "stamped":
        return f"{s}: new, marked v{to}"
    if a == "baseline":
        return f"{s}: new; every current memory note counts as approved once (baseline)"
    if a == "current":
        return f"{s}: current (v{to})"
    if a == "missing":
        return f"{s}: not created yet"
    if a == "newer":
        return f"{s}: v{frm} is newer than this mind (v{to}); left as is — upgrade mind"
    if a == "unreadable":
        return f"{s}: version unreadable ({row.get('error')}); left as is"
    if a == "busy":
        return f"{s}: another migration is running"
    return f"{s}: FAILED ({row.get('error')}); store unchanged" + (f", backup kept {row['backup']}" if row.get("backup") else "")


def _restore_advice(store, path, found):
    """How to get back to a store this mind can use (the newest backup when there is one)."""
    found = [p for p in found if "-vx-" not in Path(p).name]
    b = found[-1] if found else None  # never recommend a copy of an unreadable file (vx)
    if store == "index":  # derived data: rebuilding is always safe
        out = f"delete {path} (and its -wal/-shm/-journal files); `mind index` rebuilds it"
        return out + (f" (or restore {b} after deleting those)" if b else "")
    if store == "inbox":
        if not b:
            return "restore it from your own backup"
        return f"restore {b} over {path} (you lose the candidates and decisions since {_backup_date(b)})"
    if store == "offload":  # the only record of where moved files went: never "delete it"
        if b:
            return f"restore {b} over {path} (entries added since {_backup_date(b)} are lost)"
        return f"fix {path} by hand (JSON: schema_version and items) or restore it from your own backup"
    if store == "tools":  # B13: approvals live in the file, so a restore keeps them; a fresh file needs new ones
        return (f"restore {b} over {path}" if b else f"move {path} aside") + \
            " (entries added since then are re-added with `mind tools add` and approved again)"
    if store == "approved":  # never "delete it": it is never re-baselined (review B6c-1 I1)
        copy = Path(path).with_name(Path(path).name + ".bak")
        return ("review the notes (`mind waiting`, the review page), then run `mind rebaseline` in your own terminal "
                "(it approves every current note after a dialog)")  # never "copy the .bak": no one checks hashes by eye
    keep = f"remove only `schema_version` from {Path(path) / MARKER} (keep `approved_baseline`)"  # B6c-2 I1-bis
    if not b:
        return f"{keep}, then `mind migrate` (the only state step adds that marker)"
    return f"copy the files in the backup folder {b} back into {path} and {keep} (then `mind migrate`)"


def _backup_date(p):
    m = _BACKUP_RE.match(Path(p).name)
    if not m:
        return "that backup"
    t = m.group(3)
    return f"{t[:4]}-{t[4:6]}-{t[6:8]} {t[9:11]}:{t[11:13]}" + (" UTC" if "Z" in Path(p).name else "")


def doctor_issues(cfg=None, state_dir=None):
    out = []
    try:
        import mgraph
        out += mgraph.doctor_issues(cfg)
    except Exception as err:  # a graph problem never hides the other stores' issues
        out.append(("warn", f"code graph check failed ({type(err).__name__})"))
    for r in status(cfg, state_dir):
        s = r["store"]
        restore = _restore_advice(s, r["path"], backups(s, state_dir))
        if r["state"] == "older":
            out.append(("warn", f"{s} ({r['path']}) is data version {r['version']}, this mind uses v{r['current']}; run `mind migrate`"))
        elif r["state"] == "newer":
            out.append(("error", f"{s} ({r['path']}) is data version {r['version']}, newer than this mind (v{r['current']}): "
                                 f"upgrade mind, or {restore}"))
        elif r["state"] == "unreadable":
            out.append(("error", f"{s} ({r['path']}): data version unreadable ({r.get('error')}); fix it or {restore}"))
    return out
