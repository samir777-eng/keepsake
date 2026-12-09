"""Code graph of a project (B25 steps 4-6): walk, SQLite store, incremental
build, unique-name resolution, communities, report, and the `mind graph` commands. Stdlib only, local only.

# Parts adapted from Graphify 0.9.129 (graphify/_louvain.py, cluster.py, analyze.py), Apache-2.0, Copyright 2026 Safi
# Shamsi and contributors; Louvain after networkx (BSD-3-Clause). Changed: stdlib-only, adjacency dicts, no networkx.
# See NOTICE and licenses/.

Safety (plan §4): the walk uses os.scandir without following links, reads regular files only and through
mstate.read_bytes (a FIFO is refused, never waited on), skips noise folders, secret-looking names and what the
.gitignore files exclude (read in Python: never a git subprocess, so a repo's .git/config can run nothing). Project
code is parsed, never imported or run. The graph lives in <data dir>/graphs/<project>.db, never in the repo. It is a
derived cache: an older data version is dropped and rebuilt, a newer one is read but never written. Every string
shown passes show(): an allow-list of printable characters, the rest drawn as <U+XXXX>, capped."""
import builtins, collections, hashlib, json, os, posixpath, random, re, signal, sqlite3, stat, time, unicodedata, urllib.parse
from pathlib import Path

import mgraph_extract as mx

MAX_FILES, MAX_TOTAL, MAX_SECONDS, MAX_SYMBOLS = 20_000, 200_000_000, 120.0, 1_000_000
NODE_CAP = 20_000  # above this many nodes communities are skipped (pure-Python Louvain; the report says so)
RECENT_NS = 2_000_000_000  # a file whose mtime is this close to the last build is hashed (same-second rewrites)
LABEL_CAP, PATH_CAP, LINE_CAP = 80, 160, 400
SCHEMA = """
    CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, lang TEXT, size INTEGER, mtime_ns INTEGER, sha256 TEXT,
        status TEXT, error TEXT);
    CREATE TABLE IF NOT EXISTS syms(file TEXT PRIMARY KEY, json TEXT);
    CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY, kind TEXT, label TEXT, file TEXT, line INTEGER,
        end_line INTEGER, parent TEXT, community INTEGER);
    CREATE TABLE IF NOT EXISTS edges(src TEXT, dst TEXT, rel TEXT, conf TEXT, file TEXT, line INTEGER,
        type_only INTEGER DEFAULT 0, lazy INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS note_links(note_path TEXT, node_id TEXT, how TEXT);
    CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE INDEX IF NOT EXISTS nodes_label ON nodes(label COLLATE NOCASE);
    CREATE INDEX IF NOT EXISTS edges_src ON edges(src);
    CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst);
"""
NOISE_DIRS = {".git", ".hg", ".svn", "node_modules", "bower_components", ".next", ".nuxt", ".svelte-kit", ".expo",
              ".vercel", ".turbo", ".parcel-cache", "dist", "build", "out", "coverage", ".venv", "venv",
              "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".nox", ".cache", "site-packages",
              ".eggs", "graphify-out", ".idea", ".vscode", "target", ".gradle", ".terraform"}
SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".kube", ".docker", ".password-store", ".azure", ".gcloud"}
_SENSITIVE = re.compile(r"^\.env(?!\.(?:example|sample|template)$)|\.(?:pem|key|p12|pfx|keystore|jks|der|crt|cer)$|"
                        r"^id_(?:rsa|dsa|ecdsa|ed25519)|^\.(?:netrc|npmrc|pypirc)$|^credentials?\.", re.I)
_WIN_RESERVED = {"con", "prn", "aux", "nul"} | {f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)}


class Budgets:
    """Per build: files, bytes read, wall time and symbols (definitions plus call sites; review round 1 I4: it bounds
    the graph's size on disk). Hitting one stops the build cleanly with meta.partial."""
    def __init__(self, max_files=MAX_FILES, max_total=MAX_TOTAL, max_seconds=MAX_SECONDS, max_symbols=MAX_SYMBOLS):
        self.max_files, self.max_total, self.max_seconds = max_files, max_total, max_seconds
        self.max_symbols = max_symbols


WATCHDOG_EXIT = 3


def watchdog(seconds):
    """End this process after `seconds`, whatever it is doing: the CLI build's last line of defence against a blowup no
    budget catches (review round 1 I2). POSIX, main thread: a real-time timer whose SIGALRM keeps its default action,
    so the kernel ends the process even inside a long C call (exit by signal 14; review round 2 minor 3). Windows or
    another thread: a daemon timer thread calling os._exit(WATCHDOG_EXIT), which cannot interrupt a C call that holds
    the GIL. Returns an object whose cancel() disarms it."""
    import threading
    if hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        return _Alarm()
    t = threading.Timer(seconds, os._exit, (WATCHDOG_EXIT,))
    t.daemon = True
    t.start()
    return t


class _Alarm:
    def cancel(self):
        signal.setitimer(signal.ITIMER_REAL, 0)


class Refused(RuntimeError):
    """The graph file is newer than this code, unreadable, or not a regular file."""


# ------------------------------------------------------------------ names, paths, output

def show(s, cap=LABEL_CAP):
    """A string safe to print: letters, marks, numbers, punctuation, symbols and the plain space pass; every other
    character (controls, bidi and other format marks, other separators) is drawn as <U+XXXX>. At most `cap`
    characters, an ellipsis marking a cut."""
    out, n, s = [], 0, str(s)
    for i, c in enumerate(s):
        piece = c if (c == " " or unicodedata.category(c)[0] in "LMNPS") else "<U+%04X>" % ord(c)
        if n + len(piece) > cap - (1 if i < len(s) - 1 else 0):
            out.append("…")
            break
        out.append(piece); n += len(piece)
    return "".join(out)


_IDENT_EXTRA = set("_./@()[]+-$#")


def ident(s, cap=LABEL_CAP):
    """A name or path as shown (review round 1 minor 1; plan §4's allow-list): letters, digits, marks and
    _ . / @ ( ) [ ] + - $ # pass; controls and format (bidi) marks are drawn as <U+XXXX>; anything else (space,
    quotes, < > ; : = & ~ …) becomes "_". At most `cap` characters, an ellipsis marking a cut."""
    out = []
    for c in str(s):
        cat = unicodedata.category(c)
        out.append(c if (cat[0] in "LMN" or c in _IDENT_EXTRA) else "<U+%04X>" % ord(c) if cat[0] in "CZ" and c != " "
                   else "_")
    return show("".join(out), cap)


def safe_name(project):
    """A project name as a file name: [a-z0-9._-] only, no leading dot, no "..", never a Windows device name."""
    s = unicodedata.normalize("NFC", str(project)).lower()
    s = re.sub(r"[^a-z0-9._-]", "_", s)
    s = re.sub(r"\.{2,}", ".", s).lstrip(".")[:80]
    if not s or s.split(".")[0] in _WIN_RESERVED:
        s = "_" + s
    return s


def graphs_dir(data_dir=None):
    import mconfig
    return Path(data_dir or mconfig.data_dir()) / "graphs"


def _root_key(root):
    """8 hex characters of the resolved project folder (review round 1 minor 5: Foo and foo, "a b" and a_b, or the
    same folder name under two project roots never share a graph)."""
    try:
        r = str(Path(root).resolve())
    except (OSError, RuntimeError):
        r = str(root)
    return hashlib.sha256(os.path.normcase(r).encode("utf-8", "surrogatepass")).hexdigest()[:8]


def db_path(project, data_dir=None, root=None):
    """<data dir>/graphs/<safe name>-<root key>.db for the project folder `root` (the key from the resolved folder).
    Callers that start from a folder name the project after the resolved folder too (round 2 minor 6), so a
    symlinked project folder has one graph. Without a root: the one graph of that name when there is exactly one,
    else a path no graph has (the caller then names the folder)."""
    g, base = graphs_dir(data_dir), safe_name(project)
    if root is not None:
        return g / ("%s-%s.db" % (base, _root_key(root)))
    hits = sorted(g.glob(base + "-" + "[0-9a-f]" * 8 + ".db")) if g.is_dir() else []
    return hits[0] if len(hits) == 1 else g / (base + ".db")


# ------------------------------------------------------------------ .gitignore (a subset, in Python)

GI_LINE_MAX, GI_STARS_MAX, GI_RULES_MAX, GI_BYTES = 1024, 32, 2000, 200_000  # review round 1 I2 / minor 6


def _gi_rule(line, base):
    """(pattern segments, negated, dir_only, anchored, base) for one .gitignore line, or None. Supported: names,
    * ? [..] globs, leading or inner "/" (anchored to the file's folder), trailing "/" (folders only), "**" segments,
    "!" (re-include). A line over GI_LINE_MAX characters or with over GI_STARS_MAX stars is ignored. Matching is
    _gi_match: no regular expression, time linear in the pattern times the name."""
    line = line.rstrip("\r\n")
    if not line.strip() or line.startswith("#") or len(line) > GI_LINE_MAX or line.count("*") > GI_STARS_MAX:
        return None
    line = line.rstrip(" ")
    neg = line.startswith("!")
    if neg:
        line = line[1:]
    if line.startswith("\\"):
        line = line[1:]
    dir_only = line.endswith("/")
    line = line.rstrip("/")
    if not line:
        return None
    anchored = "/" in line
    segs = [x for x in line.lstrip("/").split("/") if x]
    if not segs:
        return None
    return tuple(segs), neg, dir_only, anchored, base


def _seg_match(pat, name):
    """fnmatch for one path segment (* ? [..], [!..]), with the classic single-backtrack wildcard loop: O(len(pat) x
    len(name)) at worst, never exponential."""
    p = n = 0
    star_p, star_n = -1, 0
    while n < len(name):
        if p < len(pat) and pat[p] == "*":
            while p < len(pat) and pat[p] == "*":
                p += 1
            star_p, star_n = p, n
            continue
        if p < len(pat):
            ok, width = _one(pat, p, name[n])
            if ok:
                p += width; n += 1
                continue
        if star_p < 0:
            return False
        star_n += 1
        p, n = star_p, star_n
    while p < len(pat) and pat[p] == "*":
        p += 1
    return p == len(pat)


def _one(pat, p, c):
    """(does pattern position p match character c, the pattern width it used)."""
    t = pat[p]
    if t == "?":
        return True, 1
    if t == "[":
        j = pat.find("]", p + 2)
        if j < 0:
            return c == "[", 1
        body, negate = pat[p + 1:j], False
        if body[:1] in ("!", "^"):
            body, negate = body[1:], True
        hit, k = False, 0
        while k < len(body):
            if k + 2 < len(body) and body[k + 1] == "-":
                hit = hit or body[k] <= c <= body[k + 2]; k += 3
            else:
                hit = hit or body[k] == c; k += 1
        return hit != negate, j - p + 1
    if t == "\\" and p + 1 < len(pat):
        return pat[p + 1] == c, 2
    return t == c, 1


def _gi_match(segs, parts):
    """Pattern segments against path segments; a "**" segment stands for any number of segments (dynamic programming
    over segments: len(segs) x len(parts) cells)."""
    reach = [False] * (len(parts) + 1)
    reach[0] = True
    for sg in segs:
        nxt = [False] * (len(parts) + 1)
        if sg == "**":
            seen = False
            for i in range(len(parts) + 1):
                seen = seen or reach[i]
                nxt[i] = seen
        else:
            sg = sg.replace("**", "*")
            for i in range(len(parts)):
                if reach[i] and _seg_match(sg, parts[i]):
                    nxt[i + 1] = True
        reach = nxt
        if not any(reach):
            return False
    return reach[len(parts)]


def _gi_ignored(rules, rel, is_dir):
    """Does the last matching rule ignore `rel`? Rules of deeper .gitignore files come later and win."""
    hit = False
    for segs, neg, dir_only, anchored, base in rules:
        if dir_only and not is_dir:
            continue
        if base:
            if not rel.startswith(base + "/"):
                continue
            sub = rel[len(base) + 1:]
        else:
            sub = rel
        parts = sub.split("/") if anchored else [sub.rsplit("/", 1)[-1]]
        if _gi_match(segs if anchored else segs[-1:], parts):
            hit = not neg
    return hit


def _wanted(name):
    low = name.lower()
    return low.endswith(".py") or mx._ext(low) in mx.JS_EXTS or bool(mx._CONFIG_FILE.match(name))


def _read_head(path, n):
    """At most the first n bytes of a regular file (B19: a FIFO is refused, never waited on; review round 1 minor 6:
    a huge .gitignore is never read whole)."""
    import mplatform
    with open(mplatform.regular_source(path, os.O_RDONLY), "rb") as f:
        return f.read(n)


_LINK_TAGS = (0xA000000C, 0xA0000003)  # IO_REPARSE_TAG_SYMLINK, IO_REPARSE_TAG_MOUNT_POINT (junctions)


def _is_link(entry, st):
    """A symlink or a Windows junction / mount point (Python 3.12+ is_junction, or its reparse tag): never followed
    (review round 1 minor 4). Other reparse points, such as OneDrive and cloud-file placeholders, are ordinary files
    and folders (review round 2 minor 5)."""
    if entry.is_symlink():
        return True
    junction = getattr(entry, "is_junction", None)
    if junction is not None and junction():
        return True
    return getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


def _dir_key(entry, st):
    """(device, inode) of a folder; on Windows, where DirEntry.stat leaves them 0, from os.stat. A folder already
    walked is never walked again."""
    if st.st_ino:
        return st.st_dev, st.st_ino
    try:
        full = os.stat(entry.path, follow_symlinks=False)
        return full.st_dev, full.st_ino or entry.path
    except OSError:
        return 0, entry.path


def walk(root, budgets=None, t0=None):
    """([{path, abs, size, mtime_ns}] sorted by path, Counter of skipped kinds, partial reason or None). Symlinks
    are never followed (files or folders), only regular files are listed, noise and secret folders are not entered,
    nor is a folder with its own .git (agent worktrees under .claude/worktrees, nested clones, submodules: other
    checkouts), and secret-looking names and .gitignore'd paths are left out. The build's time budget counts from
    `t0` (time.monotonic(); default: now) and is checked for every folder and file."""
    b = budgets or Budgets()
    t0 = time.monotonic() if t0 is None else t0
    root = Path(root)
    entries, skipped, partial = [], collections.Counter(), None
    seen = set()
    stack = [("", [])]
    while stack and partial is None:
        if time.monotonic() - t0 >= b.max_seconds:
            partial = "time: over %g s" % b.max_seconds
            break
        rel, rules = stack.pop()
        here = root / rel if rel else root
        try:
            with os.scandir(here) as it:
                items = sorted(it, key=lambda e: e.name)
        except OSError:
            skipped["unreadable"] += 1
            continue
        gi = next((e for e in items if e.name == ".gitignore"), None)
        if gi is not None and not gi.is_symlink():
            try:
                text = _read_head(gi.path, GI_BYTES).decode("utf-8", "replace")
                rules = (rules + [r for r in (_gi_rule(line, rel) for line in text.split("\n")) if r])[:GI_RULES_MAX]
            except OSError:
                pass
        subdirs = []
        for e in items:
            if time.monotonic() - t0 >= b.max_seconds:
                partial = "time: over %g s" % b.max_seconds
                break
            name = e.name
            erel = rel + "/" + name if rel else name
            try:
                st = e.stat(follow_symlinks=False)
                if _is_link(e, st):
                    skipped["symlink"] += 1; continue
            except OSError:
                skipped["unreadable"] += 1; continue
            if stat.S_ISDIR(st.st_mode):
                if name in NOISE_DIRS or name.lower() in SENSITIVE_DIRS or os.path.exists(os.path.join(e.path, "pyvenv.cfg")):
                    skipped["noise"] += 1
                elif os.path.lexists(os.path.join(e.path, ".git")):  # a worktree, nested clone or submodule: its own project
                    skipped["nested checkout"] += 1
                elif _gi_ignored(rules, erel, True):
                    skipped["ignored"] += 1
                elif _dir_key(e, st) in seen:
                    skipped["seen"] += 1  # the same folder again (a bind mount or a link no test caught): once only
                else:
                    seen.add(_dir_key(e, st))
                    subdirs.append(erel)
            elif not stat.S_ISREG(st.st_mode):
                skipped["special"] += 1
            elif not _wanted(name):
                skipped["other"] += 1
            elif _SENSITIVE.search(name):
                skipped["sensitive"] += 1
            elif _gi_ignored(rules, erel, False):
                skipped["ignored"] += 1
            elif len(entries) >= b.max_files:
                partial = "files: over %d" % b.max_files
                break
            else:
                entries.append({"path": erel, "abs": e.path, "size": st.st_size, "mtime_ns": st.st_mtime_ns})
        stack.extend((d, rules) for d in reversed(subdirs))
    entries.sort(key=lambda x: x["path"])
    return entries, skipped, partial


# ------------------------------------------------------------------ store

def _version(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "meta" in tables:
        row = db.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
        if row is not None:
            if not str(row[0]).strip().isdigit():
                raise Refused("its data version is not a number")
            return int(row[0])
    return 0 if tables else None


def _drop(p):
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            os.unlink(str(p) + suffix)
        except FileNotFoundError:
            pass


def _open_write(p):
    """A writable connection to the graph at p, created or reset to the current version. Refused: a newer or
    unreadable version, or a FIFO/folder in its place or beside it."""
    import mstate, mversion
    p.parent.mkdir(parents=True, exist_ok=True)
    for attempt in (1, 2):
        try:
            mstate.sqlite_files_ok(p)
        except OSError:
            raise Refused(f"{p.name} or a file beside it is not a regular file") from None
        try:
            db = sqlite3.connect(str(p), timeout=5)
            db.executescript("PRAGMA journal_mode=WAL; PRAGMA secure_delete=ON;")
            v = _version(db)
        except sqlite3.Error as err:
            raise Refused(f"not a readable graph ({err})") from None
        except Refused:
            db.close(); raise
        cur = mversion.CURRENT["graph"]
        if v is not None and v > cur:
            db.close()
            raise Refused(f"data version {v} is newer than this keepsake (v{cur})")
        if v is not None and v < cur and attempt == 1:  # a derived cache: dropped and rebuilt, never migrated
            db.close(); _drop(p)
            continue
        db.executescript(SCHEMA)
        db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('schema_version', ?)", (str(cur),))
        db.commit()
        return db, ("new" if v is None or attempt == 2 else "current")
    raise Refused("could not reset the graph")


def connect(path, readonly=False):
    """Open a graph. readonly: SQLite's mode=ro (any version; the reader copes with what it finds)."""
    import mstate
    path = Path(path)
    try:
        mstate.sqlite_files_ok(path)
    except OSError:
        raise sqlite3.OperationalError(f"{path.name} or a file beside it is not a regular file") from None
    if readonly:
        if not path.exists():
            raise sqlite3.OperationalError("no such graph")
        db = sqlite3.connect(ro_uri(path), uri=True, timeout=2)
        db.execute("PRAGMA query_only=ON")
        return db
    return _open_write(path)[0]


def ro_uri(path):
    """Read-only URI, as mcp_server.index_uri: immutable=1 when no write-ahead log holds frames (SQLite then creates
    and touches no -wal/-shm beside the graph); otherwise mode=ro through the log, which needs its -shm."""
    p = str(path)
    base = "file:%s?mode=ro" % urllib.parse.quote(p)
    try:
        frames = os.stat(p + "-wal").st_size > 0
    except FileNotFoundError:
        frames = False
    if not frames:
        return base + "&immutable=1"
    if not os.path.exists(p + "-shm"):
        raise sqlite3.OperationalError("the graph has a write-ahead log but no -shm file; build it again")
    return base


def _meta(db, k, default=None):
    try:
        row = db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    except sqlite3.Error:
        return default
    return row[0] if row else default


# ------------------------------------------------------------------ build

AUTO_BACKOFF_NS = 86_400 * 10 ** 9  # review round 1 minor 11: a partial graph is rebuilt automatically once a day


def build(root, project, data_dir=None, full=False, budgets=None, auto=False):
    """Build or refresh the graph of `root` as `project`. Returns {status: built | unchanged | busy | refused, ...}.
    One build per project at a time (a lock beside the graph); another one running is "busy", not an error."""
    import mplatform
    p = db_path(project, data_dir, root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with mplatform.lock(p.with_suffix(".lock"), blocking=False) as held:
            if not held:
                return {"status": "busy"}
            return _build(Path(root), project, p, full, budgets or Budgets(), auto)
    except Refused as err:
        return {"status": "refused", "reason": str(err)}
    except OSError as err:
        return {"status": "refused", "reason": f"{type(err).__name__} on the graph or its lock"}


def _build(root, project, p, full, b, auto=False):
    t0 = time.monotonic()
    db, state = _open_write(p)
    try:
        if auto and state == "current":  # session start: a graph that stopped at a budget, or a build that never
            # finished (killed by the watchdog, review round 2 minor 4), waits a day
            partial, built = _meta(db, "partial") or "", int(_meta(db, "built_ns", "0") or 0)
            attempt = int(_meta(db, "attempt_ns", "0") or 0)
            if attempt and time.time_ns() - attempt < AUTO_BACKOFF_NS:
                return {"status": "skipped", "reason": "the last build did not finish (started %s); "
                                                       "`mind graph build` runs one now" % _age(attempt)}
            if partial and time.time_ns() - built < AUTO_BACKOFF_NS:
                return {"status": "skipped", "reason": "the last build stopped at a budget (%s) less than a day ago; "
                                                       "`mind graph build` runs one now" % partial}
        with db:  # cleared when this build finishes; left behind when it is killed
            db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('attempt_ns', ?)", (str(time.time_ns()),))
        return _build_into(db, state, root, project, full, b, t0)
    finally:
        db.close()


def _build_into(db, state, root, project, full, b, t0):
    entries, skipped, partial = walk(root, b, t0)
    prev = {r[0]: r for r in db.execute("SELECT path, lang, size, mtime_ns, sha256, status, error FROM files")}
    syms = {} if state != "current" else {r[0]: r[1] for r in db.execute("SELECT file, json FROM syms")}
    last_ns = int(_meta(db, "built_ns", "0") or 0)
    is_cfg = lambda path: bool(mx._CONFIG_FILE.match(path.rsplit("/", 1)[-1]))  # noqa: E731
    rows, results, configs, total, parsed = {}, {}, {}, 0, 0
    reparsed = set()  # files extracted in this build: their syms rows are rewritten (review round 1 I1)
    import mstate

    def read(e):
        nonlocal total
        data = mstate.read_bytes(e["abs"])
        total += len(data)
        return data

    for e in [x for x in entries if is_cfg(x["path"])]:
        if e["size"] > mx.MAX_BYTES:
            rows[e["path"]] = (e["path"], "config", e["size"], e["mtime_ns"], None, "skipped:size", None)
            continue
        try:
            data = read(e)
        except OSError as err:
            rows[e["path"]] = (e["path"], "config", e["size"], e["mtime_ns"], None, "error", type(err).__name__)
            continue
        configs[e["path"]] = data.decode("utf-8", "replace")
        rows[e["path"]] = (e["path"], "config", e["size"], e["mtime_ns"], hashlib.sha256(data).hexdigest(), "ok", None)
    code = [x for x in entries if not is_cfg(x["path"])]
    changed_cfg = any((prev.get(k) or (None,) * 5)[4] != rows[k][4] for k in rows) or \
        any(r[1] == "config" and k not in rows for k, r in prev.items())
    structural = full or state != "current" or changed_cfg or {x["path"] for x in code} != \
        {k for k, r in prev.items() if r[1] != "config"}
    ctx = mx.Ctx([x["path"] for x in code], mx.configs_of(configs))
    symbols = 0
    for e in code:
        path = e["path"]
        if time.monotonic() - t0 >= b.max_seconds:
            partial = partial or "time: over %g s" % b.max_seconds
            break
        if symbols > b.max_symbols:
            partial = partial or "symbols: over %d" % b.max_symbols
            break
        old = prev.get(path)
        lang = "python" if path.lower().endswith(".py") else mx._ext(path)[1:]
        if not structural and old and old[2] == e["size"] and old[3] == e["mtime_ns"] and \
                e["mtime_ns"] < last_ns - RECENT_NS and (path in syms or old[5] != "ok"):
            rows[path] = old
            if path in syms:
                results[path] = mx.FileResult.from_dict(json.loads(syms[path]))
                symbols += len(results[path].nodes) + len(results[path].refs)
            continue
        if e["size"] > mx.MAX_BYTES:
            rows[path] = (path, lang, e["size"], e["mtime_ns"], None, "skipped:size", None)
            continue
        if total + e["size"] > b.max_total:
            partial = partial or "bytes: over %d" % b.max_total
            break
        try:
            data = read(e)
        except OSError as err:
            rows[path] = (path, lang, e["size"], e["mtime_ns"], None, "error", type(err).__name__)
            continue
        sha = hashlib.sha256(data).hexdigest()
        if not structural and old and old[4] == sha and (path in syms or old[5] != "ok"):
            rows[path] = (path, lang, e["size"], e["mtime_ns"], sha, old[5], old[6])
            if path in syms:
                results[path] = mx.FileResult.from_dict(json.loads(syms[path]))
                symbols += len(results[path].nodes) + len(results[path].refs)
            continue
        r = mx.extract(path, data.decode("utf-8", "replace"), ctx)
        parsed += 1
        reparsed.add(path)
        rows[path] = (path, lang, e["size"], e["mtime_ns"], sha, r.status, r.error)
        if r.status in ("ok", "error"):
            results[path] = r
            symbols += len(r.nodes) + len(r.refs)
    same_files = {k: v[:3] + v[4:] for k, v in rows.items()} == {k: v[:3] + v[4:] for k, v in prev.items()}
    if state == "current" and parsed == 0 and same_files and partial == (_meta(db, "partial") or None) and not full:
        with db:
            db.executemany("UPDATE files SET mtime_ns=? WHERE path=?", [(v[3], k) for k, v in rows.items()])
            db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('built_ns', ?)", (str(time.time_ns()),))
            db.execute("DELETE FROM meta WHERE k='attempt_ns'")
        return _summary(db, "unchanged", parsed, partial, t0)
    g = assemble(results)
    topo = _topology(g)
    comm, skipped_comm = None, None
    if len(g["nodes"]) > NODE_CAP:
        skipped_comm = "communities skipped: %d nodes is over the cap of %d" % (len(g["nodes"]), NODE_CAP)
    elif _meta(db, "topology") == topo and _meta(db, "partition"):
        comm = json.loads(_meta(db, "partition"))
    else:
        comm = communities([n["id"] for n in g["nodes"]], [(e["src"], e["dst"]) for e in g["edges"]])
    rep = render_report(project, g, comm, skipped_comm, rows, partial)
    hubs = hub_names(g, comm) if comm else {}
    with db:
        db.execute("DELETE FROM files"); db.execute("DELETE FROM nodes"); db.execute("DELETE FROM edges")
        db.executemany("INSERT INTO files VALUES (?,?,?,?,?,?,?)", sorted(rows.values()))
        if structural:
            db.execute("DELETE FROM syms")
        else:
            db.executemany("DELETE FROM syms WHERE file=?", [(k,) for k in syms if k not in results])
        db.executemany("INSERT OR REPLACE INTO syms VALUES (?,?)",
                       [(k, json.dumps(r.to_dict(), sort_keys=True)) for k, r in sorted(results.items())
                        if structural or k in reparsed or k not in syms])
        db.executemany("INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?)",
                       [(n["id"], n["kind"], n["label"], n["file"], n["line"], n["end_line"], n["parent"],
                         comm.get(n["id"]) if comm else None) for n in g["nodes"]])
        db.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?,?)",
                       [(e["src"], e["dst"], e["rel"], e["conf"], g["file_of"].get(e["src"]), e["line"],
                         1 if e.get("type_only") else 0, 1 if e.get("lazy") else 0) for e in g["edges"]])
        for k, v in (("project", project), ("root", str(root)), ("built_ns", str(time.time_ns())), ("partial", partial or ""),
                     ("topology", topo), ("partition", json.dumps(comm, sort_keys=True) if comm else ""),
                     ("report", rep), ("unresolved", str(g["unresolved"])), ("skipped", json.dumps(dict(skipped))),
                     ("hubs", json.dumps(hubs, sort_keys=True))):
            db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)", (k, v))
        db.execute("DELETE FROM meta WHERE k='attempt_ns'")
    return _summary(db, "built", parsed, partial, t0)


def _summary(db, status, parsed, partial, t0):
    count = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    return {"status": status, "parsed": parsed, "partial": partial or None,
            "files": count("SELECT COUNT(*) FROM files WHERE lang != 'config'"), "nodes": count("SELECT COUNT(*) FROM nodes"),
            "edges": count("SELECT COUNT(*) FROM edges"), "seconds": round(time.monotonic() - t0, 3)}


def assemble(results):
    """{nodes, edges, file_of, unresolved}: per-file edges, import-bound links, unique-name INFERRED edges, with every
    edge's ends present and each (src, rel, dst) once."""
    linked, refs = mx.link(results)
    inferred, left = infer(results, refs)
    nodes = sorted((n for r in results.values() for n in r.nodes), key=lambda n: n["id"])
    ids = {n["id"] for n in nodes}
    seen, edges = set(), []
    for e in [e for k in sorted(results) for e in results[k].edges] + linked + inferred:
        key = (e["src"], e["rel"], e["dst"])
        if key in seen or e["src"] not in ids or e["dst"] not in ids:
            continue
        seen.add(key); edges.append(e)
    edges.sort(key=lambda e: (e["src"], e["rel"], e["dst"]))
    return {"nodes": nodes, "edges": edges, "file_of": {n["id"]: n["file"] for n in nodes}, "unresolved": len(left)}


def _topology(g):
    h = hashlib.sha256()
    for n in g["nodes"]:
        h.update(n["id"].encode("utf-8", "surrogatepass") + b"\0")
    for a, b2 in sorted({tuple(sorted((e["src"], e["dst"]))) for e in g["edges"]}):
        h.update(a.encode("utf-8", "surrogatepass") + b"\1" + b2.encode("utf-8", "surrogatepass") + b"\0")
    return h.hexdigest()


# ------------------------------------------------------------------ unique-name resolution (INFERRED)

_PY_NAMES = set(dir(builtins)) | {"self", "cls", "super"}
_JS_GLOBALS = {"console", "Math", "JSON", "Object", "Array", "Promise", "String", "Number", "Boolean", "Date", "Error",
               "TypeError", "RegExp", "Map", "Set", "WeakMap", "WeakSet", "Symbol", "BigInt", "Reflect", "Proxy", "Intl",
               "window", "document", "globalThis", "process", "require", "module", "exports", "setTimeout",
               "clearTimeout", "setInterval", "clearInterval", "fetch", "URL", "URLSearchParams", "parseInt",
               "parseFloat", "isNaN", "encodeURIComponent", "decodeURIComponent", "atob", "btoa", "structuredClone",
               "queueMicrotask", "requestAnimationFrame", "localStorage", "sessionStorage", "navigator", "location",
               "history", "Response", "Request", "Headers", "FormData", "Blob", "File", "AbortController", "Event",
               "CustomEvent", "Buffer", "this", "super", "alert", "confirm", "Image", "crypto", "performance"}
# Methods of builtin types (dict.get, list.append, Array.map, Promise.then, ...): a member call by one of these names
# is never matched to the one repo method of that name.
_BUILTIN_METHODS = set().union(*(dir(t) for t in (dict, list, str, set, bytes, tuple, int, float, object))) | {
    "read", "write", "close", "open", "flush", "seek", "readline", "readlines", "exists", "mkdir", "unlink", "glob",
    "map", "filter", "forEach", "reduce", "push", "slice", "splice", "includes", "then", "catch", "finally", "some",
    "every", "find", "findIndex", "concat", "flat", "flatMap", "toString", "toFixed", "trim", "json", "text", "has",
    "set", "delete", "entries", "keys", "values", "assign", "freeze", "test", "exec", "match", "padStart", "padEnd",
    "toLowerCase", "toUpperCase", "localeCompare", "toISOString", "getTime", "preventDefault", "stopPropagation",
    "addEventListener", "removeEventListener", "querySelector", "querySelectorAll", "getElementById", "focus",
    "blur", "click", "scrollIntoView", "getItem", "setItem", "removeItem", "resolve", "reject", "all", "race",
    "length", "size", "add", "send", "emit", "on", "off", "subscribe", "unsubscribe", "next", "log", "warn", "error",
    "info", "debug", "now", "parse", "stringify", "floor", "ceil", "round", "max", "min", "abs", "random"}


def _stdlib_methods():
    """Method names of the standard library types code calls most (re matches, sqlite3 connections, paths, files,
    processes, threads, dates, containers, parsers, loggers, mocks): a member call by one of these names is far more
    often the library's than the one repo method of that name."""
    import argparse, datetime, decimal, io, logging, pathlib, queue, re as re_, socket, sqlite3 as sq, subprocess
    import threading, zipfile
    from unittest import mock
    types_ = [type(re_.match("", "")), type(re_.compile("")), sq.Connection, sq.Cursor, sq.Row, pathlib.Path,
              io.TextIOWrapper, io.BufferedReader, io.BytesIO, io.StringIO, subprocess.Popen, threading.Thread,
              type(threading.Lock()), threading.Event, datetime.datetime, datetime.date, datetime.timedelta,
              collections.Counter, collections.OrderedDict, collections.defaultdict, collections.deque,
              argparse.ArgumentParser, argparse.Namespace, logging.Logger, mock.Mock, mock.MagicMock, socket.socket,
              zipfile.ZipFile, queue.Queue, decimal.Decimal, type(hashlib.sha256()), random.Random, frozenset]
    out = set()
    for t in types_:
        out.update(n for n in dir(t) if not n.startswith("_"))
    return out


_PY_STOP = None  # _BUILTIN_METHODS | _stdlib_methods(), built on first use: importing mgraph stays cheap for every hook
_JS_STOP = _BUILTIN_METHODS | {
    "appendChild", "removeChild", "setAttribute", "getAttribute", "closest", "contains", "remove", "replace", "back",
    "forward", "refresh", "prefetch", "invalidate", "reset", "clear", "toggle", "setState", "getState", "dispatch",
    "render", "unmount"}  # DOM, router and React/store methods


def _family(path):
    return "py" if path.lower().endswith(".py") else "js"


def _external_names(r):
    """Local names a file binds to something outside the repo (an unresolved import): never matched by name."""
    out = set()
    for imp in r.imports:
        if imp.get("target"):
            continue
        for name, local in imp.get("names", []):
            if local and local != "*":
                out.add(local.split(".")[0])
    return out


def infer(results, refs):
    """(INFERRED edges, refs left) for member calls that import bindings left unresolved (`client.fetch_all()`,
    `?.render()`): a method name defined once in the whole repo, within the same language family, becomes an edge.
    Bare names never do: in Python and in ES modules a name no import binds is a local, a parameter or a builtin
    (star imports are already resolved by link()). Neither do JSX tags, builtin-type method names (get, map, then),
    dunders, receivers that are builtins or outside imports, and self/this/super (their class is known)."""
    global _PY_STOP
    if _PY_STOP is None:
        _PY_STOP = _BUILTIN_METHODS | _stdlib_methods()
    defs = collections.defaultdict(list)
    for path in sorted(results):
        fam = _family(path)
        top_classes = {n["id"] for n in results[path].nodes if n["kind"] == "class" and n["parent"] == path}
        for n in results[path].nodes:
            if n["kind"] == "method" and n["parent"] in top_classes:  # a class inside a function is out of reach
                defs[(fam, n["label"])].append(n["id"])
    ext = {p: _external_names(r) for p, r in results.items()}
    edges, left, seen = [], [], set()
    for ref in refs:
        path = ref["src"].split("::", 1)[0]
        fam, parts = _family(path), ref["name"].split(".")
        head, last = parts[0], parts[-1]
        names, stop = (_PY_NAMES, _PY_STOP) if fam == "py" else (_JS_GLOBALS, _JS_STOP)
        cands = []
        if ref["rel"] == "calls" and len(parts) > 1 and head not in ext.get(path, ()) and head not in names and \
                last and last not in stop and not (last.startswith("__") and last.endswith("__")):
            cands = defs.get((fam, last), [])
        if len(cands) == 1 and cands[0] != ref["src"] and (ref["src"], ref["rel"], cands[0]) not in seen:
            seen.add((ref["src"], ref["rel"], cands[0]))
            edges.append({"src": ref["src"], "dst": cands[0], "rel": ref["rel"], "conf": "INFERRED", "line": ref["line"]})
        else:
            left.append(ref)
    return edges, left


# ------------------------------------------------------------------ Louvain (adapted from Graphify's _louvain.py)

def louvain(n, edges, seed=42, resolution=1.0, threshold=1e-7, max_level=None):
    """Communities of nodes 0..n-1 for undirected (u, v[, w]) edges: networkx's louvain_communities step for step
    (after Graphify's integer-index port), seeded and deterministic. Returns lists of node indices, each sorted,
    largest community first (ties: smallest member)."""
    adj = [{} for _ in range(n)]
    for e in edges:
        u, v = e[0], e[1]
        w = e[2] if len(e) > 2 else 1
        if u == v:
            adj[u][u] = adj[u].get(u, 0) + w
            continue
        adj[u][v] = adj[u].get(v, 0) + w
        adj[v][u] = adj[v].get(u, 0) + w
    if not any(adj):
        return [[i] for i in range(n)]
    rng = random.Random(seed)
    deg0 = _degrees(adj)
    m = sum(deg0) / 2
    mod = _modularity(adj, range(n), [{i} for i in range(n)], resolution)
    labels = range(n)
    orig = list(range(n))
    com, inner, _ = _one_level(adj, labels, m, resolution, rng)
    improvement, last, levels = True, None, 0
    while improvement:
        orig = [com[c] for c in orig]
        last = (orig, len(inner))
        levels += 1
        if max_level is not None and levels >= max_level:
            break
        new_mod = _modularity(adj, labels, inner, resolution)
        if new_mod - mod <= threshold:
            break
        mod = new_mod
        adj = _aggregate(adj, com, len(inner))
        labels = range(len(inner))
        com, inner, improvement = _one_level(adj, labels, m, resolution, rng)
    final, count = last
    out = [[] for _ in range(count)]
    for i, c in enumerate(final):
        out[c].append(i)
    out = [sorted(c) for c in out if c]
    out.sort(key=lambda c: (-len(c), c[0]))
    return out


def _degrees(adj):
    return [sum(nb.values()) + (nb[i] if i in nb else 0) for i, nb in enumerate(adj)]


def _one_level(adj, labels, m, resolution, rng):
    n = len(adj)
    gamma = resolution / 2
    degrees = _degrees(adj)
    stot = list(degrees)
    nbrs = [[(v, w) for v, w in nb.items() if v != i] for i, nb in enumerate(adj)]
    node2com = list(range(n))
    inner = [{labels[i]} for i in range(n)]
    order = list(range(n))
    rng.shuffle(order)
    improvement, acc, moves = False, [None] * n, 1
    while moves > 0:
        moves = 0
        for u in order:
            u_com = node2com[u]
            touched = []
            for v, wt in nbrs[u]:
                c = node2com[v]
                a = acc[c]
                if a is None:
                    touched.append(c); acc[c] = 0.0 + wt
                else:
                    acc[c] = a + wt
            degree = degrees[u]
            stot[u_com] -= degree
            x = stot[u_com] * degree
            w_own = acc[u_com]
            if w_own is None:
                w_own = acc[u_com] = 0.0
                touched.append(u_com)
            best_gain, best_com = w_own * m - gamma * x, u_com
            for c in touched:
                gain = acc[c] * m - gamma * stot[c] * degree
                acc[c] = None
                if gain > best_gain:
                    best_gain, best_com = gain, c
            stot[best_com] += degree
            if best_com != u_com:
                lab = labels[u]
                inner[u_com].remove(lab); inner[best_com].add(lab)
                improvement = True; moves += 1
                node2com[u] = best_com
    renum, kept = [-1] * n, []
    for c, part in enumerate(inner):
        if part:
            renum[c] = len(kept); kept.append(part)
    return [renum[c] for c in node2com], kept, improvement


def _modularity(adj, labels, inner, resolution):
    deg = _degrees(adj)
    deg_sum = sum(deg)
    m = deg_sum / 2
    if m == 0:
        return 0
    norm = 1 / deg_sum ** 2
    idx = None if isinstance(labels, range) else {lab: i for i, lab in enumerate(labels)}
    total = 0
    for community in inner:
        ids = sorted(community) if idx is None else sorted(idx[u] for u in community)
        members, seen, lc = set(ids), set(), 0
        for i in ids:
            for v, w in adj[i].items():
                if v not in seen and v in members:
                    lc += w
            seen.add(i)
        ods = sum(deg[i] for i in ids)
        total += lc / m - resolution * ods * ods * norm
    return total


def _aggregate(adj, com, k):
    h = [{} for _ in range(k)]
    seen = set()
    for i, nb in enumerate(adj):
        ci = com[i]
        for j, w in nb.items():
            if j in seen:
                continue
            cj = com[j]
            h[ci][cj] = h[ci].get(cj, 0) + w
            if cj != ci:
                h[cj][ci] = h[ci][cj]
        seen.add(i)
    return h


def hub_names(g, comm):
    """{community: the label of its most connected member} (Graphify's label_communities_by_hub; ties by id)."""
    deg, label, best = _degrees_of(g), {n["id"]: n["label"] for n in g["nodes"]}, {}
    for nid in sorted(comm):
        c = comm[nid]
        if c not in best or (-deg[nid], nid) < (-deg[best[c]], best[c]):
            best[c] = nid
    return {str(c): label[nid] for c, nid in best.items()}


def cohesion(adj_sets, members):
    """Share of the possible pairs inside a community that are connected (Graphify's cohesion_score)."""
    n = len(members)
    if n <= 1:
        return 1.0
    ms = set(members)
    actual = sum(1 for u in ms for v in adj_sets[u] if v in ms and v != u) // 2
    return min(1.0, actual / (n * (n - 1) / 2))


def communities(node_ids, pairs):
    """{node id: community number} (0 = largest): Louvain (seed 42, threshold 1e-4, at most 10 levels, as Graphify
    runs it), then a second pass on a community above 25% of the graph (and 10+ nodes) or one of 50+ nodes with
    cohesion below 0.05. Ordered by size, then by member ids, so the same grouping always gets the same numbers."""
    ids = sorted(node_ids)
    index = {nid: i for i, nid in enumerate(ids)}
    und = sorted({tuple(sorted((index[a], index[b]))) for a, b in pairs if a in index and b in index and a != b})
    adj_sets = [set() for _ in ids]
    for u, v in und:
        adj_sets[u].add(v); adj_sets[v].add(u)
    first = louvain(len(ids), und, seed=42, threshold=1e-4, max_level=10)
    final = []
    for c in first:
        big = len(c) >= 10 and len(c) > 0.25 * len(ids)
        loose = len(c) >= 50 and cohesion(adj_sets, c) < 0.05
        if big or loose:
            local = {u: i for i, u in enumerate(c)}
            sub = [(local[u], local[v]) for u, v in und if u in local and v in local]
            parts = louvain(len(c), sub, seed=42, threshold=1e-4, max_level=10) if sub else [[i] for i in range(len(c))]
            if len(parts) > 1:
                final.extend([[c[i] for i in p] for p in parts]); continue
        final.append(c)
    final = [sorted(c) for c in final]
    final.sort(key=lambda c: (-len(c), c))
    return {ids[i]: cid for cid, c in enumerate(final) for i in c}


# ------------------------------------------------------------------ analysis and report

_NOISE_LABELS = {"constructor", "setUp", "tearDown", "setUpClass", "tearDownClass", "main"}
_IMPORT_RELS = ("imports", "imports_from", "re_exports")


def _degrees_of(g):
    deg = collections.Counter()
    for e in g["edges"]:
        deg[e["src"]] += 1; deg[e["dst"]] += 1
    return deg


def god_nodes(g, top=10):
    """The most connected definitions: file nodes, dunder methods and setup boilerplate left out."""
    deg, kind = _degrees_of(g), {n["id"]: n for n in g["nodes"]}
    out = [(d, nid) for nid, d in deg.items() if kind[nid]["kind"] != "file" and
           kind[nid]["label"] not in _NOISE_LABELS and not (kind[nid]["label"].startswith("__") and kind[nid]["label"].endswith("__"))]
    out.sort(key=lambda x: (-x[0], x[1]))
    return [(kind[nid], d) for d, nid in out[:top]]


def import_cycles(g, limit=10):
    """Import cycles between files, as file lists that start at their smallest path. Type-only, dynamic and lazy
    imports (inside a function or a conditional) make no cycle; they stay edges of the graph. Tarjan's strongly connected components (iterative), then one shortest cycle per component."""
    files = {n["id"] for n in g["nodes"] if n["kind"] == "file"}
    out_e = collections.defaultdict(set)
    for e in g["edges"]:
        if e["rel"] in _IMPORT_RELS and not e.get("type_only") and not e.get("lazy") and e["src"] in files and e["dst"] in files and e["src"] != e["dst"]:
            out_e[e["src"]].add(e["dst"])
    index, low, on, stack, comps, counter = {}, {}, set(), [], [], [0]
    for start in sorted(out_e):
        if start in index:
            continue
        work = [(start, iter(sorted(out_e[start])))]
        index[start] = low[start] = counter[0]; counter[0] += 1; stack.append(start); on.add(start)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter[0]; counter[0] += 1; stack.append(nxt); on.add(nxt)
                    work.append((nxt, iter(sorted(out_e.get(nxt, ())))))
                elif nxt in on:
                    low[v] = min(low[v], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop(); on.discard(w); comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    comps.append(sorted(comp))
    cycles = []
    for comp in sorted(comps):
        members, s = set(comp), comp[0]
        prev, queue = {s: None}, collections.deque([s])
        found = None
        while queue and found is None:
            v = queue.popleft()
            for w in sorted(out_e[v]):
                if w == s:
                    found = v; break
                if w in members and w not in prev:
                    prev[w] = v; queue.append(w)
        path = [s]
        v = found
        while v is not None and v != s:
            path.insert(1, v); v = prev[v]
        cycles.append(path + [s])
    return cycles[:limit]


def surprising(g, comm, top=5):
    """Cross-file edges between definitions, scored after Graphify's _surprise_score: INFERRED 2 / EXTRACTED 1,
    across top-level folders +2, across communities +1, a peripheral node (degree <= 2) to a hub (>= 5) +1."""
    deg, node = _degrees_of(g), {n["id"]: n for n in g["nodes"]}
    top_dir = lambda f: f.split("/", 1)[0] if "/" in f else "."  # noqa: E731
    out = []
    for e in g["edges"]:
        s, d = node[e["src"]], node[e["dst"]]
        if e["rel"] in ("contains", "method") or s["kind"] == "file" or d["kind"] == "file" or s["file"] == d["file"]:
            continue
        score, why = (2, ["inferred by name"]) if e["conf"] == "INFERRED" else (1, [])
        if top_dir(s["file"]) != top_dir(d["file"]):
            score += 2; why.append("across folders")
        if comm and comm.get(s["id"]) != comm.get(d["id"]):
            score += 1; why.append("across communities")
        if min(deg[s["id"]], deg[d["id"]]) <= 2 and max(deg[s["id"]], deg[d["id"]]) >= 5:
            score += 1; why.append("peripheral to hub")
        out.append((-score, e["src"], e["rel"], e["dst"], e, why))
    out.sort(key=lambda x: x[:4])
    return [(node[x[1]], x[4], node[x[3]], -x[0], x[5]) for x in out[:top]]


def _where(n):
    return "%s:%d" % (ident(n["file"], PATH_CAP), n["line"])


def _qual(n):
    return ident(n["id"].split("::", 1)[1] if "::" in n["id"] else n["label"], LABEL_CAP)


def render_report(project, g, comm, skipped_comm, rows, partial):
    """The markdown report: byte-stable for the same graph (no times, no absolute paths)."""
    L = ["# Code graph: " + ident(project), ""]
    langs = collections.Counter(r[1] for r in rows.values() if r[1] != "config")
    status = collections.Counter(r[5] for r in rows.values() if r[1] != "config")
    kinds = collections.Counter(n["kind"] for n in g["nodes"])
    conf = collections.Counter(e["conf"] for e in g["edges"])
    ne = max(1, len(g["edges"]))
    L += ["## Counts", "",
          "- Files: %d (%s)" % (sum(langs.values()), ", ".join("%s %d" % (k, v) for k, v in sorted(langs.items()))),
          "- File status: " + ", ".join("%s %d" % (k, v) for k, v in sorted(status.items())),
          "- Nodes: %d (%s)" % (len(g["nodes"]), ", ".join("%s %d" % (k, v) for k, v in sorted(kinds.items()))),
          "- Edges: %d, EXTRACTED %.1f%%, INFERRED %.1f%%" % (len(g["edges"]), 100.0 * conf["EXTRACTED"] / ne,
                                                           100.0 * conf["INFERRED"] / ne),
          "- Unresolved references (outside the repo or ambiguous): %d" % g["unresolved"]]
    if partial:
        L.append("- Partial build: " + show(partial))
    L += ["", "## God nodes", ""]
    gods = god_nodes(g)
    L += ["%d. `%s` (%s) %s, %d edges" % (i + 1, _qual(n), n["kind"], _where(n), d) for i, (n, d) in enumerate(gods)] \
        or ["(none)"]
    L += ["", "## Communities", ""]
    if skipped_comm:
        L.append(show(skipped_comm, LINE_CAP))
    elif comm:
        by = collections.defaultdict(list)
        for nid, c in comm.items():
            by[c].append(nid)
        deg, node = _degrees_of(g), {n["id"]: n for n in g["nodes"]}
        adj = collections.defaultdict(set)
        for e in g["edges"]:
            adj[e["src"]].add(e["dst"]); adj[e["dst"]].add(e["src"])
        shown = 0
        for c in sorted(by, key=lambda c: (-len(by[c]), c)):
            members = by[c]
            if len(members) < 2 or shown >= 15:
                continue
            hub = min(members, key=lambda x: (-deg[x], x))
            ms = set(members)
            coh = 1.0 if len(ms) <= 1 else min(1.0, (sum(1 for u in ms for v in adj[u] if v in ms and v != u) // 2) /
                                               (len(ms) * (len(ms) - 1) / 2))
            files = collections.Counter(node[m]["file"] for m in members).most_common(3)
            L.append("- **%s** (%d nodes, cohesion %.2f): %s" % (ident(node[hub]["label"]), len(members), coh,
                                                                ", ".join(ident(f, PATH_CAP) for f, _ in files)))
            shown += 1
        L += [] if shown else ["(none with two or more members)"]
    L += ["", "## Import cycles", ""]
    cyc = import_cycles(g)
    L += ["- " + " -> ".join(ident(f, PATH_CAP) for f in c) for c in cyc] or ["(none)"]
    L += ["", "## Surprising connections", ""]
    sur = surprising(g, comm)
    L += ["- `%s` (%s) -[%s, %s]-> `%s` (%s): %s" % (_qual(s), _where(s), e["rel"], e["conf"], _qual(d), _where(d),
                                                     ", ".join(why) or "cross-file") for s, e, d, _, why in sur] \
        or ["(none)"]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ reading

def _read(project, data_dir, root=None):
    p = db_path(project, data_dir, root)
    if not p.exists():
        return None
    try:
        return connect(p, readonly=True)
    except sqlite3.Error:
        return None


def report(project, data_dir=None, root=None):
    db = _read(project, data_dir, root)
    if db is None:
        return ""
    try:
        return _meta(db, "report", "") or ""
    finally:
        db.close()


def _node_row(r):
    return {"id": r[0], "kind": r[1], "label": r[2], "file": r[3], "line": r[4], "end_line": r[5], "parent": r[6],
            "community": r[7]}


_NODE_COLS = "id, kind, label, file, line, end_line, parent, community"


def _find(db, name, limit=5):
    """Nodes a name means: exact label, then an id or a qualified-name ending, then the label in any case."""
    q = lambda sql, *a: [_node_row(r) for r in db.execute("SELECT %s FROM nodes WHERE %s ORDER BY id LIMIT 50" %  # noqa: E731
                                                            (_NODE_COLS, sql), a)]
    rank = {"class": 0, "function": 1, "method": 2, "interface": 3, "type": 4, "enum": 5, "variable": 6, "file": 7}
    for hits in (q("label = ?", name), q("id = ? OR id LIKE ? ESCAPE '\\'", name,
                                          "%::" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")),
                 q("label = ? COLLATE NOCASE", name), q("id LIKE ? ESCAPE '\\'", "%." + name.replace("\\", "\\\\")
                                                           .replace("%", "\\%").replace("_", "\\_"))):
        if hits:
            return sorted(hits, key=lambda n: (rank.get(n["kind"], 9), n["id"]))[:limit]
    if "." in name:  # module-qualified: models.helper, mstate.read_text, lib/db.getItem
        head, last = name.rsplit(".", 1)
        esc = head.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        hits = q("label = ? AND (file LIKE ? ESCAPE '\\' OR file LIKE ? ESCAPE '\\')", last, esc + ".%", "%/" + esc + ".%")
        return sorted(hits, key=lambda n: (rank.get(n["kind"], 9), n["id"]))[:limit]
    return []


def explain(project, name, data_dir=None, note_label=None, root=None):
    """Lines about NAME: where it is defined, its callers and callees, importers, bases and subclasses, members,
    community and, with `note_label` (note path -> the name to show, or None to leave it out), the memory notes
    linked to it. [] when the graph or the name is unknown."""
    db = _read(project, data_dir, root)
    if db is None:
        return []
    try:
        nodes = _find(db, name)
        out = []
        for n in nodes:
            out += _explain_one(db, n, note_label)
        return out
    except sqlite3.Error:
        return []
    finally:
        db.close()


def _explain_one(db, n, note_label=None):
    by_id = lambda nid: db.execute("SELECT %s FROM nodes WHERE id=?" % _NODE_COLS, (nid,)).fetchone()  # noqa: E731
    lines = ["%s %s  %s" % (n["kind"], _qual(n), _where(n))]
    if n["parent"] and n["parent"] != n["file"]:
        p = by_id(n["parent"])
        if p:
            lines.append("  in: %s %s" % (p[1], _qual(_node_row(p))))
    if n["community"] is not None:
        hub = json.loads(_meta(db, "hubs", "{}") or "{}").get(str(n["community"]))
        lines.append("  community %d" % n["community"] + (" (hub %s)" % ident(hub) if hub else ""))

    def section(title, sql, args, other):
        rows = db.execute(sql, args).fetchall()
        if not rows:
            return
        lines.append("  %s (%d):" % (title, len(rows)))
        for r in rows[:15]:
            o = by_id(r[0])
            if o is None:
                continue
            on = _node_row(o)
            tag = "" if r[2] == "EXTRACTED" else " [%s]" % r[2]
            lines.append("    %s %s  %s%s" % (on["kind"], _qual(on), "%s:%d" % (ident(on["file"], PATH_CAP), r[1]), tag))
        if len(rows) > 15:
            lines.append("    (+%d more)" % (len(rows) - 15))
    nid = n["id"]
    section("callers", "SELECT src, line, conf FROM edges WHERE dst=? AND rel IN ('calls','renders') ORDER BY src",
            (nid,), "src")
    section("calls", "SELECT dst, line, conf FROM edges WHERE src=? AND rel IN ('calls','renders') ORDER BY dst",
            (nid,), "dst")
    if n["kind"] == "file":
        section("imports", "SELECT dst, line, conf FROM edges WHERE src=? AND rel IN ('imports','imports_from',"
                "'re_exports','dynamic_import') AND dst NOT LIKE '%::%' ORDER BY dst", (nid,), "dst")
    section("imported by", "SELECT src, line, conf FROM edges WHERE dst=? AND rel IN ('imports','imports_from',"
            "'re_exports','dynamic_import') ORDER BY src", (nid,), "src")
    section("inherits", "SELECT dst, line, conf FROM edges WHERE src=? AND rel IN ('inherits','implements') "
            "ORDER BY dst", (nid,), "dst")
    section("subclasses", "SELECT src, line, conf FROM edges WHERE dst=? AND rel IN ('inherits','implements') "
            "ORDER BY src", (nid,), "src")
    section("contains", "SELECT dst, line, conf FROM edges WHERE src=? AND rel IN ('contains','method') "
            "ORDER BY dst", (nid,), "dst")
    if note_label is not None:
        shown = []
        for note_path, how in db.execute("SELECT note_path, how FROM note_links WHERE node_id=? ORDER BY note_path, how",
                                         (nid,)):
            label = note_label(note_path)
            if label:
                shown.append("    %s (%s)" % (show(label), show(how)))
        if shown:
            lines.append("  memory notes (%d):" % len(shown))
            lines += shown[:15] + (["    (+%d more)" % (len(shown) - 15)] if len(shown) > 15 else [])
    return [show(x, LINE_CAP) for x in lines]


def path(project, a, b, data_dir=None, root=None):
    """The shortest path from A to B (calls, renders, imports, inherits; either direction), at most 8 hops, one line
    per hop with its confidence; the weakest hop is the path's confidence. [] when there is none."""
    db = _read(project, data_dir, root)
    if db is None:
        return []
    try:
        sa, sb = _find(db, a, 1), _find(db, b, 1)
        if not sa or not sb:
            return []
        start, goal = sa[0]["id"], sb[0]["id"]
        adj = collections.defaultdict(list)
        for s, d, rel, conf, line in db.execute("SELECT src, dst, rel, conf, line FROM edges WHERE rel NOT IN "
                                                "('contains','method') ORDER BY src, dst, rel"):
            adj[s].append((d, rel, conf, line, "->")); adj[d].append((s, rel, conf, line, "<-"))
        prev, queue, depth = {start: None}, collections.deque([start]), {start: 0}
        while queue and goal not in prev:
            v = queue.popleft()
            if depth[v] >= 8:
                continue
            for w, rel, conf, line, way in adj[v]:
                if w not in prev:
                    prev[w] = (v, rel, conf, line, way); depth[w] = depth[v] + 1; queue.append(w)
        if goal not in prev:
            return []
        hops, v = [], goal
        while prev[v] is not None:
            u, rel, conf, line, way = prev[v]
            hops.insert(0, (u, v, rel, conf, way)); v = u
        get = lambda nid: _node_row(db.execute("SELECT %s FROM nodes WHERE id=?" % _NODE_COLS, (nid,)).fetchone())  # noqa: E731
        out = []
        for u, v, rel, conf, way in hops:
            nu, nv = get(u), get(v)
            arrow = "-[%s %s]->" % (rel, conf) if way == "->" else "<-[%s %s]-" % (rel, conf)
            out.append(show("%s (%s) %s %s (%s)" % (_qual(nu), _where(nu), arrow, _qual(nv), _where(nv)), LINE_CAP))
        weakest = "INFERRED" if any(h[3] == "INFERRED" for h in hops) else "EXTRACTED"
        out.append("%d hop%s; weakest: %s" % (len(hops), "" if len(hops) == 1 else "s", weakest))
        return out
    except sqlite3.Error:
        return []
    finally:
        db.close()


def status(data_dir=None):
    """One row per graph: project, files, nodes, edges, age, partial, skipped/error counts, version state."""
    import mversion
    rows = []
    d = graphs_dir(data_dir)
    if not d.is_dir():
        return rows
    for p in sorted(d.glob("*.db")):
        row = {"name": p.stem, "path": str(p)}
        try:
            db = connect(p, readonly=True)
        except sqlite3.Error as err:
            row["state"] = "unreadable (%s)" % type(err).__name__; rows.append(row); continue
        try:
            v = _version(db)
            row["state"] = "current" if v == mversion.CURRENT["graph"] else "newer" if v and v > mversion.CURRENT["graph"] \
                else "older"
            row["project"] = _meta(db, "project", p.stem)
            st = dict(db.execute("SELECT status, COUNT(*) FROM files WHERE lang != 'config' GROUP BY status").fetchall())
            row.update(files=sum(st.values()), skipped=sum(v2 for k, v2 in st.items() if k.startswith("skipped")),
                       errors=st.get("error", 0), nodes=db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0],
                       edges=db.execute("SELECT COUNT(*) FROM edges").fetchone()[0],
                       partial=_meta(db, "partial", "") or "", built_ns=int(_meta(db, "built_ns", "0") or 0),
                       attempt_ns=int(_meta(db, "attempt_ns", "0") or 0))
        except (sqlite3.Error, Refused, ValueError) as err:
            row["state"] = "unreadable (%s)" % type(err).__name__
        finally:
            db.close()
        rows.append(row)
    return rows


_TICKED = re.compile(r"`([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)(?:\(\))?`")


def note_links(root, notes, db):
    """[(note path, node id, how)] for notes [(path, text)]: 'cites' when a note cites a file of the graph (as
    mind.cited_files reads citations), 'names' when it names a backticked identifier (`helper`, `helper()`,
    `Store.load`) that exactly one definition carries. Only paths and ids are kept, never note text."""
    import mind
    files = {r[0] for r in db.execute("SELECT id FROM nodes WHERE kind='file'")}
    lower = {f.lower(): f for f in sorted(files)}
    root = Path(root)
    out = set()
    for note_path, text in notes:
        for kind, cited in mind.cited_files(text):
            rel = _cited_rel(root, kind, cited)
            if rel is None:
                continue
            hit = rel if rel in files else lower.get(rel.lower())
            if hit:
                out.add((str(note_path), hit, "cites"))
        for name in dict.fromkeys(_TICKED.findall(text)):
            if "." in name:
                rows = db.execute("SELECT id FROM nodes WHERE id LIKE ? ESCAPE '\\' LIMIT 2",
                                  ("%::" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"),)).fetchall()
            else:
                rows = db.execute("SELECT id FROM nodes WHERE label=? AND kind != 'file' LIMIT 2", (name,)).fetchall()
            if len(rows) == 1:
                out.add((str(note_path), rows[0][0], "names"))
    return sorted(out)


def link_notes(root, project, notes, data_dir=None):
    """Replace a graph's note links with those of `notes` (the caller passes approved notes only). The number of
    links, or None when the graph is missing, busy for over 10 s or not writable."""
    import mplatform
    p = db_path(project, data_dir, root)
    if not p.exists():
        return None
    try:
        with mplatform.lock(p.with_suffix(".lock"), blocking=True, timeout=10) as held:
            if not held:
                return None
            db, _ = _open_write(p)
            try:
                links = note_links(root, notes, db)
                with db:
                    db.execute("DELETE FROM note_links")
                    db.executemany("INSERT INTO note_links VALUES (?,?,?)", links)
                return len(links)
            finally:
                db.close()
    except (Refused, OSError, sqlite3.Error):
        return None


def card_line(project, data_dir=None, root=None):
    """The project card's line (SessionStart), or "" when the project has no graph."""
    db = _read(project, data_dir, root)
    if db is None:
        return ""
    try:
        files = db.execute("SELECT COUNT(*) FROM files WHERE lang != 'config'").fetchone()[0]
        nodes = db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        built = int(_meta(db, "built_ns", "0") or 0)
        return "Code graph: %d files, %d symbols, built %s. Ask: `mind graph explain NAME` / MCP graph_explain" % (
            files, nodes, _age(built))
    except (sqlite3.Error, ValueError):
        return ""
    finally:
        db.close()


def graph_root(project, data_dir=None, root=None):
    """The project folder a graph was built from (meta 'root'), or None."""
    db = _read(project, data_dir, root)
    if db is None:
        return None
    try:
        return _meta(db, "root") or None
    finally:
        db.close()


def cli_note_label(cfg, folder=None, project=None):
    """note path -> the name `mind graph explain` shows: the file name; a waiting note (written outside keepsake, not
    approved) only by mstate.held_name; a missing note not at all. None (no notes section) when auto memory is off
    for the graph's project folder (review round 1 minor 3: not the shell's folder), or, without one, for this shell,
    and while memory is paused for everything or for this project (review round 2 minor 2)."""
    import mapproved, mindex, mstate
    if mstate.paused("recall", project, None, log=False):
        return None
    if mindex.auto_memory_off(folder if folder is not None else os.getcwd()):
        return None
    view = mapproved.View(cfg)

    def label(p):
        if not Path(p).is_file():
            return None
        return ident(mstate.held_name(p)) + " (waiting for approval)" if view.waiting(p) else ident(Path(p).name)
    return label


def approved_notes(cfg, project, root):
    """[(path, text)] of the project's memory notes that are approved; [] when auto memory is off for its folder."""
    import mapproved, mind, mindex, mstate
    if mindex.auto_memory_off(str(root)):
        return []
    view, out = mapproved.View(cfg), []
    for f in mind.project_notes(cfg, project):
        if view.waiting(f):
            continue
        try:
            out.append((f, mstate.read_text(f, encoding="utf-8", errors="replace")))
        except OSError:
            pass
    return out


def _cited_rel(root, kind, cited):
    """A citation mind.cited_files read, as a repo-relative POSIX path (None when it is outside the repo)."""
    p = Path(os.path.expanduser(cited))
    if kind == "rel" and not p.is_absolute():
        return posixpath.normpath(cited)
    try:
        return p.resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError, RuntimeError):
        return None


def _graph_file(db, rel):
    """The graph's file node for a repo path (any case), or None."""
    row = db.execute("SELECT id FROM nodes WHERE id=? AND kind='file'", (rel,)).fetchone() or \
        db.execute("SELECT id FROM nodes WHERE id=? COLLATE NOCASE AND kind='file' ORDER BY id LIMIT 1", (rel,)).fetchone()
    return row[0] if row else None


def code_lines(project, data_dir, root, texts, deadline, rel_ok=None):
    """Step 10, the recall hook's code line: for each note text, (file, "code: FILE defines A, B, C…; imported by X,
    Y…") for the first file it cites that the graph knows, else None. A relative citation counts only where
    rel_ok[i] is true (the note belongs to this project: review round 1 minor 2); an absolute one inside the repo
    always. Names and paths only, through show(). Nothing
    more once `deadline` (time.perf_counter) has passed; nothing at all when the graph is missing or unreadable."""
    import mind
    out = [None] * len(texts)
    if time.perf_counter() >= deadline:
        return out
    db = _read(project, data_dir, root)
    if db is None:
        return out
    try:
        for i, text in enumerate(texts):
            if time.perf_counter() >= deadline:
                break
            f = None
            for kind, cited in mind.cited_files(text or ""):
                if kind == "rel" and rel_ok is not None and not rel_ok[i]:
                    continue
                rel = _cited_rel(root, kind, cited)
                f = _graph_file(db, rel) if rel else None
                if f:
                    break
            if not f:
                continue
            defs = [r[0] for r in db.execute(
                "SELECT n.label FROM nodes n WHERE n.parent=? AND n.kind != 'file' ORDER BY (SELECT COUNT(*) FROM edges e "
                "WHERE e.dst=n.id AND e.rel IN ('calls','renders','imports','re_exports','inherits')) DESC, n.line LIMIT 4",
                (f,))]
            users = [r[0] for r in db.execute(
                "SELECT DISTINCT src FROM edges WHERE dst=? AND src NOT LIKE '%::%' AND rel IN ('imports','imports_from',"
                "'re_exports','dynamic_import') ORDER BY src LIMIT 4", (f,))]
            if not defs and not users:
                continue
            parts = []
            if defs:
                parts.append("defines " + ", ".join(ident(d, 40) for d in defs[:3]) + ("\u2026" if len(defs) > 3 else ""))
            if users:
                parts.append("imported by " + ", ".join(ident(u, 60) for u in users[:3]) + ("\u2026" if len(users) > 3 else ""))
            out[i] = (f, show("code: %s %s" % (ident(f, 60), "; ".join(parts)), 240))
        return out
    except sqlite3.Error:
        return out
    finally:
        db.close()


def status_lines(data_dir=None):
    """`mind graph status`: one line per graph. A partial graph says when session start may rebuild it."""
    out = []
    for r in status(data_dir):
        if "files" not in r:
            out.append("%s: %s" % (ident(r.get("project", r["name"])), show(r["state"], LINE_CAP))); continue
        wait = ""
        since = r["attempt_ns"] or (r["built_ns"] if r["partial"] else 0)
        if since:
            left = (since + AUTO_BACKOFF_NS - time.time_ns()) / 1e9
            wait = "; next automatic build %s" % ("in %dh%02dm" % (left // 3600, left % 3600 // 60) if left > 0
                                                  else "at the next session start")
        if r["attempt_ns"]:
            wait = "; the last build did not finish (started %s)%s" % (_age(r["attempt_ns"]), wait)
        extra = "".join([", %d skipped" % r["skipped"] if r["skipped"] else "", ", %d errors" % r["errors"]
                         if r["errors"] else "", ", partial: " + show(r["partial"]) if r["partial"] else "", wait,
                         "" if r["state"] == "current" else ", " + r["state"]])
        out.append("%s: %d files, %d symbols, %d edges, built %s%s" % (ident(r["project"]), r["files"], r["nodes"],
                                                                      r["edges"], _age(r["built_ns"]), extra))
    return out


def forget(project, data_dir=None, root=None):
    """Delete a project's graph (and its WAL files and lock): the one of folder `root`, else every graph of that name
    (and a file named exactly so, as `mind graph status` lists it). True when there was one."""
    g, base = graphs_dir(data_dir), safe_name(project)
    ps = [db_path(project, data_dir, root)] if root is not None else \
        (sorted(g.glob(base + "-" + "[0-9a-f]" * 8 + ".db")) + [g / (base + ".db")] if g.is_dir() else [])
    had = False
    for p in ps:
        had = had or p.exists()
        _drop(p)
        try:
            os.unlink(str(p.with_suffix(".lock")))
        except FileNotFoundError:
            pass
    return had


def doctor_issues(cfg=None):
    """(level, message) for graphs this keepsake cannot write: a newer data version or an unreadable file."""
    out = []
    for r in status(getattr(cfg, "data_dir", None) if cfg is not None else None):
        name = ident(r.get("project", r["name"]))
        if r["state"] == "newer":
            out.append(("warn", "code graph %s (%s) is newer than this keepsake; it is read but not rebuilt "
                                "(upgrade keepsake, or `mind graph forget %s`)" % (name, show(r["path"], PATH_CAP), r["name"])))
        elif r["state"].startswith("unreadable"):
            out.append(("warn", "code graph %s (%s) is %s; `mind graph forget %s` and build it again"
                        % (name, show(r["path"], PATH_CAP), r["state"], r["name"])))
    return out


# ------------------------------------------------------------------ CLI (`mind graph ...`)

def _project_dir(cfg, name):
    """The folder of a project known by name: the one this shell is in when it has that name (review round 1 minor
    5), else <project root>/<name> under the first root that has it (any case)."""
    import mind
    try:
        at = mind.repo_at(cfg, os.getcwd())
    except (OSError, ValueError):
        at = None
    if at and at[1].lower() == str(name).lower():
        return at[0] / at[1]
    for root in getattr(cfg, "roots", []) or []:
        root = Path(root)
        cand = root / name  # a project folder may be a symlink (round 2 minor 6); the walk inside it follows none
        if cand.is_dir():
            return cand
        try:
            for d in root.iterdir():
                if d.name.lower() == name.lower() and d.is_dir():
                    return d
        except OSError:
            pass
    return None


def _here(cfg):
    import mind
    at = mind.repo_at(cfg, os.getcwd())
    return at[1] if at else None


def _age(ns):
    if not ns:
        return "never"
    s = max(0, time.time() - ns / 1e9)
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= size:
            return "%d%s ago" % (s // size, unit)
    return "just now"


def run(cfg, a):
    """`mind graph ...`: exit 0 on success (and when another build is running), 1 on a problem."""
    data = getattr(cfg, "data_dir", None)
    act = a.action
    if act == "build":
        if a.path:
            root = Path(a.path).expanduser()
            if not root.is_dir():
                print("not a folder: " + show(str(root), PATH_CAP)); return 1
            root, project = root.resolve(), root.resolve().name
        else:
            project = a.project or _here(cfg)
            if not project:
                print("which project? `mind graph build PROJECT`, or run it inside a project folder"); return 1
            root = _project_dir(cfg, project)
            if root is None:
                print("no project folder named %s under the project roots (`mind graph build --path DIR`)" % ident(project))
                return 1
            project = root.resolve().name  # the same name the session start and the card use
        dog = watchdog(MAX_SECONDS + 60)  # the budgets stop a build at MAX_SECONDS; this ends anything they miss
        try:
            r = build(root, project, data_dir=data, full=a.full, auto=getattr(a, "auto", False))
            if r["status"] in ("built", "unchanged"):
                r["notes"] = link_notes(root, project, approved_notes(cfg, project, root), data)
        finally:
            dog.cancel()
        if r["status"] == "busy":
            print("another graph build of %s is in progress" % ident(project)); return 0
        if r["status"] == "skipped":
            print("graph of %s not rebuilt: %s" % (ident(project), show(r["reason"], LINE_CAP))); return 0
        if r["status"] == "refused":
            print("graph of %s not built: %s" % (ident(project), show(r.get("reason", ""), LINE_CAP))); return 1
        print("graph %s: %d files, %d symbols, %d edges, %s (%d parsed, %.2f s)%s" % (
            ident(project), r["files"], r["nodes"], r["edges"], r["status"], r["parsed"], r["seconds"],
            "; partial: " + show(r["partial"]) if r["partial"] else ""))
        return 0
    if act == "status":
        print("\n".join(status_lines(data)) or "no code graphs yet (`mind graph build PROJECT`)")
        return 0
    if act == "forget":
        print(("forgot the code graph of %s" if forget(a.project, data) else "no code graph of %s") % ident(a.project))
        return 0
    project = a.project if act == "report" else (a.project or _here(cfg))
    if not project:
        print("which project? add -p PROJECT, or run it inside a project folder"); return 1
    root = _project_dir(cfg, project)  # its folder (the one this shell is in first); else the one graph of that name
    if root is not None and db_path(root.resolve().name, data, root).exists():
        project = root.resolve().name  # graphs are named after the resolved folder (round 2 minor 6)
    else:
        root = None
    if not db_path(project, data, root).exists():
        print("no code graph of %s yet (`mind graph build %s`)" % (ident(project), ident(project))); return 1
    if act == "report":
        text = report(project, data, root)
        print(text.rstrip("\n") if text else "the graph of %s has no report" % ident(project))
        return 0 if text else 1
    if act == "explain":
        folder = root if root is not None else graph_root(project, data)  # review round 1 minor 3: the graph's folder
        lines = explain(project, a.name, data, note_label=cli_note_label(cfg, str(Path(folder).resolve()) if folder else None,
                                                                       project),
                        root=root)
        print("\n".join(lines) if lines else "nothing named %s in the graph of %s" % (ident(a.name), ident(project)))
        return 0 if lines else 1
    if act == "path":
        lines = path(project, a.a, a.b, data, root)
        print("\n".join(lines) if lines else "no path from %s to %s within 8 hops" % (ident(a.a), ident(a.b)))
        return 0 if lines else 1
    return 1
