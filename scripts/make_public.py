#!/usr/bin/env python3
"""make_public: build the public keepsake tree from this private repository, locally (B7b). Stdlib only.

  scripts/make-public.sh OUT_DIR [--repo DIR] [--report FILE] [--keep-on-failure]

What it does, in order, and it stops at the first step that fails (fail closed):
  1. Refuses OUT_DIR when it exists and is not empty, when it is (or is inside) the repository, ~/.claude or
     CLAUDE_CONFIG_DIR (compared by device and inode too, so case or link spellings do not slip past), and a --report
     file inside OUT_DIR. Refuses without a private-term list in <repo>/bench/.denylist (read, never copied).
  2. Exports HEAD (committed content only, written as a checkout writes it) through the checked-in manifest
     scripts/public-manifest.txt: one path per line. Every file tracked at HEAD must be in the manifest or match an
     exclusion rule below (with its reason); a file that is neither, or a manifest entry that is not tracked, stops the
     run. docs/README-user.md is also exported as README.md (the owner's developer README.md never is).
  3. Scans every exported file and path:
     - private terms: the denylist, the repo's git user.name and user.email and the login of whoever runs this, matched
       on a folded form (NFKC, case-folded, invisible format characters, Hangul fillers and combining marks removed,
       Cyrillic/Greek look-alikes read as Latin, any run of separators between a term's words, also across lines,
       words hyphenated across a line break joined), and again after decoding escapes (\\u, \\u{..}, \\U, \\x, octal,
       %XX, %uXXXX, HTML entities) repeatedly until nothing changes;
     - the owner's memory notes (~/.claude/projects/*/memory, read-only, never copied): a note's file name or its
       two-part-or-longer slug (joined by any separators, or camelCase), an identifier anywhere in the note (a UUID such as a
       session id, or a 20+ character token mixing letters and digits; also with its - and _ removed or
       inside a longer token), or a run of five or more consecutive words from
       a note's body or any frontmatter value except the format keys (continuation lines joined to their key; runs of
       mostly numbers or short tokens are not counted); findings name a hash of the note, never its text;
     - absolute home paths (/Users/<name>, /home/<name>, C:\\Users\\<name>, any case); only the placeholder names below
       pass, never the login of whoever runs this; a finding names a hash of the user name, never the name;
     - secrets (mind.secret_kind plus bare hex and lower-case keys, Slack webhooks, npm tokens) and high-entropy tokens,
       in the text and in its decoded form;
     - unreadable files (not UTF-8, or holding a NUL byte).
     Secret, entropy and note word-run hits pass only when the exact line was reviewed and listed in
     scripts/public-scan-allow.txt (`<key> <path> secret|entropy|notes:<run hash>`; a word run needs every line it
     touches listed for that very run). Private-term, note file name or slug, identifier, home-path and unreadable
     findings have no exceptions.
  4. Copies the export to a throwaway folder and runs there (never in OUT_DIR) its own check.sh (with
     KEEPSAKE_REQUIRE_DENYLIST=1 and the private denylist) and `claude plugin validate`.
  5. Checks that OUT_DIR still holds exactly the scanned files with the same sha256, then `git init`, `git add -A`,
     checks that git would commit exactly those files, and makes one commit by a neutral identity, with no remote.
     Nothing is pushed or published.
On any failure everything this run wrote is deleted (a folder it created goes too; an empty folder that was there
stays, empty). With --keep-on-failure the files stay for inspection, without .git.
"""
import argparse, getpass, hashlib, html, json, math, os, re, shutil, subprocess, sys, tempfile, unicodedata
import urllib.parse
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent  # the checkout this script belongs to: mind.secret_kind comes from here

IDENTITY = ("keepsake contributors", "noreply@keepsake.invalid")  # neutral placeholder; .invalid is a reserved TLD
ALLOW_FILE = "scripts/public-scan-allow.txt"
MANIFEST = "scripts/public-manifest.txt"

# Tracked files that are left out, with the reason shown in the report.
EXCLUDE = [
    (r"NEXT-SESSION-PROMPT\.md|PLAN\.md|HANDOFF\.md", "private design history, review rounds and session notes"),
    (r"README\.md", "the owner's developer README (his own setup); the public README is docs/README-user.md"),
    (r"AGENTS\.md\.bak.*", "old private agent instructions"),
    (r"(?!serve\.html$)[^/]+\.html", "decision and report pages written for the owner"),
    (r"eval/.*", "private retrieval eval: gold set built from the owner's notes, results with prompts, golden tools"),
    (r"docs/plans/.*", "internal implementation plans"),
    (r"bench/B[0-9][^/]*\.md", "spike reports measured on the owner's live notes"),
    (r"bench/b[0-9]+_[^/]*\.py", "spike runners that read the owner's live notes"),
    (r"state/.*|bench/\.denylist|bench/\.cache/.*", "private data (never tracked; listed so it can never ship)"),
]
# Fake user names that tests and docs use in example paths. The login of whoever runs this never counts as one.
PLACEHOLDER_USERS = {"x", "u", "l", "s", "you", "alex", "lina", "someone", "nobody-here", "work"}
HOME_PATH = re.compile(r"(?:/users/|/home/|\b[a-z]:[\\/]+users[\\/]+)([a-z0-9][a-z0-9._-]*)", re.I)
TOKEN = re.compile(r"[A-Za-z0-9+/_=-]{24,}")
ENTROPY_MIN = 4.5
EXTRA_SECRETS = [  # beyond mind.secret_kind: shapes a fixture or a pasted config can carry
    ("hex_token", re.compile(r"(?<![0-9a-f])[0-9a-f]{32,}(?![0-9a-f])", re.I)),
    ("slack_webhook", re.compile(r"hooks\.slack\.com/(?:services|workflows)/[A-Za-z0-9/_-]{8,}")),
    ("npm_token", re.compile(r"_auth(?:Token)?\s*=\s*\S{8,}")),
]
LOWER_KEY = re.compile(r"(?<![a-z0-9])[a-z0-9]{24,}(?![a-z0-9])")
SHINGLE = 5
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
ID_TOKEN = re.compile(r"(?<![A-Za-z0-9_-])(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
                      r"|[A-Za-z0-9_-]{20,})(?![A-Za-z0-9_-])")
FORMAT_KEYS = {"type", "source", "created", "updated", "verified", "last_verified", "date", "id", "session",
               "originsessionid", "schema_version", "metadata", "status"}  # keepsake's note format, not content
STEPS = ("private", "notes", "home", "secret", "entropy", "unreadable")


class Refused(Exception):
    pass


# ------------------------------------------------------------------------------------------------ git and paths
def clean_env(**extra):
    """The environment without any GIT_* variable (GIT_DIR, GIT_INDEX_FILE, ... would redirect git), plus `extra`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(extra)
    return env


def git(repo, *args, env=None, binary=False):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env or clean_env())
    if r.returncode:
        raise Refused(f"git {' '.join(args)} failed: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout if binary else r.stdout.decode("utf-8", errors="replace")


def _ids(p):
    st = os.stat(p)
    return st.st_dev, st.st_ino


def within(p, root):
    """True when `p` is `root` or inside it, by path text and by the device/inode of every existing ancestor of `p`
    (a case-insensitive file system or a link can spell the same folder differently)."""
    p, root = Path(os.path.abspath(p)), Path(os.path.abspath(root))
    for a, b in ((p, root), (Path(os.path.realpath(p)), Path(os.path.realpath(root)))):
        try:
            a.relative_to(b)
            return True
        except ValueError:
            pass
    if not root.exists():
        return False
    want = _ids(root)
    for a in (p, *p.parents):
        if a.exists() and _ids(a) == want:
            return True
    return False


def check_out_dir(out, repo, report=None):
    out = Path(os.path.abspath(os.path.expanduser(str(out))))
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Refused(f"{out} exists and is not an empty folder; choose a new one")
    if within(out, repo):
        raise Refused(f"{out} is inside the repository; choose a folder outside it")
    for base in {Path.home() / ".claude", Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")}:
        if within(out, base):
            raise Refused(f"{out} is under {base}; never export into Claude Code's folder")
    if report and within(Path(os.path.abspath(os.path.expanduser(report))), out):
        raise Refused(f"--report {report} is inside {out}; write the report somewhere else")
    return out


# ------------------------------------------------------------------------------------------------ terms
FILLERS = {"\u3164", "\u115f", "\u1160", "\uffa0", "\ufe0f"}  # Hangul fillers and VS16 render as nothing
# Cyrillic and Greek letters that look like Latin ones (after case folding)
LOOKALIKE = str.maketrans("аеорсухіјѕԁԛԝтһӏɡοαειкνρτυχ", "aeopcyxijsdqwthlgoaeikvptux")


def fold(s):
    """NFKC, invisible format characters (zero-width spaces, joiners, soft hyphens, bidi marks, Hangul fillers)
    removed, case-folded, then NFKD with combining marks (accents, variation selectors) removed, and Cyrillic or Greek
    look-alike letters read as Latin: an accented or disguised letter reads as the plain one."""
    s = unicodedata.normalize("NFKC", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Cf" and c not in FILLERS).casefold()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if unicodedata.category(c) not in ("Mn", "Cf") and c not in FILLERS)
    return s.translate(LOOKALIKE)


def unsplit(s):
    """A word hyphenated across a line break joined again (`priv-` / `ate`); line numbers after it shift by one."""
    return re.sub(r"(?<=[^\W_])-[ \t]*\n[ \t#/*>\-]*(?=[^\W_])", "", s)


def term_regex(term):
    """A term's words with any run of separators (or none) between them, on folded text. A term that starts with
    punctuation (a path piece such as `.folder`) keeps that character and must not follow a word character, so code
    such as `cfg.folder` is not a hit."""
    t = fold(term)
    toks = re.findall(r"[^\W_]+", t)
    if not toks:
        return None
    core = r"[\W_]*".join(re.escape(x) for x in toks)
    if not t[0].isalnum():
        return re.compile(r"(?<!\w)" + re.escape(t[0]) + r"[\W_]*" + core)
    return re.compile(core)


def logins():
    names = set()
    for get in (getpass.getuser, lambda: os.environ.get("USER", ""), lambda: os.environ.get("USERNAME", "")):
        try:
            n = get()
        except Exception:
            n = ""
        if n:
            names.add(n.casefold())
    return names


def private_terms(repo):
    """The denylist terms plus the repo's git user.name and user.email and the runner's login (3+ characters).
    Refuses without a denylist."""
    f = Path(repo) / "bench" / ".denylist"
    try:
        lines = f.read_text(encoding="utf-8").splitlines()
    except OSError:
        raise Refused(f"no private-term list at {f}; refusing to export without it")
    terms = [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]
    if not terms:
        raise Refused(f"{f} holds no terms; refusing to export without them")
    for key in ("user.name", "user.email"):
        r = subprocess.run(["git", "-C", str(repo), "config", key], capture_output=True, env=clean_env())
        try:  # bytes, decoded here and strictly: a name mangled by a replacement character would never match (fail closed)
            value = r.stdout.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise Refused(f"git config {key} is not UTF-8; fix it before exporting") from None
        if r.returncode == 0 and value:
            terms.append(value)
    terms += [n for n in logins() if len(n) >= 3]
    return sorted({fold(t) for t in terms}), f


def decoded(text):
    """The text with escapes decoded (\\u, \\u{..}, \\U, \\x, octal \\NNN, %XX, %uXXXX, HTML entities), again and again until
    nothing changes (a double-encoded term is found too). A second pass of the scans reads this."""
    def ch(n):
        return chr(n) if n < 0x110000 else ""
    for _ in range(8):
        d = re.sub(r"\\u\{([0-9a-fA-F]{1,6})\}", lambda m: ch(int(m.group(1), 16)), text)  # \u{..}
        d = re.sub(r"\\U([0-9a-fA-F]{8})", lambda m: ch(int(m.group(1), 16)), d)  # \U0000002d
        d = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: ch(int(m.group(1), 16)), d)
        d = re.sub(r"%u([0-9a-fA-F]{4})", lambda m: ch(int(m.group(1), 16)), d)  # %u002d
        d = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: ch(int(m.group(1), 16)), d)
        d = re.sub(r"\\([0-3][0-7]{2})", lambda m: ch(int(m.group(1), 8)), d)  # octal \055
        d = html.unescape(urllib.parse.unquote(d))
        if d == text:
            break
        text = d
    return text


def _line(text, pos):
    return text.count("\n", 0, pos) + 1


# ------------------------------------------------------------------------------------------------ owner's notes
def note_files():
    roots = {Path.home() / ".claude"}
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        roots.add(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    out = []
    for r in roots:
        for mem in sorted((r / "projects").glob("*/memory")):
            out += sorted(p for p in mem.rglob("*.md") if p.is_file())
    return out


def note_segments(text):
    """The note's body and every frontmatter value (name, description, aliases, tags, ...), each on its own; only the
    format keys (type, source, dates, ids) are left out: they are keepsake's note format, shared with every synthetic
    note in bench/corpus, not the note's content."""
    m = re.match(r"---\n(.*?)\n---\n?", text, re.S)
    if not m:
        return [text]
    groups, cur = [], None  # [skip?, [parts]] per key; continuation lines (indented, list items) join their key
    for line in m.group(1).split("\n"):
        k = re.match(r"(\s*)(?:-\s+)?([A-Za-z_][\w-]*)\s*:(?:\s+|$)(.*)$", line)
        if k:  # every key line, at any depth, starts its own group; only the format keys are skipped
            cur = [k.group(2).lower() in FORMAT_KEYS, [k.group(3)]]
            groups.append(cur)
        elif cur is None:
            groups.append([False, [line]])
        else:
            cur[1].append(re.sub(r"^\s*(?:-\s+)?", "", line))
    vals = [" ".join(parts) for skip, parts in groups if not skip]
    return [v for v in vals if v.strip()] + [text[m.end():]]


def wordy(gram):
    """A run counts when at least three of its tokens are words of three or more letters (`http 127 0 0 1` is an
    address, not something a note says)."""
    return sum(1 for w in gram if w.isalpha() and len(w) >= 3) >= 3


def notes_index():
    """{"names": {pattern: (regex, id)}, "grams": {5-word tuple: id}, "count": n}. Ids are hashes of the path.
    A note's name matches as a file name (`lighthouse-ledger.md`, any separators) and, when its stem has two or more
    parts, as a bare slug joined by - or _ (`lighthouse_ledger`)."""
    names, camels, grams, ids, bare_ids, n = {}, {}, {}, {}, {}, 0
    for p in note_files():
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        n += 1
        nid = "note-" + hashlib.sha256(str(p).encode()).hexdigest()[:10]
        if p.name.lower() != "memory.md":
            rx = term_regex(p.name)
            if rx:  # a whole file name: not the tail of a longer one (`e.md` is not `readme.md`)
                rx = re.compile(r"(?<![^\W_])" + rx.pattern)
                names[rx.pattern] = (rx, nid)
            parts = re.findall(r"[^\W_]+", fold(p.stem))
            if len(parts) >= 2:  # joined by any separators (`lighthouse ledger`, `lighthouse.ledger`) ...
                rx = re.compile(r"(?<![^\W_])" + r"[\W_]+".join(re.escape(x) for x in parts) + r"(?![^\W_])")
                names[rx.pattern] = (rx, nid)
                # ... or camelCase on the raw text (`LighthouseLedger`); a run with no visible boundary at all
                # (`PROGRAMFILES` for a note named program_files) is another word
                camel = "".join(re.escape(x[0].upper()) + re.escape(x[1:]) for x in parts[1:])
                rx = re.compile(r"(?<![A-Za-z0-9])(?i:" + re.escape(parts[0]) + r")" + camel + r"(?![a-z0-9])")
                camels[rx.pattern] = (rx, nid)
        for t in ID_TOKEN.findall(text):  # the whole note, format keys included (session ids, keys, hashes)
            if UUID.fullmatch(t) or (re.search(r"[0-9]", t) and re.search(r"[A-Za-z]", t)):
                ids.setdefault(t.casefold(), nid)
                bare = re.sub(r"[-_]", "", t.casefold())
                if len(bare) >= 20:  # also found with its - and _ removed, changed or prefixed
                    bare_ids.setdefault(bare, nid)
        mine = set()
        for seg in note_segments(text):
            words = re.findall(r"[^\W_]+", fold(seg))
            mine |= {g for g in (tuple(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)) if wordy(g)}
        for g in mine:
            grams.setdefault(g, nid)
    return {"names": names, "camels": camels, "grams": grams, "ids": ids, "bare_ids": bare_ids, "count": n}


# ------------------------------------------------------------------------------------------------ scans
def entropy(s):
    c = Counter(s)
    return -sum(v / len(s) * math.log2(v / len(s)) for v in c.values())


def line_key(path, line):
    return hashlib.sha256(f"{path}\n{line.strip()}".encode("utf-8")).hexdigest()[:16]


ALLOW_KINDS = ("secret", "entropy", "notes")  # private terms, note file names and home paths are never excusable


def load_allow(root):
    """{(key, kind): path} from scripts/public-scan-allow.txt of the export: `<key> <path> <kind>  # reason` per line,
    kind `secret`, `entropy` or `notes:<run hash>` (a notes entry excuses only that one word run on that line, never a
    note's file name, slug or identifier)."""
    f = Path(root) / ALLOW_FILE
    out = {}
    if f.is_file():
        for l in f.read_text(encoding="utf-8").split("\n"):
            parts = l.split("#", 1)[0].split()
            if len(parts) == 3 and re.fullmatch(r"[0-9a-f]{16}", parts[0]) and (
                    parts[2] in ("secret", "entropy") or re.fullmatch(r"notes:[0-9a-f]{8}", parts[2])):
                out[(parts[0], parts[2])] = parts[1]
    return out


def run_hash(gram):
    return hashlib.sha256(" ".join(gram).encode("utf-8")).hexdigest()[:8]


def secret_kinds(line, secret_kind):
    kinds = [k for k in [secret_kind(line)] if k]
    kinds += [k for k, rx in EXTRA_SECRETS if rx.search(line)]
    for m in LOWER_KEY.finditer(line):
        s = m.group(0)
        if re.search(r"[a-z]", s) and re.search(r"[0-9]", s) and entropy(s) >= 4.0:
            kinds.append("lowercase_key")
            break
    return kinds


def scan(root, files, terms, secret_kind, notes):
    """Every finding in the exported files, by kind, plus "allowed" (reviewed lines). Findings never quote a term,
    a secret or a note's text."""
    res = {k: [] for k in STEPS}
    res["allowed"] = 0
    rxs = [(i + 1, term_regex(t)) for i, t in enumerate(terms)]
    rxs = [(i, rx) for i, rx in rxs if rx]
    allow = load_allow(root)
    owner = logins()
    grams = notes["grams"]
    seen = set()

    def hit(kind, msg):
        if (kind, msg) not in seen:
            seen.add((kind, msg))
            res[kind].append(msg)

    for rel in files:
        for i, rx in rxs:
            if rx.search(fold(rel)) or rx.search(fold(decoded(rel))):
                hit("private", f"{rel}: path contains private term #{i}")
        for pat, (rx, nid) in notes["names"].items():
            if rx.search(fold(rel)):
                hit("notes", f"{rel}: path has the file name of {nid}")
        for pat, (rx, nid) in notes.get("camels", {}).items():
            if rx.search(rel):
                hit("notes", f"{rel}: path has the file name of {nid}")
        raw = (Path(root) / rel).read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is None or "\0" in text:
            hit("unreadable", f"{rel}: not UTF-8 text or holds a NUL byte, cannot be scanned")
            continue
        idmap = notes.get("ids", {})
        for variant in {text, decoded(text), unsplit(text), unsplit(decoded(text))}:
            f = fold(variant)
            for m in ID_TOKEN.finditer(variant):
                nid = idmap.get(m.group(0).casefold())
                if nid:
                    hit("notes", f"{rel}:{_line(variant, m.start())}: an identifier from {nid}")
            squashed = re.sub(r"[-_]", "", variant.casefold())  # newlines kept, so line numbers still count
            for bare, nid in notes.get("bare_ids", {}).items():
                at = squashed.find(bare)
                if at >= 0:
                    hit("notes", f"{rel}:{_line(squashed, at)}: an identifier from {nid}")
            for i, rx in rxs:
                for m in rx.finditer(f):
                    hit("private", f"{rel}:{_line(f, m.start())}: private term #{i}")
            for pat, (rx, nid) in notes["names"].items():
                for m in rx.finditer(f):
                    hit("notes", f"{rel}:{_line(f, m.start())}: names the file of {nid}")
            for pat, (rx, nid) in notes.get("camels", {}).items():
                for m in rx.finditer(variant):
                    hit("notes", f"{rel}:{_line(variant, m.start())}: names the file of {nid}")
            if grams:
                ws = [(m.group(0), m.start()) for m in re.finditer(r"[^\W_]+", f)]
                lines = variant.split("\n")
                for j in range(len(ws) - SHINGLE + 1):
                    gram = tuple(w for w, _ in ws[j:j + SHINGLE])
                    nid = grams.get(gram)
                    if nid:
                        first, last = _line(f, ws[j][1]), _line(f, ws[j + SHINGLE - 1][1])
                        touched = [lines[n - 1] if n <= len(lines) else "" for n in range(first, last + 1)]
                        kind = "notes:" + run_hash(gram)
                        # every line the run touches must be reviewed for this very run
                        if all(allow.get((line_key(rel, src), kind)) == rel for src in touched):
                            res["allowed"] += 1
                        else:
                            keys = ",".join(line_key(rel, src) for src in touched)
                            hit("notes", f"{rel}:{first}: {SHINGLE} or more words in a row from {nid}; key {keys} "
                                         f"{kind}")
            for n, line in enumerate(f.split("\n"), 1):
                for m in HOME_PATH.finditer(line):
                    name = m.group(1).lower()
                    if name in owner or name not in PLACEHOLDER_USERS:
                        user = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
                        hit("home", f"{rel}:{n}: absolute home path of user #{user}")
        lines_to_check = list(enumerate(text.split("\n"), 1))
        dec = decoded(text)
        if dec != text:  # escaped secrets too, keyed by their decoded line
            lines_to_check += list(enumerate(dec.split("\n"), 1))
        for n, line in lines_to_check:
            key = line_key(rel, line)
            for kind in secret_kinds(line, secret_kind):
                if allow.get((key, "secret")) == rel:
                    res["allowed"] += 1
                else:
                    hit("secret", f"{rel}:{n}: looks like a secret ({kind}); key {line_key(rel, line)}")
            for m in TOKEN.finditer(line):
                s = m.group(0)
                if (re.search(r"[a-z]", s) and re.search(r"[A-Z]", s) and re.search(r"[0-9]", s)
                        and entropy(s) >= ENTROPY_MIN):
                    if allow.get((key, "entropy")) == rel:
                        res["allowed"] += 1
                    else:
                        hit("entropy", f"{rel}:{n}: high-entropy token ({len(s)} chars, {entropy(s):.2f} bits/char); "
                                       f"key {line_key(rel, line)}")
    return res


# ------------------------------------------------------------------------------------------------ export
def read_manifest(repo):
    try:
        text = git(repo, "show", f"HEAD:{MANIFEST}")
    except Refused:
        raise Refused(f"no {MANIFEST} at HEAD; the export lists every file it ships there")
    return [l.strip() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]


def classify(path, manifest):
    """("export", None), ("exclude", reason) or ("unknown", None) for a repo-relative path."""
    for rx, why in EXCLUDE:
        if re.fullmatch(rx, path):
            return "exclude", why
    if path in manifest:
        return "export", None
    return "unknown", None


def export(repo, out):
    """Write HEAD's manifest files into `out`; return (exported, excluded {path: reason})."""
    manifest = set(read_manifest(repo))
    raw = git(repo, "ls-tree", "-r", "-z", "--full-tree", "HEAD", binary=True)
    ignored = set(git(repo, "ls-files", "-ci", "--exclude-standard", "-z").split("\0")) - {""}
    entries, unknown, excluded, tracked = [], [], {}, set()
    for rec in raw.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        mode, kind, sha = meta.decode().split()
        path = path.decode("utf-8")
        tracked.add(path)
        what, why = classify(path, manifest)
        if path in ignored and what != "export":
            excluded[path] = "git-ignored"
            continue
        if what == "exclude":
            if path in manifest:
                raise Refused(f"{path} is in {MANIFEST} but also matches an exclusion ({why})")
            excluded[path] = why
        elif what == "unknown":
            unknown.append(path)
        elif kind != "blob" or mode not in ("100644", "100755"):
            raise Refused(f"{path}: a {kind} with mode {mode} (a link or submodule); only plain files are exported")
        else:
            entries.append((path, mode, sha))
    if unknown:
        raise Refused(f"tracked files that are neither in {MANIFEST} nor excluded (classify them): "
                      + ", ".join(sorted(unknown)))
    stale = sorted(manifest - tracked)
    if stale:
        raise Refused(f"{MANIFEST} lists files that are not tracked at HEAD: " + ", ".join(stale))
    out.mkdir(parents=True, exist_ok=True)
    exported = []
    for path, mode, sha in entries:
        # as a checkout writes it: HEAD's .gitattributes applied (bin/mind.cmd is CRLF on disk, LF in git)
        data = git(repo, "--attr-source=HEAD", "cat-file", "--filters", f"--path={path}", sha, binary=True)
        dest = out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        os.chmod(dest, 0o755 if mode == "100755" else 0o644)
        exported.append(path)
    readme = out / "docs" / "README-user.md"
    if not readme.is_file():
        raise Refused("docs/README-user.md is missing from the manifest; it becomes the public README.md")
    shutil.copyfile(readme, out / "README.md")
    exported.append("README.md")
    return sorted(exported), excluded


def tree_hashes(root):
    """{relative path: sha256} of every file under `root` except .git/."""
    out = {}
    for p in Path(root).rglob("*"):
        rel = p.relative_to(root).as_posix()
        if rel == ".git" or rel.startswith(".git/"):
            continue
        if p.is_symlink() or not p.is_file():
            if p.is_symlink():
                out[rel] = "symlink"
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def check_unchanged(out, hashes, when):
    now = tree_hashes(out)
    if now != hashes:
        added = sorted(set(now) - set(hashes))
        gone = sorted(set(hashes) - set(now))
        changed = sorted(k for k in set(now) & set(hashes) if now[k] != hashes[k])
        raise Refused(f"{when}: the export is not what was scanned (added {added[:5]}, gone {gone[:5]}, "
                      f"changed {changed[:5]})")


def run_step(cmd, cwd, env):
    r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, encoding="utf-8",
                       errors="replace")
    return r.returncode, (r.stdout + r.stderr).strip()


def find_claude():
    p = os.environ.get("KEEPSAKE_CLAUDE") or shutil.which("claude")
    return p if p and os.path.isabs(p) and os.access(p, os.X_OK) else None


def commit(out, version, hashes):
    empty_hooks = tempfile.mkdtemp()
    try:
        env = clean_env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", TZ="UTC",
                        GIT_AUTHOR_NAME=IDENTITY[0], GIT_AUTHOR_EMAIL=IDENTITY[1],
                        GIT_COMMITTER_NAME=IDENTITY[0], GIT_COMMITTER_EMAIL=IDENTITY[1])
        cfg = ["-c", f"user.name={IDENTITY[0]}", "-c", f"user.email={IDENTITY[1]}", "-c", "commit.gpgsign=false",
               "-c", f"core.hooksPath={empty_hooks}"]
        git(out, "init", "-q", "-b", "main", env=env)
        git(out, *cfg, "add", "-A", env=env)
        listed = set(git(out, "ls-files", "-co", "--exclude-standard", "-z", env=env).split("\0")) - {""}
        staged = set(git(out, "ls-files", "-z", env=env).split("\0")) - {""}
        if listed != set(hashes) or staged != set(hashes):
            raise Refused(f"git would not commit exactly the scanned files (missing {sorted(set(hashes) - staged)[:5]}, "
                          f"extra {sorted(listed - set(hashes))[:5]})")
        check_unchanged(out, hashes, "before the commit")
        git(out, *cfg, "commit", "-q", "-m", f"keepsake {version}: first public release", env=env)
        if git(out, "remote", env=env).strip():
            raise Refused("the new repository has a remote; it must have none")
        return git(out, "rev-parse", "HEAD", env=env).strip(), git(out, "log", "-1", "--format=%an <%ae>", env=env).strip()
    finally:
        shutil.rmtree(empty_hooks, ignore_errors=True)


def checks_on_a_copy(out, denylist, say, report):
    """check.sh and `claude plugin validate` on a throwaway copy of the export: nothing they write reaches OUT_DIR."""
    tmp = Path(tempfile.mkdtemp(prefix="keepsake-public-check-"))
    try:
        copy = tmp / "keepsake"
        shutil.copytree(out, copy, symlinks=True)
        env = clean_env(KEEPSAKE_REQUIRE_DENYLIST="1", KEEPSAKE_BENCH_DENYLIST=str(denylist))
        rc, text = run_step(["sh", "check.sh"], copy, env)
        report["check_sh"] = {"rc": rc, "tail": text.splitlines()[-25:]}
        say(f"export check.sh (on a throwaway copy): exit {rc}")
        for l in text.splitlines()[-25:]:
            say(f"  {l}")
        if rc:
            raise Refused("the exported tree's check.sh failed")
        claude = find_claude()
        if not claude:
            raise Refused("the claude CLI was not found (PATH or KEEPSAKE_CLAUDE); cannot run `claude plugin validate`")
        rc, text = run_step([claude, "plugin", "validate", str(copy)], copy, clean_env())
        report["validate"] = {"rc": rc, "tail": text.splitlines()[-15:]}
        say(f"claude plugin validate (on the copy): exit {rc}")
        for l in text.splitlines()[-15:]:
            say(f"  {l}")
        if rc:
            raise Refused("`claude plugin validate` failed on the exported tree")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out_dir")
    ap.add_argument("--repo", default=str(CODE), help="the private repository (default: this script's checkout)")
    ap.add_argument("--report", help="also write the report as JSON to this file (outside OUT_DIR)")
    ap.add_argument("--keep-on-failure", action="store_true", help="keep the exported files when a check fails")
    a = ap.parse_args(argv)
    report = {"ok": False, "steps": []}
    say = lambda s: (print(s, flush=True), report["steps"].append(s))
    out, created, wrote = None, False, False
    report_ok = bool(a.report) and not within(Path(os.path.abspath(os.path.expanduser(a.report))),
                                              Path(os.path.abspath(os.path.expanduser(a.out_dir))))
    try:
        repo = Path(git(Path(a.repo), "rev-parse", "--show-toplevel").strip())
        out = check_out_dir(a.out_dir, repo, a.report)
        terms, denylist = private_terms(repo)
        sys.path.insert(0, str(CODE))
        from mind import secret_kind  # noqa: E402  the same patterns keepsake uses to withhold secrets
        notes = notes_index()
        created = not out.exists()
        wrote = True  # from here on, everything in OUT_DIR was written by this run (it was empty or absent)
        files, excluded = export(repo, out)
        report.update(repo_head=git(repo, "rev-parse", "HEAD").strip(), out_dir=str(out), files=len(files),
                      top_level=sorted({f.split("/", 1)[0] + ("/" if "/" in f else "") for f in files}),
                      excluded=excluded, terms=len(terms), notes=notes["count"])
        say(f"exported {len(files)} files of {report['repo_head'][:7]} into {out}; left out {len(excluded)}")
        say(f"compared against {len(terms)} private terms and {notes['count']} memory notes (read-only)")
        if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
            say("note: the repository has uncommitted changes; they are not exported (HEAD only)")
        hashes = tree_hashes(out)
        if set(hashes) != set(files):
            raise Refused("the export folder does not hold exactly the exported files")
        res = scan(out, files, terms, secret_kind, notes)
        report["scan"] = {k: (v if isinstance(v, int) else len(v)) for k, v in res.items()}
        report["findings"] = {k: v for k, v in res.items() if not isinstance(v, int)}
        for k in STEPS:
            say(f"scan {k}: {len(res[k])} finding(s)")
            for f in res[k][:200]:
                say(f"  {f}")
        say(f"scan reviewed lines accepted from {ALLOW_FILE}: {res['allowed']}")
        if any(res[k] for k in STEPS):
            raise Refused("the scans found something; fix it in the private repository's files, commit, run again")
        check_unchanged(out, hashes, "after the scans")
        checks_on_a_copy(out, denylist, say, report)
        check_unchanged(out, hashes, "after check.sh and validate")
        version = (out / "VERSION").read_text(encoding="utf-8").strip() if (out / "VERSION").is_file() else "0"
        sha, who = commit(out, version, hashes)
        report.update(ok=True, commit=sha, author=who)
        say(f"READY: {out} is a new git repository with one commit {sha[:7]} by {who}, no remote; nothing was pushed")
        return 0
    except BaseException as e:
        say(f"NOT READY: {e if isinstance(e, Refused) else f'{type(e).__name__}: {e}'}")
        if out is not None and wrote and out.exists():
            if a.keep_on_failure and isinstance(e, Refused):
                shutil.rmtree(out / ".git", ignore_errors=True)
                say(f"the exported files are kept in {out} for inspection (no .git); delete the folder before a new run")
            elif created:
                shutil.rmtree(out, ignore_errors=True)
            else:  # an empty folder the user made: keep the folder, remove all this run wrote into it
                for child in out.iterdir():
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink()
        if not isinstance(e, Exception):
            raise
        return 1
    finally:
        if report_ok:
            Path(a.report).write_bytes(json.dumps(report, indent=1, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    sys.exit(main())
