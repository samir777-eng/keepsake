"""Code graph extraction (B25, approach (a): pure stdlib).

One seam: extract(relpath, text, ctx) -> FileResult, dispatched by extension, so a tree-sitter backend could plug in
later without changing what consumes the results.
- Python through `ast` only: project code is parsed, never imported or run.
- TS/TSX/JS/JSX/MJS/CJS through a hand-written lexer (strings, template literals with nested ${}, comments, regex
  literals against division, JSX, bracket depth) and a small declaration/call parser over its tokens.
- link(results) resolves what import bindings make explicit across files (from-imports, module attributes, TS named,
  default and namespace imports, re-export barrels, Python __init__ re-exports, inherited methods). Resolution by a
  unique name anywhere in the repo (INFERRED) is not done here (plan step 5).
Stored: names, kinds, repo-relative paths, line numbers, import specifiers. Never comments, docstrings or other string
literals (approved decision 4). Every stored name passes _clean (controls and bidi marks drawn as <U+XXXX>, capped)."""
import ast, json, posixpath, re, sys, unicodedata, urllib.parse

MAX_SYMBOLS = MAX_REFS = 20_000  # per file (review round 1 I4): more definitions or call sites is generated code
MAX_BYTES = 1_000_000  # per-file budgets (plan §3): a bigger file or a longer (minified) line is skipped, never parsed
MAX_LINE = 5000
LABEL_MAX, SPEC_MAX = 80, 160
JS_EXTS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
JSX_EXTS = (".tsx", ".jsx", ".js")
CONFIG_NAMES = ("tsconfig.json", "jsconfig.json")
NEXT_ROUTE_FILES = ("page", "layout", "route", "loading", "error", "not-found", "template", "default", "global-error")
_CONFIG_FILE = re.compile(r"(?:ts|js)config[\w.-]*\.json$", re.I)  # tsconfig.json and the configs it extends
_UNSAFE = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def _clean(s, cap=LABEL_MAX):
    """A name safe to store and show: control, format (bidi) and line/paragraph separator characters drawn as <U+XXXX>,
    capped at `cap` characters."""
    s = str(s)
    if not (s.isascii() and s.isprintable()):
        s = "".join("<U+%04X>" % ord(c) if unicodedata.category(c) in _UNSAFE else c for c in s)
    return s[:cap]


def _spec_shown(spec):
    """An import specifier as stored and shown: a URL-like one (scheme:// or //host) without user, password, query
    or fragment (review round 1 minor 10: a pasted token never reaches the graph)."""
    if "://" not in spec and not spec.startswith("//"):
        return spec
    try:
        u = urllib.parse.urlsplit(spec)
        host = u.hostname or ""
        port = u.port
    except ValueError:
        return spec.split("@")[-1].split("?")[0].split("#")[0]
    return urllib.parse.urlunsplit((u.scheme, host + (":%d" % port if port else ""), u.path, "", ""))


def _ext(path):
    base = path.rsplit("/", 1)[-1].lower()
    return base[base.rfind("."):] if "." in base else ""


class Ctx:
    """What one file's extraction may know about the repo: its file list (repo-relative POSIX paths) and the
    tsconfig.json / jsconfig.json texts in it (read as JSONC; `extends` followed only inside the repo). `nocase`
    (default: on macOS and Windows, whose file systems ignore case) matches import paths to files in any case."""
    def __init__(self, files=(), configs=None, nocase=None):
        self.files = set(files)
        self.configs = dict(configs or {})
        self.nocase = sys.platform in ("darwin", "win32") if nocase is None else bool(nocase)
        self._lower = {}
        if self.nocase:
            for f in sorted(self.files):
                self._lower.setdefault(f.lower(), f)
        self._cfg_cache, self._dir_cache = {}, {}

    def has(self, p):
        """The repo file `p` names (its real spelling when matching ignores case), or None."""
        if p in self.files:
            return p
        return self._lower.get(p.lower()) if self.nocase else None

    # ---- Python modules
    def py_module(self, parts, importer, level=0):
        """The repo file for a module (`parts`, relative `level` dots from `importer`), or None. Absolute imports are
        tried from the import roots among the importer's folder and its parents, nearest first: a folder that is not a
        package (no __init__.py: a script folder, a source root such as src/, the repo root). Inside a package an
        absolute import never finds a sibling (no implicit relative imports), and no module resolves to itself."""
        if level:
            base = posixpath.dirname(importer)
            for _ in range(level - 1):
                if not base:
                    return None  # beyond the repo root
                base = posixpath.dirname(base)
            roots = [base]
        else:
            if not parts:
                return None
            roots, d = [], posixpath.dirname(importer)
            while True:
                if not d or not self.has(d + "/__init__.py"):
                    roots.append(d)
                if not d:
                    break
                d = posixpath.dirname(d)
        for root in roots:
            p = "/".join([x for x in [root] + list(parts) if x])
            for cand in ((p + ".py", p + "/__init__.py") if p else ("__init__.py",)):
                hit = self.has(cand)
                if hit and hit != importer:
                    return hit
        return None

    # ---- TS/JS specifiers
    def _config(self, path):
        if path in self._cfg_cache:
            return self._cfg_cache[path]
        chain, seen, cur = [], set(), path
        while cur and cur not in seen and len(seen) < 8:
            seen.add(cur)
            obj = read_jsonc(self.configs.get(cur, ""))
            if obj is None:
                break
            chain.append((cur, obj))
            ext = obj.get("extends")
            if isinstance(ext, list):
                ext = ext[0] if ext else None
            if not (isinstance(ext, str) and ext.startswith(".")):
                break  # a package config (node_modules) is never read
            nxt = _norm(posixpath.join(posixpath.dirname(cur), ext))
            if nxt is None:
                break
            cur = nxt if nxt.endswith(".json") else nxt + ".json"
        base_url = paths = paths_dir = None
        for cur, obj in reversed(chain):
            co = obj.get("compilerOptions")
            if not isinstance(co, dict):
                continue
            if isinstance(co.get("baseUrl"), str):
                base_url = _norm(posixpath.join(posixpath.dirname(cur), co["baseUrl"]))
            if isinstance(co.get("paths"), dict):
                paths, paths_dir = co["paths"], posixpath.dirname(cur)
        pats = []
        for key, targets in (paths or {}).items():
            if not isinstance(key, str) or not isinstance(targets, list) or key.count("*") > 1:
                continue
            pre, star, suf = key.partition("*")
            pats.append((pre, suf, bool(star), [t for t in targets if isinstance(t, str)]))
        pats.sort(key=lambda p: (-len(p[0]), -len(p[1])))
        cfg = {"base_url": base_url, "paths": pats, "paths_base": base_url if base_url is not None else paths_dir}
        self._cfg_cache[path] = cfg
        return cfg

    def ts_config(self, importer):
        """The nearest tsconfig/jsconfig of `importer`, parsed (cached per folder), or None."""
        d = posixpath.dirname(importer)
        if d in self._dir_cache:
            return self._dir_cache[d]
        found, cur = None, d
        while True:
            for name in CONFIG_NAMES:
                p = (cur + "/" + name) if cur else name
                if p in self.configs:
                    found = self._config(p); break
            if found is not None or not cur:
                break
            cur = posixpath.dirname(cur)
        self._dir_cache[d] = found
        return found

    def js_probe(self, p):
        """The repo file an import path names, with the usual extension and index probing; None if none, or if the
        path leaves the repo."""
        if p is None:
            return None
        hit = self.has(p) if p else None
        if hit and _ext(hit) in JS_EXTS:
            return hit
        stem, ext = posixpath.splitext(p)
        for alt in {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}.get(ext.lower(), ()):
            hit = self.has(stem + alt)
            if hit:
                return hit
        for base in (p, (p + "/index") if p else "index"):
            for e in (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"):
                hit = self.has(base + e)
                if hit:
                    return hit
        return None

    def js_resolve(self, spec, importer):
        """The repo file an import specifier resolves to: relative, tsconfig `paths`, then `baseUrl`; None for
        packages and anything outside the repo."""
        if not spec:
            return None
        if spec.startswith("./") or spec.startswith("../") or spec in (".", ".."):
            return self.js_probe(_norm(posixpath.join(posixpath.dirname(importer), spec)))
        if spec.startswith("/") or "\\" in spec or ":" in spec.split("/")[0]:
            return None
        cfg = self.ts_config(importer)
        if not cfg:
            return None
        for pre, suf, star, targets in cfg["paths"]:
            if star:
                if not (spec.startswith(pre) and spec.endswith(suf) and len(spec) >= len(pre) + len(suf)):
                    continue
                mid = spec[len(pre):len(spec) - len(suf)]
            elif spec != pre:
                continue
            for t in targets:
                hit = self.js_probe(_norm(posixpath.join(cfg["paths_base"] or "", t.replace("*", mid, 1) if star else t)))
                if hit:
                    return hit
        if cfg["base_url"] is not None:
            return self.js_probe(_norm(posixpath.join(cfg["base_url"], spec)))
        return None


def _norm(p):
    """A repo-relative POSIX path, normalized; None when it leaves the repo."""
    p = posixpath.normpath(p) if p else "."
    if p == ".":
        return ""
    if p == ".." or p.startswith("../") or p.startswith("/"):
        return None
    return p


class _TooMany(Exception):
    """A file over MAX_SYMBOLS definitions or MAX_REFS call sites: skipped:refs, never kept half."""


class _Capped(list):
    def append(self, x):
        if len(self) >= MAX_REFS:
            raise _TooMany()
        list.append(self, x)


class FileResult:
    """One file's nodes, edges, unresolved references, imports, exports and attributes. Nodes: {id, kind, label, file,
    line, end_line, parent}; edges: {src, dst, rel, conf, line[, type_only]}; refs: {src, rel, name, line}, the names
    as written (callee, JSX tag, base class) for cross-file resolution."""
    def __init__(self, path, lang=None, status="ok", error=None):
        self.path, self.lang, self.status, self.error = path, lang, status, error
        self.nodes, self.edges, self.refs, self.imports, self.exports, self.attrs = [], [], [], [], [], {}
        self._ids, self._edge_at = {}, {}

    @classmethod
    def from_dict(cls, d):
        """A FileResult back from to_dict() (the graph store keeps one per file)."""
        r = cls(d["path"], d.get("lang"), d.get("status", "ok"), d.get("error"))
        r.nodes, r.edges, r.refs = list(d.get("nodes", [])), list(d.get("edges", [])), list(d.get("refs", []))
        r.imports, r.exports, r.attrs = list(d.get("imports", [])), list(d.get("exports", [])), dict(d.get("attrs", {}))
        r._ids = {n["id"]: n for n in r.nodes}
        r._edge_at = {(e["src"], e["rel"], e["dst"]): e for e in r.edges}
        return r

    def add_node(self, kind, qual, line, end_line, parent):
        if len(self.nodes) >= MAX_SYMBOLS:
            raise _TooMany()
        """The new node's id, or None when the id exists (redefinitions, overloads, property setters: first wins)."""
        nid = self.path + "::" + qual if qual else self.path
        if nid in self._ids:
            return None
        label = qual.rsplit(".", 1)[-1] if qual else self.path.rsplit("/", 1)[-1]
        node = {"id": nid, "kind": kind, "label": _clean(label), "file": self.path, "line": line,
                "end_line": max(line, end_line), "parent": parent}
        self._ids[nid] = node
        self.nodes.append(node)
        return nid

    def add_edge(self, src, rel, dst, line, type_only=False, lazy=False):
        """One edge per (src, rel, dst). type_only / lazy (an import inside a function or a conditional) stay only
        while every occurrence is one."""
        key = (src, rel, dst)
        e = self._edge_at.get(key)
        if e is not None:
            if e.get("type_only") and not type_only:
                del e["type_only"]  # a value import too: the edge is not type-only
            if e.get("lazy") and not lazy:
                del e["lazy"]  # a module-level import too
            return
        e = {"src": src, "dst": dst, "rel": rel, "conf": "EXTRACTED", "line": line}
        if type_only:
            e["type_only"] = True
        if lazy:
            e["lazy"] = True
        self._edge_at[key] = e
        self.edges.append(e)

    def add_ref(self, src, rel, name, line):
        self.refs.append({"src": src, "rel": rel, "name": _clean(name, SPEC_MAX), "line": line})

    def to_dict(self):
        return {"path": self.path, "lang": self.lang, "status": self.status, "error": self.error, "nodes": self.nodes,
                "edges": self.edges, "refs": self.refs, "imports": self.imports, "exports": self.exports,
                "attrs": self.attrs}


# ------------------------------------------------------------------ JSONC

def _strip_jsonc(text):
    """JSONC to JSON in two linear passes (review round 1 I3; a regular expression here was exponential on runs of
    /**/ comments): comments out (strings kept as they are), then commas right before ] or } out."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1]); i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            out.append(" "); i = n if j < 0 else j + 2
        else:
            j = i
            while j < n and text[j] not in '"/':
                j += 1
            if j == i:  # a lone "/"
                j = i + 1
            out.append(text[i:j]); i = j
    text, out, i, n = "".join(out), [], 0, None
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1]); i = j + 1
        elif c == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j >= n or text[j] not in "]}":
                out.append(",")
            i += 1
        else:
            out.append(c); i += 1
    return "".join(out)


def read_jsonc(text):
    """A tsconfig-style JSONC object (// and /* */ comments, trailing commas), or None."""
    try:
        obj = json.loads(_strip_jsonc(text))
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


# ------------------------------------------------------------------ dispatch

def extract(relpath, text, ctx=None):
    """The one seam: the FileResult for `text` at repo-relative POSIX `relpath`, dispatched by extension. Never raises:
    an unparseable file is status "error" with only its file node; budgets give "skipped:size", other extensions
    "skipped:lang"."""
    ctx = ctx if ctx is not None else Ctx([relpath])
    ext = _ext(relpath)
    lang = "python" if ext == ".py" else ext[1:] if ext in JS_EXTS else None
    if lang is None:
        return FileResult(relpath, None, "skipped:lang")
    if len(text) > MAX_BYTES or len(text.encode("utf-8", "replace")) > MAX_BYTES or \
            max(map(len, text.split("\n"))) > MAX_LINE:  # linear; a regex search here is quadratic near the limit
        return FileResult(relpath, lang, "skipped:size")
    res = FileResult(relpath, lang)
    lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    res.add_node("file", "", 1, max(1, lines), None)
    try:
        (_py if lang == "python" else _js)(res, text, ctx)
    except _TooMany:
        return FileResult(relpath, lang, "skipped:refs")
    except Exception as e:  # SyntaxError, RecursionError, MemoryError, ValueError, or a scanner bug: never the build
        bad = FileResult(relpath, lang, "error", type(e).__name__)
        bad.add_node("file", "", 1, max(1, lines), None)
        return bad
    return res


# ------------------------------------------------------------------ Python (ast)

class _Scope:
    __slots__ = ("id", "kind", "qual", "parent", "defs", "methods", "bases")

    def __init__(self, nid, kind, qual, parent):
        self.id, self.kind, self.qual, self.parent = nid, kind, qual, parent
        self.defs, self.methods, self.bases = {}, {}, []


def _py_name(f):
    """A call target or base class as written: `a.b.c`, or `?.c` when the chain starts at a call or subscript."""
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr); f = f.value
    if isinstance(f, ast.Name):
        parts.append(f.id)
    elif parts and isinstance(f, ast.Call) and isinstance(f.func, ast.Name) and f.func.id == "super":
        parts.append("super")
    elif parts:
        parts.append("?")
    else:
        return None
    return ".".join(reversed(parts))


def _is_type_checking(test):
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or \
        (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


def _py(res, text, ctx):
    tree = ast.parse(text, filename=res.path)
    path = res.path
    top = _Scope(path, "file", "", None)
    by_id = {path: top}
    sites = _Capped()  # (scope, name, rel, line); MAX_REFS at most
    stack = [(n, top, False, False) for n in reversed(tree.body)]  # (node, scope, TYPE_CHECKING, lazy)
    while stack:
        node, scope, tc, lazy = stack.pop()
        t = type(node)
        if t is ast.ClassDef or t is ast.FunctionDef or t is ast.AsyncFunctionDef:
            is_cls = t is ast.ClassDef
            qual = (scope.qual + "." if scope.qual else "") + node.name
            kind = "class" if is_cls else ("method" if scope.kind == "class" else "function")
            nid = res.add_node(kind, qual, node.lineno, getattr(node, "end_lineno", None) or node.lineno, scope.id)
            outer = [*node.decorator_list] + ([*node.bases, *[k.value for k in node.keywords]] if is_cls else
                                              [*node.args.defaults, *[d for d in node.args.kw_defaults if d]])
            if nid is None:  # a redefinition: its body still counts, inside the first definition's scope
                inner = by_id.get(path + "::" + qual, scope)
            else:
                res.add_edge(scope.id, "method" if kind == "method" else "contains", nid, node.lineno)
                inner = _Scope(nid, "class" if is_cls else "function", qual, scope)
                by_id[nid] = inner
                (scope.methods if kind == "method" else scope.defs)[node.name] = inner
                if is_cls:
                    for b in node.bases:
                        name = _py_name(b)
                        if name:
                            inner.bases.append(name)
                            sites.append((inner, name, "inherits", node.lineno))
            stack.extend((c, inner, tc, lazy or not is_cls) for c in reversed(node.body))
            stack.extend((c, scope, tc, lazy) for c in reversed(outer))
        elif t is ast.Import:
            for a in node.names:
                target = ctx.py_module(a.name.split("."), path)
                res.imports.append({"kind": "import", "spec": _clean(a.name, SPEC_MAX), "target": target,
                                    "names": [["*", a.asname or a.name]], "type_only": tc, "lazy": lazy, "line": node.lineno,
                                    "type_names": []})
                if target:
                    res.add_edge(path, "imports", target, node.lineno, tc, lazy)
        elif t is ast.ImportFrom:
            parts = node.module.split(".") if node.module else []
            if node.level and not node.module:
                target = ctx.py_module([], path, node.level)
            else:
                target = ctx.py_module(parts, path, node.level)
            names, subs = [], {}
            for a in node.names:
                names.append([a.name, a.asname or a.name])
                if a.name != "*":
                    sub = ctx.py_module(parts + [a.name], path, node.level) if (node.level or parts) else None
                    if sub and sub != target:
                        subs[a.asname or a.name] = sub
            res.imports.append({"kind": "from", "spec": _clean("." * node.level + (node.module or ""), SPEC_MAX),
                                "target": target, "names": names, "type_only": tc, "lazy": lazy, "line": node.lineno,
                                "type_names": [], "subs": subs})
            for tgt in [target] + sorted(set(subs.values())):
                if tgt:
                    res.add_edge(path, "imports_from", tgt, node.lineno, tc, lazy)
        elif t is ast.If and _is_type_checking(node.test):
            stack.extend((c, scope, tc, lazy) for c in reversed(node.orelse))
            stack.extend((c, scope, True, lazy) for c in reversed(node.body))
        elif t is ast.If:  # a conditional import is lazy
            stack.extend((c, scope, tc, True) for c in reversed(node.orelse))
            stack.extend((c, scope, tc, True) for c in reversed(node.body))
            stack.append((node.test, scope, tc, lazy))
        else:
            if t is ast.Call:
                name = _py_name(node.func)
                if name:
                    sites.append((scope, name, "calls", node.lineno))
            stack.extend((c, scope, tc, lazy) for c in reversed(list(ast.iter_child_nodes(node))))
    _resolve_local(res, sites, by_id)


def _lookup(scope, name):
    """The scope a bare name defines, Python/JS style: the current scope, then enclosing function scopes (class bodies
    are skipped), then the file."""
    s, first = scope, True
    while s is not None:
        if first or s.kind != "class":
            hit = s.defs.get(name)
            if hit is not None:
                return hit
        first = False
        s = s.parent
    return None


def _member(cls, name, by_id, depth=0):
    """A method or nested class of a class scope, looking through same-file base classes."""
    hit = cls.methods.get(name) or cls.defs.get(name)
    if hit is not None or depth > 10:
        return hit
    for b in cls.bases:
        base = _resolve_scope(cls.parent, b, by_id)
        if base is not None and base.kind == "class" and base is not cls:
            hit = _member(base, name, by_id, depth + 1)
            if hit is not None:
                return hit
    return None


def _resolve_scope(scope, name, by_id):
    parts = name.split(".")
    if parts[0] == "?":
        return None
    if parts[0] in ("self", "cls", "this", "super"):
        cls = _enclosing_class(scope)
        if cls is None or len(parts) != 2:
            return None
        if parts[0] != "super":
            return _member(cls, parts[1], by_id)
        for b in cls.bases:  # super().x: the bases only
            base = _resolve_scope(cls.parent, b, by_id)
            if base is not None and base.kind == "class" and base is not cls:
                hit = _member(base, parts[1], by_id)
                if hit is not None:
                    return hit
        return None
    cur = _lookup(scope, parts[0])
    for p in parts[1:]:
        if cur is None or cur.kind != "class":
            return None
        cur = _member(cur, p, by_id)
    return cur


def _enclosing_class(scope):
    s = scope
    while s is not None and s.kind != "file":
        if s.kind == "class":
            return s
        s = s.parent
    return None


def _resolve_local(res, sites, by_id):
    """Same-file edges for call sites and base classes; the rest become refs for link()."""
    for scope, name, rel, line in sites:
        src = scope.id
        if rel in ("inherits", "implements"):
            hit = _resolve_scope(scope.parent, name, by_id)
            ok = hit is not None and hit.kind in ("class", "type")  # Python bases are classes; TS also interfaces
        else:
            hit = _resolve_scope(scope, name, by_id)
            ok = hit is not None
        if ok:
            res.add_edge(src, rel, hit.id, line)
        else:
            res.add_ref(src, rel, name, line)


# ------------------------------------------------------------------ TS / JS lexer

_SKIP = re.compile(r"(?:\s+|//[^\n]*|/\*.*?(?:\*/|\Z))+", re.S)
_WORD = re.compile(r"(?P<id>(?:[^\W\d]|[$#]|\\u[0-9a-fA-F]{4}|\\u\{[0-9a-fA-F]+\})(?:[\w$]|\\u[0-9a-fA-F]{4}|\\u\{[0-9a-fA-F]+\})*)"
                   r"|(?P<num>\.?\d[\w.]*)|(?P<p>=>|\.\.\.|\?\.(?!\d)|[^\s\w])")
_STR = {"'": re.compile(r"'(?:[^'\\\n]|\\[\s\S])*'?"), '"': re.compile(r'"(?:[^"\\\n]|\\[\s\S])*"?')}
_TPL = re.compile(r"(?:[^`\\$]|\\[\s\S]|\$(?!\{))*")
_REGEX = re.compile(r"/(?![*/])(?:[^/\\\[\n]|\\[^\n]|\[(?:[^\]\\\n]|\\[^\n])*\])+/[A-Za-z]*")
_JSX_START = re.compile(r"<\s*(?:>|[A-Za-z_$])")
_GENERIC = re.compile(r"<\s*[A-Za-z_$][\w$]*\s*(?:,|extends\b)")
_JSX_NAME = re.compile(r"[\w$][\w$.:\-]*")
_JSX_TEXT = re.compile(r"[^<{]*")
_JSX_ATTR = re.compile(r"[^\s/>{\"'<=]+|[\s\S]")
_EXPR_KW = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else",
            "yield", "await", "default", "extends"}


def _lex(text, jsx):
    """Tokens as three parallel lists: types (id, num, str, re, p, jsx, jsxend, sep), values, lines. Strings keep their raw
    content (only import specifiers and directives are ever read from them); template literals and regex literals
    become single value tokens, with the tokens of `${}` expressions in between; JSX text is dropped, a JSX element
    gives one `jsx` token (its tag name) and its `{}` expressions."""
    tt, tv, tl = [], [], []
    n, i, line = len(text), 0, 1
    if text.startswith("#!"):
        i = text.find("\n")
        i = n if i < 0 else i
    stack = []  # what a closing brace returns to: "b" code, "t" template, ("a", depth) attributes, ("c", depth) children
    mode, jd, fresh = "code", 0, False

    def expr_ok():
        if fresh or not tt:
            return True
        t, v = tt[-1], tv[-1]
        if t == "id":
            return v in _EXPR_KW
        if t == "p":
            return v not in (")", "]")
        return t == "jsx"

    while i < n:
        if mode == "code":
            m = _SKIP.match(text, i)
            if m:
                line += text.count("\n", i, m.end()); i = m.end()
                continue
            c = text[i]
            if c == "'" or c == '"':
                m = _STR[c].match(text, i); j = m.end()
                tt.append("str"); tv.append(text[i + 1:j - 1] if j - i > 1 and text[j - 1] == c else text[i + 1:j]); tl.append(line)
                line += text.count("\n", i, j); i = j
            elif c == "`":
                mode, i = "tpl", i + 1
                tt.append("str"); tv.append(None); tl.append(line)
            elif c == "{":
                stack.append("b"); tt.append("p"); tv.append("{"); tl.append(line); i += 1
            elif c == "}":
                top = stack.pop() if stack else "b"
                i += 1
                if top == "b":
                    tt.append("p"); tv.append("}"); tl.append(line)
                else:  # the end of a ${} or JSX {} expression: a separator, so `{a}` then `(b)` never reads as a(b)
                    tt.append("sep"); tv.append(None); tl.append(line)
                    if top == "t":
                        mode = "tpl"
                    else:
                        mode, jd = ("attrs" if top[0] == "a" else "child"), top[1]
            elif c == "/" and expr_ok() and _REGEX.match(text, i):
                j = _REGEX.match(text, i).end()
                tt.append("re"); tv.append(None); tl.append(line); i = j
            elif c == "<" and jsx and expr_ok() and _JSX_START.match(text, i) and not _GENERIC.match(text, i):
                mode, jd = "tag", 0
                continue
            else:
                m = _WORD.match(text, i)
                if m is None:  # a character no token takes (a stray bidi mark, a non-ASCII symbol): dropped
                    i += 1
                    continue
                kind = m.lastgroup
                if kind == "p" and ord(c) > 127:  # a stray bidi mark or non-ASCII symbol: no token
                    i = m.end()
                    continue
                tt.append(kind); tv.append(m.group()); tl.append(line); i = m.end()
            fresh = False
        elif mode == "tpl":
            m = _TPL.match(text, i); j = m.end()
            line += text.count("\n", i, j); i = j
            if i >= n:
                break
            if text[i] == "`":
                mode, i = "code", i + 1
            else:  # ${
                stack.append("t"); mode, fresh, i = "code", True, i + 2
        elif mode == "tag":  # at a "<"
            i += 1
            m = _SKIP.match(text, i)
            if m:
                line += text.count("\n", i, m.end()); i = m.end()
            if i < n and text[i] == ">":
                jd, mode, i = jd + 1, "child", i + 1
            elif i < n and text[i] == "/":
                j = text.find(">", i)
                j = n if j < 0 else j + 1
                line += text.count("\n", i, j); i = j
                jd -= 1
                if jd <= 0:
                    mode = "code"; tt.append("jsxend"); tv.append(None); tl.append(line)
                else:
                    mode = "child"
            else:
                m = _JSX_NAME.match(text, i)
                if m:
                    tt.append("jsx"); tv.append(m.group()); tl.append(line); i = m.end()
                mode = "attrs"
        elif mode == "attrs":
            m = _SKIP.match(text, i)
            if m:
                line += text.count("\n", i, m.end()); i = m.end()
                continue
            c = text[i]
            if c == "/" and text.startswith("/>", i):
                i += 2
                if jd <= 0:
                    mode = "code"; tt.append("jsxend"); tv.append(None); tl.append(line)
                else:
                    mode = "child"
            elif c == ">":
                jd, mode, i = jd + 1, "child", i + 1
            elif c == "{":
                stack.append(("a", jd)); mode, fresh, i = "code", True, i + 1
            elif c == '"' or c == "'":
                j = text.find(c, i + 1)
                j = n if j < 0 else j + 1
                line += text.count("\n", i, j); i = j
            else:
                j = _JSX_ATTR.match(text, i).end()
                line += text.count("\n", i, j); i = j
        else:  # child
            m = _JSX_TEXT.match(text, i); j = m.end()
            line += text.count("\n", i, j); i = j
            if i >= n:
                break
            if text[i] == "{":
                stack.append(("c", jd)); mode, fresh, i = "code", True, i + 1
            else:
                mode = "tag"
    return tt, tv, tl


# ------------------------------------------------------------------ TS / JS parser

_NOT_CALLEE = {"if", "for", "while", "switch", "catch", "return", "function", "typeof", "void", "delete", "await",
               "yield", "new", "in", "of", "instanceof", "do", "else", "case", "throw", "class", "super", "import",
               "require", "export", "default", "const", "let", "var", "with", "as", "satisfies", "keyof", "extends",
               "implements", "this", "async", "interface", "type", "enum"}
_DECL_MODS = ("export", "default", "declare", "async", "abstract")
_MEMBER_MODS = {"get", "set", "static", "async", "public", "private", "protected", "readonly", "abstract", "override",
                "declare", "accessor"}
_CONT_P = {"=", ",", "(", "[", ".", "?.", "+", "-", "*", "/", "%", "&", "|", "^", "!", "~", "<", ">", "?", ":", "=>",
           "..."}
_CONT_KW = {"return", "new", "typeof", "in", "of", "instanceof", "await", "yield", "extends", "implements", "as",
            "case", "throw", "delete", "void", "satisfies", "keyof"}
_STMT_KW = {"const", "let", "var", "function", "class", "export", "import", "interface", "type", "enum", "if", "for",
            "while", "return", "async", "declare", "abstract", "namespace", "switch", "try", "throw"}
_TYPE_START = {":", "|", "&", "<", ",", "=>", "(", "[", "?", "keyof", "typeof", "extends"}
_INFIX_KW = {"in", "of", "instanceof", "as", "satisfies", "extends", "implements", "keyof"}
_STRONG_KW = {"export", "import", "const", "let", "var", "interface", "enum", "declare", "namespace", "abstract"}
_NOT_IN_TYPE = {";", "+", "-", "*", "/", "%", "!", "="}
_PAD = 12


class _JsScope:
    __slots__ = ("id", "kind", "qual", "parent", "defs", "methods", "bases", "level", "mode", "suppress", "line",
                 "level_start")

    def __init__(self, nid, kind, qual, parent, mode="brace", suppress=False):
        self.id, self.kind, self.qual, self.parent, self.mode, self.suppress = nid, kind, qual, parent, mode, suppress
        self.defs, self.methods, self.bases, self.level, self.line, self.level_start = {}, {}, [], 0, 0, 0


def _js(res, text, ctx):
    tt, tv, tl = _lex(text, _ext(res.path) in JSX_EXTS)
    _JsParser(res, ctx, tt, tv, tl).run()


class _JsParser:
    def __init__(self, res, ctx, tt, tv, tl):
        self.res, self.ctx, self.n = res, ctx, len(tt)
        last = tl[-1] if tl else 1
        self.tt, self.tv, self.tl = tt + ["eof"] * _PAD, tv + [""] * _PAD, tl + [last] * _PAD
        match, st = [-1] * (self.n + _PAD), []
        pair = {")": "(", "]": "[", "}": "{"}
        for k in range(self.n):
            if tt[k] != "p":
                continue
            v = tv[k]
            if v in ("(", "[", "{"):
                st.append(k)
            elif v in pair:
                while st and tv[st[-1]] != pair[v]:
                    st.pop()
                if st:
                    o = st.pop(); match[o] = k; match[k] = o
        self.match = match
        # "<" paired with ">" in one linear pass (type arguments and parameters); a "<" that a closing bracket, a ";"
        # or an operator no type can hold reaches unpaired was a comparison
        angle, st = {}, []
        for k in range(self.n):
            if tt[k] != "p":
                continue
            v = tv[k]
            if v == "<" or v in ("(", "[", "{"):
                st.append(k)
            elif v == ">":
                if st and tv[st[-1]] == "<":
                    angle[st.pop()] = k
            elif v in (")", "]", "}") or v in _NOT_IN_TYPE:
                while st and tv[st[-1]] == "<":
                    st.pop()
                if v in (")", "]", "}") and st:
                    st.pop()
        self.angle = angle
        self.file = _JsScope(res.path, "file", "", None)
        self.by_id = {res.path: self.file}
        self.scopes = [self.file]
        self.body_at, self.expr_at = {}, {}
        self.sites, self.candidates, self.exported = _Capped(), [], set()

    # ---- helpers
    def stmt_start(self, k):
        if k == 0:
            return True
        pt, pv = self.tt[k - 1], self.tv[k - 1]
        if pt == "p" and pv in (";", "{", "}"):
            return True
        if self.tl[k] > self.tl[k - 1]:
            if self.tt[k] == "id" and self.tv[k] in _STRONG_KW and pv not in ("=", "(", ","):
                return True  # `x >` then `const` on the next line: never one expression
            return not ((pt == "p" and pv in _CONT_P) or (pt == "id" and pv in _CONT_KW))
        return False

    def decl_flags(self, k):
        """(statement start?, exported, default) for a declaration keyword at k, looking back over export/default/
        declare/async/abstract."""
        j, mods = k - 1, set()
        while j >= 0 and self.tt[j] == "id" and self.tv[j] in _DECL_MODS:
            mods.add(self.tv[j]); j -= 1
        return self.stmt_start(j + 1), "export" in mods, "default" in mods

    def skip_angle(self, k):
        """Index after the <...> (type arguments or parameters) that opens at k, or k when it is no pair."""
        e = self.angle.get(k)
        return e + 1 if e is not None and e - k < 300 else k

    def find_body(self, k):
        """The index of a function body "{" after a parameter list ending before k (an optional return type in
        between), or None (an overload, an abstract member, a signature)."""
        if self.tv[k] == ":" and self.tt[k] == "p":
            j, angle = k + 1, 0
            while j < self.n and j - k < 400:
                t, v = self.tt[j], self.tv[j]
                if t == "p":
                    if v == "{":
                        pv = self.tv[j - 1] if self.tt[j - 1] in ("p", "id") else ""
                        if angle > 0 or pv in _TYPE_START or j == k + 1:
                            if self.match[j] < 0:
                                return None
                            j = self.match[j] + 1
                            continue
                        return j
                    if v in ("(", "["):
                        if self.match[j] < 0:
                            return None
                        j = self.match[j] + 1
                        continue
                    if v == "<":
                        angle += 1
                    elif v == ">":
                        angle -= 1
                    elif angle <= 0 and v in (";", ")", "]", "}", ",", "=", "=>"):
                        return None
                elif t == "id" and angle <= 0 and self.tl[j] > self.tl[j - 1] and self.tv[j - 1] not in _CONT_P:
                    return None
                j += 1
            return None
        return k if self.tt[k] == "p" and self.tv[k] == "{" else None

    def arrow_init(self, eq):
        """For an initializer starting after index `eq`: ("body", index of "{") or ("expr", index of the first body
        token) when it is an arrow function or function expression; None otherwise."""
        k = eq + 1
        tv, tt = self.tv, self.tt
        if tv[k] == "async" and tt[k] == "id" and (tv[k + 1] in ("(", "<", "function") or
                                                   (tt[k + 1] == "id" and tv[k + 2] == "=>")):
            k += 1
        if tv[k] == "function" and tt[k] == "id":
            k += 1
            if tv[k] == "*":
                k += 1
            if tt[k] == "id":
                k += 1
            if tv[k] == "<":
                k = self.skip_angle(k)
            if tv[k] != "(" or self.match[k] < 0:
                return None
            b = self.find_body(self.match[k] + 1)
            return ("body", b) if b is not None else None
        if tv[k] == "<" and tt[k] == "p":
            k2 = self.skip_angle(k)
            if k2 == k:
                return None
            k = k2
        if tv[k] == "(" and tt[k] == "p":
            if self.match[k] < 0:
                return None
            a = self.match[k] + 1
            if tv[a] == ":" and tt[a] == "p":
                a = self.skip_type_to_arrow(a)
                if a is None:
                    return None
            if tv[a] != "=>":
                return None
        elif tt[k] == "id" and tv[k + 1] == "=>":
            a = k + 1
        else:
            return None
        return ("body", a + 1) if tv[a + 1] == "{" and tt[a + 1] == "p" else ("expr", a + 1)

    def skip_type_to_arrow(self, k):
        j = k + 1
        while j < self.n and j - k < 300:
            t, v = self.tt[j], self.tv[j]
            if t == "p":
                if v == "=>":
                    return j
                if v in ("(", "[", "{"):
                    if self.match[j] < 0:
                        return None
                    j = self.match[j]
                elif v in (";", ")", "]", "}", "="):
                    return None
            j += 1
        return None

    def owner(self):
        for s in reversed(self.scopes):
            if not s.suppress:
                return s
        return self.file

    def code_scope(self):
        """The innermost scope that can hold nested declarations (a function, method, class, variable or the file)."""
        return self.owner()

    def new_node(self, kind, name, line, parent_scope, scope_kind, at=None, mode="brace", suppress=False):
        qual = (parent_scope.qual + "." if parent_scope.qual else "") + name
        nid = self.res.add_node(kind, qual, line, line, parent_scope.id)
        if nid is None:  # a redefinition or an overload: its body still belongs to the first definition
            sc = self.by_id.get(self.res.path + "::" + qual)
            if sc is not None and at is not None:
                (self.body_at if mode == "brace" else self.expr_at)[at] = sc
            return sc
        self.res.add_edge(parent_scope.id, "method" if kind == "method" else "contains", nid, line)
        sc = _JsScope(nid, scope_kind, qual, parent_scope, mode, suppress)
        sc.line = line
        self.by_id[nid] = sc
        if kind == "method":
            parent_scope.methods[name] = sc
        else:
            parent_scope.defs[name] = sc
        if at is not None:
            (self.body_at if mode == "brace" else self.expr_at)[at] = sc
        return sc

    def set_end(self, sc, line):
        node = self.res._ids.get(sc.id)
        if node is not None and line > node["end_line"]:
            node["end_line"] = line

    # ---- the walk
    def run(self):
        tt, tv, tl, n = self.tt, self.tv, self.tl, self.n
        if n and tt[0] == "str" and tv[0] in ("use client", "use server") and (tv[1] == ";" or tl[1] > tl[0] or n == 1):
            self.res.attrs["directive"] = tv[0]
        self._route()
        bd, i = 0, 0
        while i < n:
            t, v = tt[i], tv[i]
            # expression scopes (arrow bodies without braces, variable initializers, type aliases) end here?
            while self.scopes[-1].mode == "expr":
                sc = self.scopes[-1]
                if self.expr_ends(sc, i, bd):
                    self.set_end(sc, tl[i - 1]); self.scopes.pop()
                else:
                    break
            sc_new = self.expr_at.pop(i, None)
            if sc_new is not None:
                sc_new.level = bd; sc_new.level_start = i
                self.scopes.append(sc_new)
            top = self.scopes[-1]
            if t == "p":
                if v in ("(", "[", "{"):
                    bd += 1
                    if v == "{":
                        sc_new = self.body_at.pop(i, None)
                        if sc_new is not None:
                            sc_new.level = bd
                            self.scopes.append(sc_new)
                elif v in (")", "]", "}"):
                    bd -= 1
                    while self.scopes[-1].mode == "brace" and self.scopes[-1] is not self.file and bd < self.scopes[-1].level:
                        self.set_end(self.scopes[-1], tl[i]); self.scopes.pop()
                    if bd < 0:
                        bd = 0
                elif v == "@" and top.kind == "class" and bd == top.level:
                    i = self.member(i); continue
                i += 1
                continue
            if top.suppress:
                i += 1
                continue
            if t == "jsx":
                if v[:1].isupper() or "." in v:
                    self.sites.append((self.owner(), v, "renders", tl[i]))
                i += 1
                continue
            if t != "id":
                i += 1
                continue
            if top.kind == "class" and bd == top.level and self.member_start(i):
                i = self.member(i); continue
            nxt = self.decl(i, bd)
            if nxt is not None:
                i = nxt; continue
            self.call(i)
            i += 1
        while len(self.scopes) > 1:
            self.set_end(self.scopes[-1], tl[n - 1] if n else 1); self.scopes.pop()
        self._finish()

    def expr_ends(self, sc, i, bd):
        """Does an expression scope (arrow body, initializer, type alias) end before token i? At a closing bracket
        below its level, a ";" at its level, a "," that starts another declarator (`, b =`; not a comma between
        generic arguments), or a statement keyword at the start of a line."""
        t, v, tv = self.tt[i], self.tv[i], self.tv
        if t == "p":
            if v in (")", "]", "}"):
                return bd - 1 < sc.level
            if bd != sc.level:
                return False
            return v == ";" or (v == "," and self.tt[i + 1] == "id" and tv[i + 2] in ("=", ":"))
        if bd != sc.level or i <= sc.level_start or self.tl[i] <= self.tl[i - 1]:
            return False
        pt, pv = self.tt[i - 1], tv[i - 1]
        ended = pt in ("num", "str", "re", "jsxend") or (pt == "id" and pv not in _CONT_KW) or \
            (pt == "p" and pv in (")", "]", "}"))
        if ended and (t in ("num", "str") or (t == "id" and v not in _INFIX_KW)):
            return True  # a value, a line break, then a word: semicolon insertion ends the statement
        if t != "id" or v not in _STMT_KW:
            return False
        return v in _STRONG_KW or pv not in _CONT_P

    def structural(self, k):
        """Does an initializer starting at k hold a structure (object or array literal, `new`, a call result other
        than require/import)? Top-level variables holding one are nodes even when not exported."""
        tt, tv = self.tt, self.tv
        if tt[k] == "p" and tv[k] in ("{", "["):
            return True
        if tv[k] == "await" and tt[k] == "id":
            k += 1
        if tv[k] == "new" and tt[k] == "id":
            return True
        if tt[k] != "id" or tv[k] in ("require", "import"):
            return False
        while tv[k + 1] in (".", "?.") and tt[k + 2] == "id":
            k += 2
        if tv[k + 1] == "<" and tt[k + 1] == "p":
            k2 = self.skip_angle(k + 1)
            return k2 > k + 1 and tv[k2] == "("
        return tv[k + 1] == "(" and tt[k + 1] == "p"

    def member_start(self, k):
        pv, pt = self.tv[k - 1], self.tt[k - 1]
        if pt == "p" and pv in ("{", ";", "}"):
            return True
        return self.tl[k] > self.tl[k - 1] and not (pt == "p" and pv in _CONT_P)

    def member(self, i):
        """A class member at i: methods (also arrow-function properties) become nodes; fields do not. Returns the
        index to continue from."""
        tt, tv, cls = self.tt, self.tv, self.scopes[-1]
        j = i
        while tv[j] == "@" and tt[j] == "p":
            j += 1
            while tt[j] == "id" and tv[j + 1] == ".":
                j += 2
            if tt[j] == "id":
                j += 1
            if tv[j] == "(" and self.match[j] > 0:
                for k in range(j, self.match[j]):  # calls inside decorator arguments belong to the class
                    if tt[k] == "id":
                        self.call(k)
                j = self.match[j] + 1
        while tt[j] == "id" and tv[j] in _MEMBER_MODS and (tt[j + 1] in ("id", "str", "num") or tv[j + 1] in ("*", "[")):
            j += 1
        if tv[j] == "*":
            j += 1
        name = None
        if tt[j] in ("id", "num") or (tt[j] == "str" and tv[j] is not None):
            name = tv[j]; j += 1
        elif tv[j] == "[" and self.match[j] > 0:
            j = self.match[j] + 1
        else:
            return max(j, i + 1)
        if tv[j] in ("?", "!"):
            j += 1
        if tv[j] == "<":
            j = self.skip_angle(j)
        line = self.tl[i]
        if tv[j] == "(" and self.match[j] > 0:
            body = self.find_body(self.match[j] + 1)
            if name is not None:
                self.new_node("method", name, self.tl[j], cls, "method", body)
            return j
        if tv[j] == ":" and tt[j] == "p":  # a typed field: an arrow-function initializer makes it a method
            k = j + 1
            while k < self.n and k - j < 300:
                if tt[k] == "p" and tv[k] in ("(", "[", "{"):
                    if self.match[k] < 0:
                        break
                    k = self.match[k] + 1; continue
                if (tt[k] == "p" and tv[k] in (";", "}")) or (self.tl[k] > self.tl[k - 1] and tv[k - 1] not in _CONT_P):
                    break
                if tt[k] == "p" and tv[k] == "=":
                    j = k; break
                k += 1
        if tv[j] == "=" and tt[j] == "p":
            init = self.arrow_init(j)
            if init is not None and name is not None:
                self.new_node("method", name, line, cls, "method", init[1], "brace" if init[0] == "body" else "expr")
                return j + 1
        return j

    def decl(self, i, bd):
        """Imports, exports and declarations at i. Returns the index to continue from, or None when i is not one."""
        tt, tv, tl = self.tt, self.tv, self.tl
        v = tv[i]
        if v == "import":
            if tv[i + 1] == "(" and tt[i + 2] == "str" and tv[i + 3] == ")":
                self.add_import("dynamic", tv[i + 2], [], False, tl[i]); return i + 4
            if tv[i + 1] in ("(", "."):
                return None
            if self.stmt_start(i):
                return self.parse_import(i)
            return None
        if v == "require" and tv[i + 1] == "(" and tt[i + 2] == "str" and tv[i + 3] == ")" and tv[i - 1] not in (".", "?."):
            names = []
            if tv[i - 1] == "=" and tt[i - 2] == "id" and tv[i - 3] in ("const", "let", "var"):
                names = [("*", tv[i - 2])]
            elif tv[i - 1] == "=" and tv[i - 2] == "}" and self.match[i - 2] >= 0:
                names = self.destructure(self.match[i - 2] + 1, i - 2)
            self.add_import("require", tv[i + 2], names, False, tl[i], lazy=bd > 0 or self.owner() is not self.file)
            return i + 4
        if v == "export" and self.stmt_start(i):
            return self.parse_export(i)
        if v in ("function", "class", "interface", "type", "enum", "const", "let", "var"):
            stmt, exported, default = self.decl_flags(i)
            if v == "function":
                return self.decl_function(i, stmt, exported, default)
            if v == "class":
                return self.decl_class(i, stmt or default, exported, default)
            if not stmt:
                return None
            if v == "interface" and tt[i + 1] == "id":
                j, bases = i + 2, []
                if tv[j] == "<":
                    j = self.skip_angle(j)
                if tv[j] == "extends" and tt[j] == "id":
                    bases, j = self.chains(j + 1)
                while j < self.n and j - i < 200 and not (tt[j] == "p" and tv[j] in ("{", ";")):
                    j += 1
                body = j if tv[j] == "{" else None
                sc = self.new_node("interface", tv[i + 1], tl[i], self.code_scope(), "type", body, "brace", True)
                self.mark_export(sc, tv[i + 1], exported, default)
                if sc is not None:
                    self.sites.extend((sc, b, "inherits", tl[i]) for b in bases)
                return i + 2
            if v == "type" and tt[i + 1] == "id" and tv[i + 2] in ("=", "<"):
                j = self.skip_angle(i + 2) if tv[i + 2] == "<" else i + 2
                if tv[j] != "=":
                    return None
                sc = self.new_node("type", tv[i + 1], tl[i], self.code_scope(), "type", j + 1, "expr", True)
                self.mark_export(sc, tv[i + 1], exported, default)
                return j + 1
            if v == "enum" and tt[i + 1] == "id" and tv[i + 2] == "{":
                sc = self.new_node("enum", tv[i + 1], tl[i], self.code_scope(), "type", i + 2, "brace", True)
                self.mark_export(sc, tv[i + 1], exported, default)
                return i + 2
            if v in ("const", "let", "var"):
                if v == "const" and tv[i + 1] == "enum":
                    return None
                return self.decl_var(i, bd, exported)
        return None

    def mark_export(self, sc, name, exported, default):
        if sc is None:
            return
        if exported and not default:
            self.res.exports.append({"name": _clean(name), "local": _clean(name)}); self.exported.add(name)
        if default:
            self.res.exports.append({"name": "default", "local": _clean(name)}); self.exported.add(name)

    def chains(self, j):
        """([dotted names], index after) for a comma-separated heritage list at j: `A, B.C<T>, D(x)`."""
        tt, tv, out = self.tt, self.tv, []
        while j < self.n:
            chain = []
            while tt[j] == "id":
                chain.append(tv[j])
                if tv[j + 1] == "." and tt[j + 2] == "id":
                    j += 2
                else:
                    j += 1; break
            if chain:
                out.append(".".join(chain))
            if tv[j] == "<":
                j2 = self.skip_angle(j)
                if j2 == j:
                    break
                j = j2
            if tv[j] == "(" and self.match[j] > 0:
                j = self.match[j] + 1
            if tv[j] == "," and tt[j] == "p" and chain:
                j += 1; continue
            break
        return out, j

    def decl_function(self, i, stmt, exported, default):
        tt, tv = self.tt, self.tv
        j = i + 1
        if tv[j] == "*":
            j += 1
        if tt[j] == "id" and tv[j] not in ("(",):
            name = tv[j]; j += 1
        elif default:
            name = "default"
        else:
            return None
        if not stmt and not default:
            return None  # a named function expression: not a declaration
        if tv[j] == "<":
            j = self.skip_angle(j)
        if tv[j] != "(" or self.match[j] < 0:
            return None
        body = self.find_body(self.match[j] + 1)
        sc = self.new_node("function", name, self.tl[i], self.code_scope(), "function", body)
        self.mark_export(sc, name, exported, default)
        return j

    def decl_class(self, i, stmt, exported, default):
        tt, tv = self.tt, self.tv
        j = i + 1
        if tt[j] == "id" and tv[j] not in ("extends", "implements"):
            name = tv[j]; j += 1
        elif default:
            name = "default"
        else:
            return None
        if not stmt or tv[j] not in ("<", "extends", "implements", "{"):
            return None
        if tv[j] == "<":
            j = self.skip_angle(j)
        bases = []
        while j < self.n and j - i < 300 and not (tt[j] == "p" and tv[j] in ("{", ";")):
            if tv[j] in ("extends", "implements") and tt[j] == "id":
                rel = "inherits" if tv[j] == "extends" else "implements"
                names, j2 = self.chains(j + 1)
                bases += [(rel, b) for b in (names if rel == "implements" else names[:1])]
                j = max(j2, j + 1)
                continue
            j += 1
        body = j if tv[j] == "{" and tt[j] == "p" else None
        sc = self.new_node("class", name, self.tl[i], self.code_scope(), "class", body)
        if sc is None:
            return j
        self.mark_export(sc, name, exported, default)
        for rel, base in bases:
            if rel == "inherits":
                sc.bases.append(base)
            self.sites.append((sc, base, rel, self.tl[i]))
        return j

    def decl_var(self, i, bd, exported):
        tt, tv = self.tt, self.tv
        if tt[i + 1] != "id":
            return None  # destructuring: a require binding is read at the require
        name, j = tv[i + 1], i + 2
        if tv[j] == "!":
            j += 1
        if tv[j] == ":" and tt[j] == "p":  # a type annotation: up to the "=" outside brackets and generics
            k, angle = j + 1, 0
            while k < self.n and k - j < 300:
                if tt[k] == "p":
                    if tv[k] in ("(", "[", "{"):
                        if self.match[k] < 0:
                            break
                        k = self.match[k] + 1; continue
                    if tv[k] == "<":
                        angle += 1
                    elif tv[k] == ">":
                        angle -= 1
                    elif angle <= 0 and tv[k] in ("=", ";", ","):
                        break
                k += 1
            j = k
        if not (tv[j] == "=" and tt[j] == "p"):
            return None
        scope = self.code_scope()
        init = self.arrow_init(j)
        line = self.tl[i]
        if init is not None and (scope is not self.file or bd == 0) and scope.kind != "class":
            sc = self.new_node("function", name, line, scope, "function", init[1], "brace" if init[0] == "body" else "expr")
            if exported:
                self.mark_export(sc, name, True, False)
            return j + 1
        if scope is self.file and bd == 0 and tv[j + 1] != "require":
            sc = self.new_node("variable", name, line, scope, "var", j + 1, "expr")
            if sc is not None:
                self.candidates.append(sc)
                if self.structural(j + 1):
                    self.exported.add(name)  # kept like an exported one (no export record)
                if exported:
                    self.mark_export(sc, name, True, False)
            return j + 1
        return None

    def destructure(self, a, b):
        """[(imported, local)] from `{ a, b: c }` between token indexes a and b."""
        out, k = [], a
        while k < b:
            if self.tt[k] == "id":
                if self.tv[k + 1] == ":" and self.tt[k + 2] == "id":
                    out.append((self.tv[k], self.tv[k + 2])); k += 3
                else:
                    out.append((self.tv[k], self.tv[k])); k += 1
            else:
                k += 1
        return out

    def specifiers(self, a, b):
        """([(imported, local)], [(imported, local) that are `type`-only]) from `{ a, b as c, type d }`."""
        names, types, k = [], [], a
        while k < b:
            is_type = False
            if self.tv[k] == "type" and self.tt[k] == "id" and (self.tt[k + 1] in ("id", "str")) and self.tv[k + 1] != "as":
                is_type = True; k += 1
            if self.tt[k] in ("id", "str") and self.tv[k] is not None:
                imp = self.tv[k]; loc = imp; k += 1
                if self.tv[k] == "as" and self.tt[k + 1] in ("id", "str"):
                    loc = self.tv[k + 1]; k += 2
                names.append((imp, loc))
                if is_type:
                    types.append((imp, loc))
            while k < b and self.tv[k] != ",":
                k += 1
            k += 1
        return names, types

    def parse_import(self, i):
        tt, tv = self.tt, self.tv
        j, type_only, names, types = i + 1, False, [], []
        if tv[j] == "type" and tt[j] == "id" and tv[j + 1] not in ("from", ",", "="):
            type_only = True; j += 1
        if tt[j] == "str":
            self.add_import("side_effect", tv[j], [], type_only, self.tl[i]); return j + 1
        if tt[j] == "id" and tv[j + 1] == "=" and tv[j + 2] == "require" and tv[j + 3] == "(" and tt[j + 4] == "str":
            self.add_import("require", tv[j + 4], [("*", tv[j])], type_only, self.tl[i]); return j + 6
        if tt[j] == "id" and tv[j] != "from" or (tv[j] == "from" and tv[j + 1] in (",", "from")):
            names.append(("default", tv[j])); j += 1
            if tv[j] == ",":
                j += 1
        if tv[j] == "*" and tv[j + 1] == "as" and tt[j + 2] == "id":
            names.append(("*", tv[j + 2])); j += 3
        if tv[j] == "{" and self.match[j] > 0:
            ns, types = self.specifiers(j + 1, self.match[j])
            names += ns; j = self.match[j] + 1
        if tv[j] == "from" and tt[j + 1] == "str":
            self.add_import("import", tv[j + 1], names, type_only, self.tl[i], types); return j + 2
        return j

    def parse_export(self, i):
        tt, tv = self.tt, self.tv
        j, type_only = i + 1, False
        if tv[j] == "type" and tv[j + 1] in ("{", "*"):
            type_only = True; j += 1
        if tv[j] == "*":
            j += 1
            names = [("*", "*")]
            if tv[j] == "as" and tt[j + 1] in ("id", "str"):
                names = [("*", tv[j + 1])]; j += 2
            if tv[j] == "from" and tt[j + 1] == "str":
                self.add_import("reexport", tv[j + 1], names, type_only, self.tl[i]); return j + 2
            return j
        if tv[j] == "{" and self.match[j] > 0:
            names, types = self.specifiers(j + 1, self.match[j])
            k = self.match[j] + 1
            if tv[k] == "from" and tt[k + 1] == "str":
                self.add_import("reexport", tv[k + 1], names, type_only, self.tl[i], types); return k + 2
            for imp, loc in names:
                self.res.exports.append({"name": _clean(loc), "local": _clean(imp)}); self.exported.add(imp)
            return k
        if tv[j] == "default":
            k = j + 1
            if tv[k] in ("function", "class", "async", "abstract") and tt[k] == "id":
                return i + 1
            if tt[k] == "id" and (tv[k + 1] == ";" or self.tl[k + 1] > self.tl[k] or k + 1 >= self.n):
                self.res.exports.append({"name": "default", "local": _clean(tv[k])}); self.exported.add(tv[k])
                return k + 1
            self.res.exports.append({"name": "default", "local": None})
            return k
        if tv[j] == "=":
            return j + 1
        if tv[j] == "import":
            return j + 1
        return i + 1  # a declaration: its keyword reads the export flag

    def add_import(self, kind, spec, names, type_only, line, types=(), lazy=False):
        target = self.ctx.js_resolve(spec, self.res.path) if isinstance(spec, str) else None
        self.res.imports.append({"kind": kind, "spec": _clean(_spec_shown(spec or ""), SPEC_MAX), "target": target,
                                 "names": [[_clean(a), _clean(b)] for a, b in names], "type_only": type_only,
                                 "lazy": lazy, "line": line, "type_names": [[_clean(a), _clean(b)] for a, b in types]})
        if target and target != self.res.path:
            rel = {"import": "imports_from", "reexport": "re_exports", "dynamic": "dynamic_import"}.get(kind, "imports")
            all_types = bool(names) and len(types) == len(names)
            self.res.add_edge(self.res.path, rel, target, line, type_only or all_types, lazy)

    def call(self, i):
        """A call (or `new`) site at identifier i, named as written: `a.b.c`, `?.c` when the chain starts at an
        expression."""
        tt, tv = self.tt, self.tv
        v = tv[i]
        if v in _NOT_CALLEE:
            return
        k = i + 1
        if tv[k] == "?." and tv[k + 1] == "(":
            k += 1
        elif tv[k] == "<" and tt[k] == "p":
            k2 = self.skip_angle(k)
            if k2 == k or tv[k2] != "(":
                k = None
            else:
                k = k2
        if k is not None and not (tv[k] == "(" and tt[k] == "p"):
            k = None
        if k is None and tv[i + 1] in (".", "?."):
            return  # not the end of a member chain
        parts, b = [v], i
        while b >= 2 and tv[b - 1] in (".", "?.") and tt[b - 1] == "p":
            if tt[b - 2] == "id":
                parts.append(tv[b - 2]); b -= 2
            else:
                parts.append("?"); b = -1; break
        is_new = b >= 1 and tv[b - 1] == "new" and tt[b - 1] == "id"
        if k is None and not is_new:
            return
        if k is not None and self.match[k] > 0:
            after = self.match[k] + 1
            if tv[after] == "{" and tt[after] == "p":
                return  # `name(...) {`: an object-literal method, not a call
            if b >= 1 and tv[b - 1] == "function":
                return
        self.sites.append((self.owner(), ".".join(reversed(parts)), "calls", self.tl[i]))

    # ---- after the walk
    def _route(self):
        """Next.js app router: route and file kind for page/layout/route/... files under an app/ folder."""
        parts = self.res.path.split("/")
        if "app" not in parts[:-1]:
            return
        base = parts[-1].split(".")[0]
        if base not in NEXT_ROUTE_FILES:
            return
        segs = parts[parts.index("app") + 1:-1]
        segs = [s for s in segs if not (s.startswith("(") and s.endswith(")")) and not s.startswith("@")]
        self.res.attrs["route"] = _clean("/" + "/".join(segs), SPEC_MAX)
        self.res.attrs["route_kind"] = base

    def _finish(self):
        res = self.res
        drop = {sc.id for sc in self.candidates if sc.id.rsplit("::", 1)[-1] not in self.exported}
        if drop:  # unexported top-level variables are no nodes; what they held moves up to the file
            up = {sc.id: sc.parent.id for sc in self.candidates if sc.id in drop}
            res.nodes = [nd for nd in res.nodes if nd["id"] not in drop]
            for nd in res.nodes:
                if nd["parent"] in up:
                    nd["parent"] = up[nd["parent"]]
            for d in drop:
                del res._ids[d]
            edges, res._edge_at = res.edges, {}
            res.edges = []
            for e in edges:
                if e["dst"] not in drop:
                    res.add_edge(up.get(e["src"], e["src"]), e["rel"], e["dst"], e["line"], e.get("type_only", False))
            for sc in self.candidates:
                if sc.id in drop:
                    sc.parent.defs.pop(sc.qual, None)
        sites = []
        for scope, name, rel, line in self.sites:
            while scope.id in drop:
                scope = scope.parent
            sites.append((scope, name, rel, line))
        _resolve_local(res, sites, self.by_id)


# ------------------------------------------------------------------ cross-file links

class _Index:
    def __init__(self, results):
        self.results = results
        self.nodes, self.top, self.children = {}, {}, {}
        self.bindings, self.modules, self.stars, self.reexports, self.exports = {}, {}, {}, {}, {}
        for path, r in results.items():
            top, binds, mods, stars, rex, exps = {}, {}, {}, [], [], {}
            for nd in r.nodes:
                self.nodes[nd["id"]] = nd
                if nd["parent"] == path:
                    top.setdefault(nd["label"], nd["id"])
                elif nd["parent"] is not None:
                    self.children.setdefault(nd["parent"], {}).setdefault(nd["label"], nd["id"])
            for imp in r.imports:
                tgt, kind = imp["target"], imp["kind"]
                if kind == "import" and r.lang == "python":
                    if tgt:
                        local = imp["names"][0][1]
                        if local == imp["spec"]:
                            mods[local] = tgt
                        else:
                            binds[local] = ("module", tgt)
                elif kind == "from":
                    for name, local in imp["names"]:
                        if name == "*":
                            if tgt:
                                stars.append(tgt)
                        elif local in imp.get("subs", {}):
                            binds[local] = ("module", imp["subs"][local])
                        elif tgt:
                            binds[local] = ("symbol", tgt, name)
                elif kind == "reexport":
                    if tgt:
                        rex.append((tgt, imp["names"]))
                elif tgt and kind in ("import", "require"):
                    for name, local in imp["names"]:
                        binds[local] = ("module", tgt) if name == "*" else ("symbol", tgt, name)
            for e in r.exports:
                exps.setdefault(e["name"], e["local"])
            self.top[path], self.bindings[path], self.modules[path] = top, binds, mods
            self.stars[path], self.reexports[path], self.exports[path] = stars, rex, exps
        self.bases = {}
        for r in results.values():
            for e in r.edges:
                if e["rel"] == "inherits":
                    self.bases.setdefault(e["src"], []).append(e["dst"])

    def export(self, path, name, depth=0):
        """The node a file makes importable under `name` (Python: any top-level name; TS: its exports, following
        re-exports and barrels), or None."""
        if depth > 10 or path not in self.results:
            return None
        if self.results[path].lang == "python":
            hit = self.top[path].get(name)
            if hit:
                return hit
            b = self.bindings[path].get(name)
            if b and b[0] == "symbol":
                return self.export(b[1], b[2], depth + 1)
            for t in self.stars[path]:
                hit = self.export(t, name, depth + 1)
                if hit:
                    return hit
            return None
        exps = self.exports[path]
        if name in exps:
            local = exps[name]
            return self.local(path, local, depth) if local else None
        for tgt, names in self.reexports[path]:
            for imp, exp in names:
                if imp == "*" and exp == "*":
                    if name != "default":
                        hit = self.export(tgt, name, depth + 1)
                        if hit:
                            return hit
                elif exp == name and imp != "*":
                    return self.export(tgt, imp, depth + 1)
        return None

    def local(self, path, name, depth=0):
        hit = self.top[path].get(name)
        if hit:
            return hit
        b = self.bindings[path].get(name)
        if b and b[0] == "symbol":
            return self.export(b[1], b[2], depth + 1)
        return None

    def member(self, cid, name, depth=0):
        hit = self.children.get(cid, {}).get(name)
        if hit or depth > 10:
            return hit
        for b in self.bases.get(cid, ()):
            if b != cid:
                hit = self.member(b, name, depth + 1)
                if hit:
                    return hit
        return None

    def walk(self, nid, rest):
        for p in rest:
            if nid is None or self.nodes[nid]["kind"] != "class":
                return None
            nid = self.member(nid, p)
        return nid

    def resolve(self, path, src, name):
        parts = name.split(".")
        if parts[0] == "?" or not parts[0]:
            return None
        if parts[0] in ("self", "cls", "this", "super"):
            cid = src
            while cid is not None and self.nodes[cid]["kind"] != "class":
                cid = self.nodes[cid]["parent"]
            if cid is None or len(parts) != 2:
                return None
            if parts[0] != "super":
                return self.member(cid, parts[1])
            for b in self.bases.get(cid, ()):
                hit = self.member(b, parts[1]) if b != cid else None
                if hit:
                    return hit
            return None
        mods = self.modules[path]
        for k in range(len(parts) - 1, 0, -1):
            tgt = mods.get(".".join(parts[:k]))
            if tgt:
                return self.walk(self.export(tgt, parts[k]), parts[k + 1:])
        b = self.bindings[path].get(parts[0])
        if b:
            if b[0] == "module":
                return self.walk(self.export(b[1], parts[1]), parts[2:]) if len(parts) > 1 else None
            return self.walk(self.export(b[1], b[2]), parts[1:])
        hit = self.top[path].get(parts[0])
        if hit:
            return self.walk(hit, parts[1:])
        for t in self.stars[path]:
            hit = self.export(t, parts[0])
            if hit:
                return self.walk(hit, parts[1:])
        return None


def link(results):
    """(edges, unresolved refs) for {path: FileResult}: what import bindings resolve across files. Edges: imports and
    re_exports from a file to the symbols it names, and calls / renders / inherits / implements whose target an
    import binding (or an inherited method) makes explicit. Every edge is EXTRACTED; nothing is guessed by name."""
    idx = _Index(results)
    edges, seen, left = [], set(), []

    def add(src, rel, dst, line, type_only=False):
        key = (src, rel, dst)
        if key in seen or dst is None:
            return
        seen.add(key)
        e = {"src": src, "dst": dst, "rel": rel, "conf": "EXTRACTED", "line": line}
        if type_only:
            e["type_only"] = True
        edges.append(e)

    for path in sorted(results):
        r = results[path]
        for imp in r.imports:
            tgt = imp["target"]
            if not tgt or imp["kind"] in ("dynamic", "side_effect"):
                continue
            types = {tuple(x) for x in imp.get("type_names", [])}
            for name, local in imp["names"]:
                if name == "*" or local in imp.get("subs", {}) or (r.lang == "python" and imp["kind"] == "import"):
                    continue
                hit = idx.export(tgt, name)
                if hit:
                    add(path, "re_exports" if imp["kind"] == "reexport" else "imports", hit, imp["line"],
                        imp["type_only"] or (name, local) in types)
    pending = [(path, ref) for path in sorted(results) for ref in results[path].refs]
    pending.sort(key=lambda pr: pr[1]["rel"] not in ("inherits", "implements"))  # every base first, then members
    for path, ref in pending:
        hit = idx.resolve(path, ref["src"], ref["name"])
        if hit and ref["rel"] in ("inherits", "implements") and \
                idx.nodes[hit]["kind"] not in ("class", "interface", "type"):
            hit = None
        if hit:
            add(ref["src"], ref["rel"], hit, ref["line"])
            if ref["rel"] == "inherits":
                idx.bases.setdefault(ref["src"], []).append(hit)
        else:
            left.append(ref)
    return edges, left


def configs_of(files):
    """The tsconfig/jsconfig texts among {path: text} that may be read: within the per-file size budget."""
    return {p: t for p, t in files.items()
            if _CONFIG_FILE.match(p.rsplit("/", 1)[-1]) and len(t) <= MAX_BYTES and len(t.encode("utf-8", "replace")) <= MAX_BYTES}


def extract_all(files):
    """({path: FileResult}, linked edges, unresolved refs) for {repo-relative POSIX path: text}. Files of other
    languages are left out; tsconfig.json / jsconfig.json texts feed the alias resolution."""
    paths = sorted(files)
    ctx = Ctx(paths, configs_of(files))
    results = {}
    for p in paths:
        ext = _ext(p)
        if ext == ".py" or ext in JS_EXTS:
            results[p] = extract(p, files[p], ctx)
    edges, refs = link(results)
    return results, edges, refs
