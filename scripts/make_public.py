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
     - unreadable files (not UTF-8, or holding a NUL byte), except a binary pinned by its exact path and sha256 in
       scripts/public-binary-allow.txt (`<sha256> <path>  # what`: the app's icons and fonts); its path is still
       scanned, and a changed byte, another path or an unpinned binary is a finding.
     A lockfile's public checksum (`checksum = "<hex>"` in Cargo.lock, `"integrity": "sha512-..."` in
     package-lock.json) and a pin line of the binary list are scanned with that one value taken out, only in those
     files and only when the whole line has exactly that shape (CHECKSUM_LINES).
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

Update mode (B15): every later public update goes through this, never by hand.

  scripts/make-public.sh --update CLONE --message MSG [--push] [--repo DIR] [--report FILE]

  1. Checks CLONE, before anything is fetched or written: not inside the private repository (nor the repository inside
     it), ~/.claude or CLAUDE_CONFIG_DIR, and no --report file inside it; its own .git folder at its top; no
     .git/objects/info/alternates, .git/info/grafts, .git/commondir, refs/replace entries or non-empty
     .git/info/attributes; repo-local git config holds only what `git clone` writes, at the values it writes
     (core.repositoryformatversion=0, core.filemode=true, core.bare=false, core.logallrefupdates=true,
     core.ignorecase, core.precomposeunicode, core.symlinks, remote.origin.url/pushurl, remote.origin.fetch with the
     default refspec, branch.main.remote=origin, branch.main.merge=refs/heads/main; the remote and branch names compared
     case-sensitively, as git does): any other key (aliases, hooks,
     helpers, filters, proxies, insteadOf, includes, ...) is refused by name; no merge or rebase in progress; branch
     main; origin's fetch and push URLs exactly the public repo (https, git@ or ssh:// form, with or without .git;
     OWNER/NAME comes from `git config keepsake.publicRepo` in the private repository, since the name is a private term
     and never sits in an exported file; --expect-remote PATH replaces it only when KEEPSAKE_MAKE_PUBLIC_TEST=1 and only
     with a local path, for the test suite); no file marked assume-unchanged or skip-worktree; a clean tree (no staged,
     unstaged, untracked or ignored files) with no symbolic link, whose files are exactly what HEAD's tree checks out
     to; then `git fetch origin` and HEAD must equal origin/main (behind and diverged are refused; ahead only as in 5).
     Every git call in CLONE runs with global and system config off, no user-level git files (XDG_CONFIG_HOME an empty
     folder, core.attributesFile and core.excludesFile the null device), no GIT_* variables from the caller, the
     neutral identity, hooks off (an empty core.hooksPath), core.fsmonitor=false, never a prompt (stdin closed,
     GIT_TERMINAL_PROMPT=0, ssh in batch mode), no signing, no auto gc.
  2. MSG must be one line (no line breaks or control characters) and goes through the same scans as the files
     (private terms, notes, home paths, secrets; no reviewed-line exceptions). It is required when a commit is made.
  3. Steps 2-4 above build a READY export into a temp folder. NOT READY: CLONE is never touched.
  4. "Up to date" is decided from HEAD's tree (checked out through a throwaway index into a temp folder), not from
     the files on disk: when it equals the export by path, sha256 and executable bit, nothing is committed, exit 0.
     Otherwise the export is laid over CLONE (tracked files it no longer has removed, new and changed files written as
     exported, .git never touched), CLONE's whole work tree is compared with the export, `git add -A` must stage
     exactly the added, changed and removed paths, one commit by the neutral identity is made on top of origin/main,
     and what that commit checks out to must again equal the export byte for byte, its tree id must equal the tree
     git builds from the export in a throwaway index (no submodule, link or extra path), and the commit object must be
     exactly what this script writes. Any failure before the commit is
     made and checked resets CLONE to the fetched HEAD and removes everything untracked (the tree was clean before).
  5. --push only: `git push origin HEAD:main` (never --force, --force-with-lease or a + refspec), then origin's main
     must be the new commit. Without --push it stops after the commit; running again with --push resumes: a clean
     CLONE exactly one commit ahead of origin/main is pushed the same way only when that commit object is byte for
     byte what this script writes (tree, one parent = origin/main, author and committer the neutral identity in
     +0000, one line of message that passes the scans, no other header such as encoding or gpgsig) and its tree id is
     the tree id of a fresh READY export. A failed push keeps the commit for that.
  The report lists the added, changed and removed paths, the commit, whether it was resumed and whether it was pushed.
  A push over https needs a credential helper from the global config, which is off here; use the ssh form of the
  remote (with a key in ssh-agent: ssh runs in batch mode and never asks for a passphrase).
"""
import argparse, getpass, hashlib, html, json, math, os, re, shutil, subprocess, sys, tempfile, unicodedata
import urllib.parse
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent  # the checkout this script belongs to: mind.secret_kind comes from here

IDENTITY = ("keepsake contributors", "noreply@keepsake.invalid")  # neutral placeholder; .invalid is a reserved TLD
ALLOW_FILE = "scripts/public-scan-allow.txt"
BINARY_ALLOW_FILE = "scripts/public-binary-allow.txt"
MANIFEST = "scripts/public-manifest.txt"

# Tracked files that are left out, with the reason shown in the report.
EXCLUDE = [
    (r"NEXT-SESSION-PROMPT\.md|PLAN\.md|HANDOFF\.md|ROADMAP\.md", "private design history, roadmap, review rounds and session notes"),
    (r"README\.md", "the owner's developer README (his own setup); the public README is docs/README-user.md"),
    (r"AGENTS\.md\.bak.*", "old private agent instructions"),
    (r"(?!serve\.html$)[^/]+\.html", "decision and report pages written for the owner"),
    (r"eval/.*", "private retrieval eval: gold set built from the owner's notes, results with prompts, golden tools"),
    (r"docs/plans/.*", "internal implementation plans"),
    (r"docs/superpowers/.*", "internal designs and implementation plans (superpowers workflow)"),
    (r"docs/stale-note-sweep-[^/]*\.md", "audits of the owner's own memory notes"),
    (r"bench/B[0-9][^/]*\.md", "spike reports measured on the owner's live notes"),
    (r"bench/b[0-9]+_[^/]*\.py", "spike runners that read the owner's live notes"),
    (r"state/.*|bench/\.denylist|bench/\.cache/.*", "private data (never tracked; listed so it can never ship)"),
    (r"scripts/manual-check/.*|docs/manual-check-ar\.html", "the owner's hands-on check kit for the desktop app (his Mac, his "
     "Arabic guide)"),
    (r"docs/app-arabic-review\.html", "private page for the owner to check the Arabic UI strings"),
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
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env or clean_env(),
                       stdin=subprocess.DEVNULL)  # never a prompt read from the terminal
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
    # surrogatepass: a decoded escape ("\\udc80" in a test source) is a lone surrogate; same key as before for all
    # other text (surrogatepass only affects U+D800-U+DFFF)
    return hashlib.sha256(f"{path}\n{line.strip()}".encode("utf-8", "surrogatepass")).hexdigest()[:16]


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


def load_binary_pins(root):
    """{path: sha256} from scripts/public-binary-allow.txt of the export: `<sha256> <path>  # what it is` per line.
    A file that is not UTF-8 text (an icon, a font) passes only when its exact bytes are pinned under its exact path;
    anything else stays an unreadable finding (fail closed)."""
    f = Path(root) / BINARY_ALLOW_FILE
    out = {}
    if f.is_file():
        for l in f.read_text(encoding="utf-8").split("\n"):
            parts = l.split("#", 1)[0].split()
            if len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
                out[parts[1]] = parts[0]
    return out


# Reviewed line shapes whose one value is a public checksum, not a secret: (which files, the whole stripped line with
# the checksum as group "h"). Only that value is taken out; the rest of the line is still scanned, and the same line
# in any other file, or with anything around it, is scanned as it is.
CHECKSUM_LINES = [
    (lambda rel: rel.rsplit("/", 1)[-1] == "Cargo.lock", re.compile(r'checksum = "(?P<h>[0-9a-f]{64})"')),
    (lambda rel: rel.rsplit("/", 1)[-1] == "package-lock.json",
     re.compile(r'"integrity": "(?P<h>sha(?:1|256|384|512)-[A-Za-z0-9+/]+={0,2})",?')),
    (lambda rel: rel == BINARY_ALLOW_FILE, re.compile(r"(?P<h>[0-9a-f]{64}) \S+(?:\s+#.*)?")),
]


def without_checksum(rel, line):
    """`line` with its checksum value removed when it has one of the reviewed CHECKSUM_LINES shapes for `rel`
    (and True), else (`line`, False)."""
    s = line.strip()
    for applies, rx in CHECKSUM_LINES:
        m = applies(rel) and rx.fullmatch(s)
        if m:
            return s[:m.start("h")] + s[m.end("h"):], True
    return line, False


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
    pins = load_binary_pins(root)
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
            if pins.get(rel) == hashlib.sha256(raw).hexdigest():
                res["allowed"] += 1  # a reviewed binary, pinned by path and content
                continue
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
            line, shaped = without_checksum(rel, line)
            if shaped:
                res["allowed"] += 1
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
        # (never a user-level attributes file: only HEAD's own .gitattributes decide the bytes)
        data = git(repo, "-c", f"core.attributesFile={os.devnull}", "--attr-source=HEAD", "cat-file", "--filters",
                   f"--path={path}", sha, binary=True)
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


def neutral_env():
    """git with no global or system config, no GIT_* from the caller, and the neutral identity."""
    return clean_env(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", TZ="UTC",
                     GIT_AUTHOR_NAME=IDENTITY[0], GIT_AUTHOR_EMAIL=IDENTITY[1],
                     GIT_COMMITTER_NAME=IDENTITY[0], GIT_COMMITTER_EMAIL=IDENTITY[1])


def commit(out, version, hashes):
    empty_hooks = tempfile.mkdtemp()
    try:
        env = neutral_env()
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


# ------------------------------------------------------------------------------------------------ update (B15)
PUBLIC_REPO_KEY = "keepsake.publicRepo"  # OWNER/NAME in the private repo's own git config; never in an exported file
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
# Repo-local git config: only what `git clone` itself writes, at the values it writes (an allow-list). Anything else
# (aliases, hooks, helpers, filters, proxies, insteadOf, includes, replace refs, ...) could run a program, send the
# push elsewhere, or change what git reads or writes, and is refused by name.
BOOL = {"true", "false"}
FRESH_CLONE = {
    "core.repositoryformatversion": {"0"},
    "core.filemode": {"true"},
    "core.bare": {"false"},
    "core.logallrefupdates": {"true"},
    "core.ignorecase": BOOL,
    "core.precomposeunicode": BOOL,
    "core.symlinks": BOOL,
    "remote.origin.url": None,  # None: any value here, checked against the public repo below
    "remote.origin.pushurl": None,
    "remote.origin.fetch": {"+refs/heads/*:refs/remotes/origin/*", "+refs/heads/main:refs/remotes/origin/main"},
    "branch.main.remote": {"origin"},
    "branch.main.merge": {"refs/heads/main"},
}
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply")
TEST_ENV = "KEEPSAKE_MAKE_PUBLIC_TEST"  # --expect-remote is accepted only when this is 1 (the test suite sets it)


def public_remotes(repo):
    """The origin URLs that name the public repo: https, git@ and ssh:// forms, with or without .git. The repo comes
    from `git config keepsake.publicRepo OWNER/NAME` in the private repository (its name is a private term, so it is
    never written into a file that is exported)."""
    r = subprocess.run(["git", "-C", str(repo), "config", "--get", PUBLIC_REPO_KEY], capture_output=True,
                       env=clean_env())
    try:
        slug = r.stdout.decode("utf-8").strip()
    except UnicodeDecodeError:
        slug = "\0"
    if r.returncode or not slug:
        raise Refused(f"no public repository configured: run `git config {PUBLIC_REPO_KEY} OWNER/NAME` in the "
                      f"private repository")
    name = slug.split("/")[-1]
    if not SLUG.fullmatch(slug) or name in (".", "..") or name.endswith(".git"):
        raise Refused(f"{PUBLIC_REPO_KEY} must be OWNER/NAME (letters, digits, - . _)")
    forms = {f"https://github.com/{slug}", f"git@github.com:{slug}", f"ssh://git@github.com/{slug}"}
    return forms | {f + ".git" for f in forms}


def check_message(msg):
    if msg is None or not msg.strip():
        raise Refused("--message is required with --update (one line saying what changed)")
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in msg):
        raise Refused("--message must be one line of text (no line breaks or control characters)")
    return msg.strip()


def scan_message(msg, prep):
    """The commit message goes through the same scans as the files, with no reviewed-line exceptions."""
    terms, _, secret_kind, notes = prep
    d = Path(tempfile.mkdtemp(prefix="keepsake-public-msg-"))
    try:
        (d / "message").write_bytes(msg.encode("utf-8"))
        res = scan(d, ["message"], terms, secret_kind, notes)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    kinds = sorted(k for k in STEPS if res[k])
    if kinds or res["allowed"]:
        raise Refused(f"the commit message holds something private or secret ({', '.join(kinds)}); reword it")


def names_git_dir(rel):
    """True when a path component reads as `.git` (any case, invisible characters, trailing dots or spaces, or an
    8.3 short name): writing it would write into the repository's own folder on some file systems."""
    for c in rel.split("/"):
        f = fold(c).rstrip(". ")
        if f == ".git" or re.fullmatch(r"git~\d+", f):
            return True
    return False


def tree_state(root):
    """{relative path: (sha256 or "symlink", executable)} of every file under `root` except .git/."""
    out = {}
    for rel, h in tree_hashes(root).items():
        out[rel] = (h, h != "symlink" and bool(os.stat(Path(root) / rel).st_mode & 0o100))
    return out


class Clone:
    """git in CLONE: global and system config off, no user-level git files (XDG_CONFIG_HOME is an empty folder,
    core.attributesFile and core.excludesFile point at the null device), no GIT_* from the caller, the neutral
    identity, hooks off (an empty hooksPath), fsmonitor off, never a prompt (GIT_TERMINAL_PROMPT=0, ssh in batch mode,
    stdin closed), no background maintenance, no ext:: transport, no signing."""
    def __init__(self, path, empty_dir):
        self.path = path
        self.env = neutral_env()
        self.env.update(XDG_CONFIG_HOME=str(empty_dir), GIT_TERMINAL_PROMPT="0",
                        GIT_SSH_COMMAND="ssh -o BatchMode=yes")
        self.cfg = ["-c", f"core.hooksPath={empty_dir}", "-c", "core.fsmonitor=false",
                    "-c", f"core.attributesFile={os.devnull}", "-c", f"core.excludesFile={os.devnull}",
                    "-c", f"user.name={IDENTITY[0]}", "-c", f"user.email={IDENTITY[1]}", "-c", "commit.gpgsign=false",
                    "-c", "push.gpgSign=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false",
                    "-c", "protocol.ext.allow=never"]

    def __call__(self, *args, binary=False):
        return git(self.path, *self.cfg, *args, env=self.env, binary=binary)

    def ok(self, *args):
        try:
            self(*args)
            return True
        except Refused:
            return False


def check_clone_path(arg, repo, report):
    clone = Path(os.path.realpath(os.path.abspath(os.path.expanduser(arg))))
    if within(clone, repo):
        raise Refused(f"{clone} is inside the private repository; use a clone outside it")
    if within(repo, clone):
        raise Refused(f"the private repository is inside {clone}; use a clone elsewhere")
    for base in {Path.home() / ".claude", Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")}:
        if within(clone, base):
            raise Refused(f"{clone} is under {base}; never update a clone under Claude Code's folder")
    if report and within(Path(os.path.abspath(os.path.expanduser(report))), clone):
        raise Refused(f"--report {report} is inside {clone}; write the report somewhere else")
    dotgit = clone / ".git"
    if not clone.is_dir() or dotgit.is_symlink() or not dotgit.is_dir():
        raise Refused(f"{clone} is not the top of a git clone (no .git folder there)")
    return clone


def head_state(cg):
    """{path: (sha256, executable)} of what a checkout of CLONE's HEAD writes, byte for byte: the tree is written into
    a temp folder through a throwaway index (CLONE's own index and files are not touched), with the tree's own
    .gitattributes applied as the export applies the private repo's, never a user-level attributes file. A link reads
    as "symlink"; a submodule is not written, so it reads as missing."""
    d = Path(tempfile.mkdtemp(prefix="keepsake-head-"))
    try:
        env = dict(cg.env, GIT_INDEX_FILE=str(d / "index"))
        git(cg.path, *cg.cfg, "read-tree", "HEAD", env=env)
        git(cg.path, *cg.cfg, "checkout-index", "-a", "-f", f"--prefix={d / 'tree'}/", env=env)
        return tree_state(d / "tree") if (d / "tree").is_dir() else {}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def check_git_dir(clone):
    """Files in CLONE's .git that would make git read objects, history or refs from elsewhere or swap commits."""
    g = clone / ".git"
    alt = g / "objects" / "info" / "alternates"
    if alt.is_file() and alt.read_bytes().strip():
        raise Refused("CLONE borrows objects from another repository (.git/objects/info/alternates); use a fresh clone")
    for name, why in (("info/grafts", "rewrites history (.git/info/grafts)"),
                      ("commondir", "shares its git folder with another one (.git/commondir)")):
        if (g / name).exists():
            raise Refused(f"CLONE {why}; use a fresh clone")
    replace = g / "refs" / "replace"
    packed = g / "packed-refs"
    if (replace.is_dir() and any(replace.rglob("*"))) or (packed.is_file() and b" refs/replace/" in packed.read_bytes()):
        raise Refused("CLONE has refs/replace entries, which swap one commit for another; use a fresh clone")
    attrs = g / "info" / "attributes"
    if attrs.is_file() and attrs.read_bytes().strip():
        raise Refused(".git/info/attributes is not empty in CLONE; it could change what git stores; use a fresh clone")


def config_key(key):
    """A config key as FRESH_CLONE spells it: section and variable name folded to lower case (git ignores their case),
    the subsection kept as it is (`remote.Origin.url` names another remote than `remote.origin.url`)."""
    parts = key.split(".")
    if len(parts) < 3:
        return key.lower()
    return ".".join([parts[0].lower(), *parts[1:-1], parts[-1].lower()])


def export_tree_id(cg, out, want):
    """The tree id git makes of the export: every exported file added through a throwaway index (as `git add` in CLONE
    would store it: the export's own .gitattributes, no user-level files, nothing ignored), plain files with mode
    100644 or 100755 only. A tree with a submodule, a link, an extra or a case-colliding path has another id."""
    d = Path(tempfile.mkdtemp(prefix="keepsake-tree-"))
    try:
        env = dict(cg.env, GIT_INDEX_FILE=str(d / "index"))
        git(cg.path, *cg.cfg, f"--work-tree={out}", "add", "-A", "-f", "--", ".", env=env)
        listed = {}
        for rec in git(cg.path, *cg.cfg, "ls-files", "-s", "-z", env=env).split("\0"):
            if rec:
                meta, path = rec.split("\t", 1)
                listed[path] = meta.split()[0]
        if listed != {p: ("100755" if x else "100644") for p, (_, x) in want.items()}:
            raise Refused("the export does not add up to a tree of plain files (paths or modes differ)")
        return git(cg.path, *cg.cfg, "write-tree", env=env).strip()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def check_commit_object(cg, sha, parent, tree):
    """The commit object is byte for byte what this script makes: `tree`, one `parent`, author and committer the
    neutral identity in +0000, a blank line, one line of message. No other header (encoding, gpgsig, mergetag, ...).
    Returns the message."""
    raw = git(cg.path, *cg.cfg, "cat-file", "commit", sha, env=cg.env, binary=True)
    who = re.escape(f"{IDENTITY[0]} <{IDENTITY[1]}>".encode("utf-8"))
    m = re.fullmatch(rb"tree ([0-9a-f]{40}|[0-9a-f]{64})\nparent ([0-9a-f]{40}|[0-9a-f]{64})\n"
                     rb"author " + who + rb" [0-9]{1,12} \+0000\ncommitter " + who + rb" [0-9]{1,12} \+0000\n"
                     rb"\n([^\n]+)\n", raw)
    if not m or m.group(1).decode() != tree or m.group(2).decode() != parent:
        raise Refused(f"{sha[:7]} is not exactly a commit this script makes (its headers, identity, time zone, parent "
                      f"or tree differ)")
    try:
        return check_message(m.group(3).decode("utf-8"))
    except UnicodeDecodeError:
        raise Refused(f"{sha[:7]} is not exactly a commit this script makes (its message is not UTF-8)") from None


def one_neutral_commit(cg, head, upstream):
    """True when HEAD is exactly one non-merge commit on top of origin/main, made by the neutral identity."""
    neutral = f"{IDENTITY[0]} <{IDENTITY[1]}>"
    return (cg("rev-list", "--count", f"{upstream}..{head}").strip() == "1"
            and cg("rev-list", "--parents", "-n", "1", head).split() == [head, upstream]
            and cg("log", "-1", "--format=%an <%ae>|%cn <%ce>", head).strip() == f"{neutral}|{neutral}")


def check_clone(cg, allowed, say, resume_ok=False):
    """Step 1 of --update. Returns (HEAD, fetched origin/main, resume): resume is True only with --push when CLONE is
    one commit by the neutral identity ahead of origin/main (a push that failed); otherwise HEAD == origin/main."""
    clone = cg.path
    check_git_dir(clone)  # before any git call: commondir or alternates change what git itself reads
    refused = []
    raw = cg("config", "--list", "--show-scope", "-z").split("\0")
    for scope, entry in zip(raw[0::2], raw[1::2]):
        if scope == "command":  # this script's own -c settings
            continue
        key, _, value = entry.partition("\n")
        ok = FRESH_CLONE.get(config_key(key), ())
        if ok is not None and value.strip() not in ok and value.strip().lower() not in ok:
            refused.append(key)
    if refused:
        raise Refused(f"CLONE's git config sets {', '.join(sorted(set(refused)))}, which a fresh clone does not; it "
                      f"could run a program or change what git writes; remove it (git config --unset) or use a fresh "
                      f"clone")
    top = Path(os.path.realpath(cg("rev-parse", "--show-toplevel").strip()))
    gdir = Path(os.path.realpath(cg("rev-parse", "--absolute-git-dir").strip()))
    if top != clone or gdir != Path(os.path.realpath(clone / ".git")):
        raise Refused(f"{clone} is not the top of a git clone (its work tree or git folder is elsewhere)")
    if cg("for-each-ref", "refs/replace/").strip():
        raise Refused("CLONE has refs/replace entries, which swap one commit for another; use a fresh clone")
    if [n for n in IN_PROGRESS if (clone / ".git" / n).exists()]:
        raise Refused("CLONE has a merge, rebase, cherry-pick, revert or bisect in progress; finish or abort it")
    if not cg.ok("symbolic-ref", "-q", "HEAD") or cg("symbolic-ref", "-q", "HEAD").strip() != "refs/heads/main":
        raise Refused("CLONE is not on branch main; check out main")
    urls = cg("config", "--get-all", "remote.origin.url").split("\n") if cg.ok("config", "--get-all",
                                                                                  "remote.origin.url") else []
    urls = [u for u in urls if u]
    pushes = [u for u in cg("config", "--get-all", "remote.origin.pushurl").split("\n") if u] if cg.ok(
        "config", "--get-all", "remote.origin.pushurl") else []
    if len(urls) == 1:  # what git will really use (insteadOf is refused above; this is a second look)
        pushes += [u for u in cg("remote", "get-url", "--push", "--all", "origin").split("\n") if u]
        urls += [u for u in cg("remote", "get-url", "--all", "origin").split("\n") if u]
    if len(set(urls)) != 1 or not set(urls + pushes) <= allowed:
        raise Refused(f"CLONE's origin is not the public repository (fetch {sorted(set(urls))}, push "
                      f"{sorted(set(pushes))}); expected one of {sorted(allowed)}")
    flagged = [e[2:] for e in cg("ls-files", "-v", "-z").split("\0") if e and (e[0].islower() or e[0] == "S")]
    if flagged:
        raise Refused(f"CLONE marks files assume-unchanged or skip-worktree ({flagged[:3]}), so git would not see "
                      f"their changes; clear the flags (git update-index --no-assume-unchanged / --no-skip-worktree)")
    status = cg("status", "--porcelain", "-z", "--untracked-files=all", "--ignored")
    if status.strip("\0"):
        raise Refused("CLONE's work tree is not clean (staged, unstaged, untracked or ignored files); commit, stash or "
                      "remove them, or use a fresh clone")
    disk = tree_state(clone)
    links = sorted(p for p, (h, _) in disk.items() if h == "symlink")
    if links:
        raise Refused(f"CLONE holds a symbolic link ({links[:3]}); the public tree has none; use a fresh clone")
    if disk != head_state(cg):
        raise Refused("CLONE's files are not what HEAD holds (bytes or executable bits); use a fresh clone")
    cg("fetch", "-q", "--no-tags", "--no-recurse-submodules", "origin", "+refs/heads/main:refs/remotes/origin/main")
    head = cg("rev-parse", "--verify", "HEAD").strip()
    upstream = cg("rev-parse", "--verify", "refs/remotes/origin/main").strip()
    resume = False
    if head != upstream:
        if cg.ok("merge-base", "--is-ancestor", head, upstream):
            raise Refused(f"CLONE is behind origin/main ({head[:7]} < {upstream[:7]}); pull first (git pull --ff-only)")
        if not cg.ok("merge-base", "--is-ancestor", upstream, head):
            raise Refused(f"CLONE and origin/main have diverged ({head[:7]} vs {upstream[:7]}); start from a fresh "
                          f"clone")
        if not (resume_ok and one_neutral_commit(cg, head, upstream)):
            raise Refused(f"CLONE is ahead of origin/main ({head[:7]} > {upstream[:7]}); only --push resumes one "
                          f"commit by {IDENTITY[0]} that is exactly this export; otherwise drop its own commits")
        resume = True
    say(f"CLONE {clone}: origin is the public repository, branch main, clean, "
        + (f"one neutral commit {head[:7]} ahead of origin/main {upstream[:7]} (resuming its push)" if resume
           else f"at origin/main {head[:7]}"))
    return head, upstream, resume


def overlay(clone, out, want, added, changed, removed):
    """Remove the tracked files the export no longer has, write the new and changed ones (bytes and executable bit as
    exported). Never touches .git and never writes through a link."""
    bad = [p for p in list(want) + removed if names_git_dir(p)]
    if bad:
        raise Refused(f"a path names the git folder ({bad[:3]}); refusing to write it")
    for rel in removed:
        (clone / rel).unlink()
    for rel in removed:  # folders left empty go too (git does not track folders)
        d = (clone / rel).parent
        while d != clone and d.is_dir() and not d.is_symlink() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
    for rel in added + changed:
        dest = clone / rel
        for parent in reversed(dest.relative_to(clone).parents):
            p = clone / parent
            if p.is_symlink() or (p.exists() and not p.is_dir()):
                raise Refused(f"{parent} in CLONE is a link or a file where the export has a folder")
        if dest.is_symlink() or dest.is_dir():
            raise Refused(f"{rel} in CLONE is a link or a folder where the export has a file")
        dest.parent.mkdir(parents=True, exist_ok=True)
        new = dest.parent / f".{dest.name}.keepsake-new"
        new.write_bytes((out / rel).read_bytes())
        os.chmod(new, 0o755 if want[rel][1] else 0o644)
        os.replace(new, dest)  # a new file: never writes through a hard link to an old one


def verify_overlay(clone, out, want, hashes):
    """CLONE's whole work tree (tracked and untracked, except .git) is byte for byte the export, executable bits too."""
    check_unchanged(out, hashes, "before the overlay check")
    now = tree_state(clone)
    if now != want:
        extra = sorted(set(now) - set(want))
        gone = sorted(set(want) - set(now))
        diff = sorted(k for k in set(now) & set(want) if now[k] != want[k])
        raise Refused(f"after the overlay CLONE is not the export (extra {extra[:5]}, missing {gone[:5]}, "
                      f"different {diff[:5]})")


def commit_update(cg, msg, orig, added, changed, removed, want, out):
    """`git add -A`, check git staged exactly the changed set, one commit by the neutral identity, check it."""
    cg("add", "-A")
    parts = cg("diff", "--cached", "--name-status", "--no-renames", "-z").split("\0")
    staged = {parts[i + 1]: parts[i] for i in range(0, len(parts) - 1, 2) if parts[i]}
    expect = {**{p: "A" for p in added}, **{p: "M" for p in changed}, **{p: "D" for p in removed}}
    if staged != expect:
        raise Refused(f"git staged something else than the changed files (extra "
                      f"{sorted(set(staged.items()) - set(expect.items()))[:5]}, missing "
                      f"{sorted(set(expect.items()) - set(staged.items()))[:5]})")
    tracked = set(cg("ls-files", "-z").split("\0")) - {""}
    status = [e for e in cg("status", "--porcelain", "-z", "--untracked-files=all", "--ignored").split("\0") if e]
    if tracked != set(want) or any(e[:2] in ("??", "!!") for e in status):
        raise Refused("after `git add -A` the index is not exactly the export")
    if tree_state(cg.path) != want:
        raise Refused("CLONE changed while it was being staged")
    cg("commit", "-q", "--cleanup=verbatim", "-m", msg)
    sha = cg("rev-parse", "--verify", "HEAD").strip()
    who = cg("log", "-1", "--format=%an <%ae>|%cn <%ce>").strip()
    neutral = f"{IDENTITY[0]} <{IDENTITY[1]}>"
    if cg("rev-parse", "--verify", "HEAD^").strip() != orig or who != f"{neutral}|{neutral}":
        raise Refused("the new commit is not one commit by the neutral identity on top of origin/main")
    if cg("log", "-1", "--format=%B").rstrip("\n") != msg:
        raise Refused("the commit message is not the one given")
    if head_state(cg) != want:  # what a checkout of the commit writes, byte for byte, is the scanned export
        raise Refused("the committed tree is not the export (paths, bytes or file modes differ)")
    tree = cg("rev-parse", "--verify", "HEAD^{tree}").strip()
    if tree != export_tree_id(cg, out, want):  # no submodule, link or extra path a checkout would not show
        raise Refused("the committed tree is not the tree of the export")
    if check_commit_object(cg, sha, orig, tree) != msg:
        raise Refused("the commit message is not the one given")
    if cg("status", "--porcelain", "-z", "--untracked-files=all", "--ignored").strip("\0"):
        raise Refused("CLONE is not clean after the commit")
    return sha


def push_update(cg):
    """A plain fast-forward push of HEAD to origin's main: never --force, --force-with-lease or a + refspec."""
    cg("push", "-q", "--no-follow-tags", "--recurse-submodules=no", "--no-signed", "origin", "HEAD:main")


def verify_push(cg, sha):
    remote = cg("ls-remote", "origin", "refs/heads/main").split()
    if not remote or remote[0] != sha:
        raise Refused("origin's main is not the new commit")


def restore(cg, orig, before, say):
    """Back to the fetched HEAD: tracked files reset, everything untracked removed (the tree was clean before, so
    anything untracked was written by this run)."""
    cg("reset", "-q", "--hard", orig)
    cg("clean", "-q", "-ffdx")
    if tree_state(cg.path) == before:
        say(f"CLONE restored to {orig[:7]}: work tree as before this run")
    else:
        say(f"WARNING: CLONE was reset to {orig[:7]} but its files differ from before this run; check it by hand")


def check_expect_remote(url):
    if os.environ.get(TEST_ENV) != "1":
        raise Refused(f"--expect-remote is for tests only ({TEST_ENV}=1); the public repo comes from "
                      f"`git config {PUBLIC_REPO_KEY}`")
    if "://" in url or re.match(r"[^/]*:", url) or not os.path.isabs(url):
        raise Refused("--expect-remote must be a local path (an absolute path to a test repository)")
    return {url}


def update_main(a):
    report = {"ok": False, "steps": [], "mode": "update",
              "update": {"added": [], "changed": [], "removed": [], "commit": None, "pushed": False, "resumed": False}}
    say = lambda s: (print(s, flush=True), report["steps"].append(s))
    clone_guess = Path(os.path.realpath(os.path.abspath(os.path.expanduser(a.update))))
    report_ok = bool(a.report) and not within(Path(os.path.abspath(os.path.expanduser(a.report))), clone_guess)
    tmp, empty_dir, cg, orig, before = None, None, None, None, None
    touched = committed = pushing = pushed_cmd = False
    try:
        msg = check_message(a.message) if a.message is not None else None
        repo = Path(git(Path(a.repo), "rev-parse", "--show-toplevel").strip())
        allowed = check_expect_remote(a.expect_remote) if a.expect_remote is not None else public_remotes(repo)
        clone = check_clone_path(a.update, repo, a.report)
        empty_dir = tempfile.mkdtemp(prefix="keepsake-empty-")
        cg = Clone(clone, empty_dir)
        head, orig, resume = check_clone(cg, allowed, say, resume_ok=a.push)
        prep = prepare(repo)
        if resume:  # its message is published too: the same rules and scans
            own_tree = cg("rev-parse", "--verify", f"{head}^{{tree}}").strip()
            scan_message(check_commit_object(cg, head, orig, own_tree), prep)
        elif msg is not None:
            scan_message(msg, prep)
        tmp = Path(tempfile.mkdtemp(prefix="keepsake-public-update-"))
        if within(tmp, clone) or within(tmp, repo):
            raise Refused(f"the temp folder {tmp} is inside CLONE or the private repository; set TMPDIR elsewhere")
        out = tmp / "export"
        files, hashes, version = build(repo, out, prep, say, report)
        want, at_head = tree_state(out), head_state(cg)
        if resume:
            same_tree = cg("rev-parse", "--verify", f"{head}^{{tree}}").strip() == export_tree_id(cg, out, want)
            if at_head != want or not same_tree:
                raise Refused(f"CLONE is ahead of origin/main by its own commit {head[:7]}, but that commit is not this "
                              f"export; drop it (git reset --hard origin/main) and run again")
            committed = True
            report["update"].update(commit=head, resumed=True)
            sha = head
            say(f"resuming: {head[:7]} by {IDENTITY[0]} is exactly this export")
        else:
            before = tree_state(clone)  # equal to at_head: checked in check_clone
            added = sorted(set(want) - set(at_head))
            removed = sorted(set(at_head) - set(want))
            changed = sorted(p for p in set(want) & set(at_head) if want[p] != at_head[p])
            report["update"].update(added=added, changed=changed, removed=removed)
            if not (added or changed or removed):
                report["ok"] = True
                say(f"READY and up to date: HEAD {orig[:7]} of CLONE already is this export; nothing committed or "
                    f"pushed")
                return 0
            if msg is None:
                raise Refused("--message is required with --update (one line saying what changed)")
            say(f"changes: {len(added)} added, {len(changed)} changed, {len(removed)} removed")
            for kind, paths in (("added", added), ("changed", changed), ("removed", removed)):
                for p in paths:
                    say(f"  {kind} {p}")
            touched = True
            overlay(clone, out, want, added, changed, removed)
            verify_overlay(clone, out, want, hashes)
            sha = commit_update(cg, msg, orig, added, changed, removed, want, out)
            committed = True
            report["update"]["commit"] = sha
            say(f"committed {sha[:7]} on top of {orig[:7]} by {IDENTITY[0]} <{IDENTITY[1]}>")
        if a.push:
            pushing = True
            push_update(cg)
            pushed_cmd = True
            verify_push(cg, sha)
            report["update"]["pushed"] = True
            report["ok"] = True
            web = min(allowed, key=lambda u: (not u.startswith("https://"), u))
            say(f"PUSHED: origin main is now {sha[:7]} (fast-forward). Watch CI: gh run list -R {web}")
        else:
            report["ok"] = True
            say(f"READY, not pushed (no --push). To push it, run again with --push: scripts/make-public.sh --update "
                f"{clone} --push (it resumes this commit and runs git push origin HEAD:main)")
        return 0
    except BaseException as e:
        say(f"NOT READY: {e if isinstance(e, Refused) else f'{type(e).__name__}: {e}'}")
        if touched and not committed:
            try:
                restore(cg, orig, before, say)
            except Exception as r:
                say(f"WARNING: restoring CLONE failed ({r}); reset it by hand: git reset --hard {orig} && git clean -fdx")
        elif pushed_cmd:
            say("push command succeeded; could not verify origin/main: check the public repository "
                "(git ls-remote origin refs/heads/main) before anything else")
        elif pushing:
            say(f"the push failed; the commit stays in CLONE. Fix the cause, then run again with --push (it resumes "
                f"this commit), or drop it (git reset --hard {orig})")
        elif committed:
            say(f"the commit stays in CLONE, not pushed; run again with --push to push it, or drop it "
                f"(git reset --hard {orig})")
        if not isinstance(e, Exception):
            raise
        return 1
    finally:
        for d in (tmp, empty_dir):
            if d:
                shutil.rmtree(d, ignore_errors=True)
        if report_ok:
            Path(a.report).write_bytes(json.dumps(report, indent=1, ensure_ascii=False).encode("utf-8"))


def prepare(repo):
    """What every scan needs: the private terms (refused without a denylist), keepsake's secret patterns and the
    owner's notes (read-only)."""
    terms, denylist = private_terms(repo)
    sys.path.insert(0, str(CODE))
    from mind import secret_kind  # noqa: E402  the same patterns keepsake uses to withhold secrets
    return terms, denylist, secret_kind, notes_index()


def build(repo, out, prep, say, report):
    """Steps 2-4: export HEAD into `out` (empty or absent), scan it, run check.sh and validate on a copy, and check
    that `out` still holds exactly what was scanned. Returns (files, {path: sha256}, version); raises Refused."""
    terms, denylist, secret_kind, notes = prep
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
    return files, hashes, version


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out_dir", nargs="?")
    ap.add_argument("--repo", default=str(CODE), help="the private repository (default: this script's checkout)")
    ap.add_argument("--report", help="also write the report as JSON to this file (outside OUT_DIR and CLONE)")
    ap.add_argument("--keep-on-failure", action="store_true", help="keep the exported files when a check fails")
    ap.add_argument("--update", metavar="CLONE", help="lay a fresh READY export over CLONE, a checkout of the published repository")
    ap.add_argument("--message", help="with --update: the commit message (one line, scanned like the files)")
    ap.add_argument("--push", action="store_true", help="with --update: then `git push origin HEAD:main`")
    ap.add_argument("--expect-remote", help="with --update, for tests only: the exact origin URL to require")
    a = ap.parse_args(argv)
    if a.update is not None:
        if a.out_dir is not None or a.keep_on_failure:
            ap.error("--update takes no OUT_DIR and no --keep-on-failure")
        return update_main(a)
    if a.out_dir is None:
        ap.error("OUT_DIR (or --update CLONE) is required")
    if a.message is not None or a.push or a.expect_remote is not None:
        ap.error("--message, --push and --expect-remote go with --update CLONE")
    report = {"ok": False, "steps": []}
    say = lambda s: (print(s, flush=True), report["steps"].append(s))
    out, created, wrote = None, False, False
    report_ok = bool(a.report) and not within(Path(os.path.abspath(os.path.expanduser(a.report))),
                                              Path(os.path.abspath(os.path.expanduser(a.out_dir))))
    try:
        repo = Path(git(Path(a.repo), "rev-parse", "--show-toplevel").strip())
        out = check_out_dir(a.out_dir, repo, a.report)
        prep = prepare(repo)
        created = not out.exists()
        wrote = True  # from here on, everything in OUT_DIR was written by this run (it was empty or absent)
        files, hashes, version = build(repo, out, prep, say, report)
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
