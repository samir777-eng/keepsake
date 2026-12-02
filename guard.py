"""PreToolUse(Bash) tripwire for memory decisions — the Python successor of guard.sh (runs on Windows too). It denies
everything guard.sh denies and, through a shell-word parser, the same invocations behind prefixes (env, VAR=, exec,
command -p, nohup, time -p, sudo, xargs, nice, timeout, chronic, parallel, uv run, arch, caffeinate, if/then, { },
backticks), inside the commands that carry a command (bash -c/-lc/-ec…, sh -c, cmd /c, pwsh -Command, eval, env -S,
find -exec, watch, script -c, `echo … | sh`, osascript -e 'do shell script "…"'), with options around the subcommand,
with any python3.N / python3.Nt / pypy3, and in Windows forms (py -3 / python3.12 / mind.exe / backslash paths /
python -m mind). A command built at run time ($(…), variables) is not seen.

B13: also the tools registry <data dir>/tools.json (the same Bash/PowerShell writes and file tools as the ledger), and
`mind tools approve` as a decision. Review I1: writes whose TARGET is the data or the state folder itself (cp/mv/rsync/
Copy-Item into it with a protected file name or a folder as source, tar -x -C, unzip -d), curl -o / wget -O, sponge and
[IO.File]::Write*… count too, for the ledger files and tools.json alike. These file rules exist in guard.py only.

B6c: also the approval ledger (state/approved.json, approved.json.bak, state/schema.json): Bash/PowerShell commands that
remove, move, truncate, redirect, tee or copy onto them, and the Write|Edit|MultiEdit|NotebookEdit tools on them (the
same script, a second PreToolUse matcher). The review page's approve endpoint is denied only through curl / wget / http /
xh / Invoke-WebRequest / Invoke-RestMethod: python's urllib, `nc` and the like are not caught; the page's per-launch
token and the Approve dialog are its gate (review B6c-1 M7c).

NOT a security boundary: the real gate is the dialog that mcapture.accept() shows itself (mplatform.confirm). This only
stops a forged decision being *invoked* the obvious ways: `mind inbox accept|reject …`, `mind forget|decide|approve|rebaseline …` and piping a
prompt into `mind.py recall --hook`; and the commands that switch keepsake's hooks (this guard too) off: `mind uninstall`
and `mind init --adopt-plugin` (review B4 M2), and the installer steps `minstall.py unregister|register|setup`
(review B4c I1); all of them also refuse to run inside Claude Code. Mentions in text, greps, commit messages and docs are allowed. Whitespace is
collapsed before matching; odd JSON fails open. Must run on Python 3.9 (macOS system Python) and import nothing but
the standard library and mconfig.

Hook command: python3 -I <dir>/guard.py (matcher Bash|PowerShell: PowerShell's tool input is the same tool_input.command)
"""
import json, os, re, shlex, sys

DENY = re.compile(
    r"(^|[;&|(] ?)([^ ;&|]*/)?(mind|mind\.py|python3? (-[A-Za-z]+ )*[^ ;&|]*mind\.py) (inbox ['\"]?(accept|reject)|tools ['\"]?approve|['\"]?(forget|decide|approve|rebaseline))\b"
    r"|\| ?(python3? (-[A-Za-z]+ )*)?[^ ;&|]*mind(\.py)? recall --hook"
    r"|mind(\.py)? recall --hook ?<")
FALLBACK = "Memory decisions are made only by the user (they type the decision in the chat and click Save)."


def command(raw):
    """The Bash command with line breaks turned into ' ; ' and runs of spaces/tabs collapsed; '' for odd input."""
    try:
        cmd = json.loads(raw).get("tool_input", {}).get("command", "")
        return re.sub(r"[ \t]+", " ", re.sub(r"[\r\n]+", " ; ", cmd))
    except Exception:
        return ""


# --- the stricter parser (review B2 M1): shell words, command prefixes, Windows forms. Still only a tripwire: a
# command built at run time (x=decide; mind $x) or written to a script file is not seen.
SEPARATORS = {";", "&", "&&", "|", "||", "|&", "(", ")", "{", "}", "`", "$(", "\n"}
KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "builtin", "nohup", "unbuffer", "noglob",
            "chronic"}
ARG_OPTS = {  # prefix commands: options that take a value (skipped with it); options are skipped, then the command
    "env": {"-u", "--unset", "-C", "--chdir"}, "sudo": {"-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t"},
    "doas": {"-u", "-C"}, "xargs": {"-n", "-I", "-i", "-P", "-L", "-l", "-d", "-a", "-E", "-e", "-s", "-J", "-R"},
    "nice": {"-n"}, "timeout": {"-s", "-k", "--signal", "--kill-after"}, "stdbuf": {"-i", "-o", "-e"},
    "ionice": {"-c", "-n", "-p"}, "exec": {"-a"}, "command": set(), "time": {"-o", "-f"},
    "parallel": {"-j", "--jobs", "-S", "--sshlogin", "-a", "--arg-file", "--delay", "--timeout"},
    "setsid": set(), "strace": {"-o", "-e", "-p", "-s", "-u", "-E", "-a", "-P", "-I", "-b", "-X", "-S"},
    "ltrace": {"-o", "-e", "-p", "-s", "-u", "-n", "-a", "-l", "-x", "-E", "-w"},
    "caffeinate": {"-t", "-w"}, "arch": {"-arch", "-e", "-d"},  # macOS: arch -arm64 …, caffeinate -i … (minor 6)
}
UV_RUN_ARGS = {"--with", "--python", "-p", "--project", "--directory", "--package", "--extra", "--group", "--env-file",
               "--index", "--from"}
WATCH_ARGS = {"-n", "--interval", "-d", "--differences"}
POSIX_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "ash", "mksh", "busybox"}
SHELLS = POSIX_SHELLS | {"pwsh", "powershell", "cmd"}
PY = re.compile(r"(python[0-9.]*t?w?|pypy[0-9.]*|py)")  # python3.14t: free-threaded; pypy3 (re-review B4 minor 6)
DO_SHELL = re.compile(r'do shell script\s+"((?:[^"\\]|\\.)*)"', re.I)  # AppleScript's string literal
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
POSIX_C = re.compile(r"-[A-Za-z]*c[A-Za-z]*")  # -c, -lc, -ec, -xc, -ic …


def _base(word):
    b = re.split(r"[/\\]", word)[-1].lower()
    return b[:-4] if b.endswith((".exe", ".cmd", ".bat", ".ps1")) else b  # mind.cmd is the plugin's Windows shim


def _words(cmd):
    lex = shlex.shlex(cmd.replace("$(", " $( ").replace("`", " ` "), posix=True, punctuation_chars="();<>|&{}`")
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def _segments(words):
    seg, prev = [], None
    for w in words:
        if w in SEPARATORS:
            yield prev, seg
            seg, prev = [], w
        else:
            seg.append(w)
    yield prev, seg


HTTP_TOOLS = {"curl", "wget", "http", "https", "xh", "invoke-webrequest", "invoke-restmethod", "iwr", "irm"}
APPROVE_ENDPOINT = "/api/memories/approve"
TOOLS = ("mind", "minstall")  # minstall: the installer steps (review B4c I1)


def _tool(word):
    """"mind" / "minstall" when word names that script or command (any folder, .py, .exe, .cmd), else None."""
    b = _base(word)
    b = b[:-3] if b.endswith(".py") else b
    return b if b in TOOLS else None


def _mind_args(seg):
    """(tool, the arguments after it) for an invocation of mind or minstall (mind, mind.exe, …/mind.py, python …
    mind.py, py -3 mind.py, python -m mind / -mmind; the same for minstall), or None when the segment runs neither."""
    if not seg:
        return None
    t = _tool(seg[0])
    if t:
        return t, seg[1:]
    b = _base(seg[0])
    if PY.fullmatch(b):
        i = 1
        while i < len(seg) and seg[i].startswith("-"):
            o = seg[i]
            if o in ("-X", "-W"):
                i += 2; continue
            flags = re.match(r"-([A-Za-z]*?)([cm])(.*)", o)  # -c / -Ic: code; -m / -mmind / -Im mind: a module
            if flags and flags.group(2) == "c":
                return None
            if flags and flags.group(2) == "m":
                mod, rest = (flags.group(3), seg[i + 1:]) if flags.group(3) else (seg[i + 1] if i + 1 < len(seg) else "", seg[i + 2:])
                return (mod, rest) if mod in TOOLS else None
            i += 1
        if i < len(seg) and _tool(seg[i]):
            return _tool(seg[i]), seg[i + 1:]
    return None


def _adopt_flag(o):
    """--adopt-plugin or an abbreviation argparse accepts for it (--a, --ad, … : no other init option starts --a)."""
    o = o.split("=", 1)[0]
    return len(o) >= 3 and o.startswith("--a") and "--adopt-plugin".startswith(o)


MINSTALL_SETTINGS = ("unregister", "register", "setup")  # they switch the plugin, so its hooks, off or on


def _decision(args, tool="mind"):
    """"decision" (a memory decision), "settings" (switches keepsake's hooks off or on), "automemory" (B21: the
    user's choice whether keepsake follows Claude Code's auto memory off) or False."""
    words = [a for a in args if not a.startswith("-")]  # options before or after the subcommand do not hide it
    if not words:
        return False
    if tool == "minstall":  # no option before its subcommand takes a value, so the first word is the subcommand
        return "settings" if words[0] in MINSTALL_SETTINGS else False
    if words[0] in ("forget", "decide", "approve", "rebaseline") or (words[0] == "inbox" and len(words) > 1 and words[1] in ("accept", "reject")) \
            or (words[0] == "tools" and len(words) > 1 and words[1] == "approve"):  # B13: an in-house tool for every session
        return "decision"
    if words[0] in ("config", "init") and any(_auto_memory_flag(a) for a in args):  # B21: the user's own choice
        return "automemory"
    if words[0] == "uninstall" or (words[0] == "init" and any(_adopt_flag(a) for a in args)):
        return "settings"
    return False


def _auto_memory_flag(o):
    """--auto-memory-off or an abbreviation argparse accepts for it (--au, …; for `config` also --a: its only option
    starting --a; for `init` argparse refuses --a as ambiguous with --adopt-plugin, and it is denied either way)."""
    o = o.split("=", 1)[0]
    return len(o) >= 3 and o.startswith("--a") and "--auto-memory-off".startswith(o)


# --- the approval ledger (review B6c-1 I1): <state>/approved.json, its copy approved.json.bak and the baseline marker
# <state>/schema.json are written by keepsake only. A command that removes, moves, truncates or writes onto one of them
# is denied; reading them (cat, jq, cp FROM them) is not. Still a tripwire: `cd state && rm schema.json`, a script or
# `python -c` that writes them are not seen.
LEDGER_NAMES = ("approved.json", "approved.json.bak", "tools-approvals.jsonl")  # B13: the tools approval records (M4)
WRITERS_ANY = {"rm", "unlink", "truncate", "shred", "tee", "mv", "ln", "rmdir", "del", "erase", "rd", "remove-item", "ri",
               "move-item", "mi", "rename-item", "rni", "set-content", "sc", "add-content", "ac", "out-file",
               "clear-content", "clc", "new-item", "ni", "sponge"}
WRITERS_LAST = {"cp", "install", "rsync", "scp", "copy-item", "cpi", "copy", "ditto"}
INTO_DIR = WRITERS_LAST | {"mv", "move-item", "mi"}  # their target may be a folder (review B13 I1)
POSIX_RECURSIVE = {"cp", "rsync", "scp", "install", "mv"}  # -r / -R / -a (also bundled: -av, -rf)
TARGET_OPTS = {"-t", "--target-directory", "-destination"}  # cp/mv/install -t DIR; PowerShell -Destination DIR
REDIRECTS = {">", ">>", ">|", "&>", "&>>"}


_CWD = [None]  # the command's folder: the hook input's cwd, then each `cd` the command runs (review B6c-2 M3)


def _state_dir():
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import mconfig
        return os.path.realpath(str(mconfig.state_dir()))
    except Exception:
        return None


def _abs(w):
    p = os.path.expanduser(os.path.expandvars(w))  # $HOME / ${HOME} as the shell would (review B6c-3 M1)
    return p if os.path.isabs(p) else os.path.join(_CWD[0] or os.getcwd(), p)


def _in_state(p, follow=False):
    """p (absolute) is the data dir's state/approved.json, approved.json.bak or schema.json: its folder resolved (and,
    with follow, the file itself too, through a symlink). Only the real state dir: the same names elsewhere are not ours."""
    state = _state_dir()
    if not state:
        return False
    forms = [os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))]
    if follow:
        forms.append(os.path.realpath(p))
    fold = (lambda x: os.path.normcase(x).lower()) if sys.platform in ("darwin", "win32") else (lambda x: x)
    names = {fold(n) for n in LEDGER_NAMES + ("schema.json",)}  # macOS and Windows: STATE/Approved.json is the file
    return any(fold(os.path.dirname(f)) == fold(state) and fold(os.path.basename(f)) in names for f in forms)


REGISTRY = "tools.json"  # B13: <data dir>/tools.json, written by `mind tools add|update|remove` only


def _data_dir():
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import mconfig
        return os.path.realpath(str(mconfig.data_dir()))
    except Exception:
        return None


def _in_data(p, follow=False):
    """p (absolute) is the data dir's tools.json: its folder resolved (and, with follow, the file itself too)."""
    data = _data_dir()
    if not data:
        return False
    forms = [os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))]
    if follow:
        forms.append(os.path.realpath(p))
    fold = (lambda x: os.path.normcase(x).lower()) if sys.platform in ("darwin", "win32") else (lambda x: x)
    return any(fold(os.path.dirname(f)) == fold(data) and fold(os.path.basename(f)) == REGISTRY for f in forms)


def _ledger_path(w):
    """A word naming the ledger, its copy, or the baseline marker in the real state dir ("ledger"), or the tools
    registry in the data dir ("registry"); else False."""
    w = w.replace("\\", "/")
    for pre in ("of=", "--output="):
        if w.startswith(pre):
            w = w[len(pre):]
    base = os.path.basename(w.rstrip("/")).lower() if w.strip() else ""
    try:
        if base in LEDGER_NAMES + ("schema.json",):
            return "ledger" if _in_state(_abs(w)) else False
        if base == REGISTRY:
            return "registry" if _in_data(_abs(w)) else False
    except (OSError, ValueError):
        return False
    return False


def _first(words):
    return next((k for k in map(_ledger_path, words) if k), False)


def _protected_dir(w):
    """"registry" when w names the data dir itself, "ledger" for the state dir itself, else False."""
    w = w.replace("\\", "/")
    if not w.strip():
        return False
    try:
        p = os.path.realpath(_abs(w))
    except (OSError, ValueError):
        return False
    fold = (lambda x: os.path.normcase(x).lower()) if sys.platform in ("darwin", "win32") else (lambda x: x)
    for kind, d in (("ledger", _state_dir()), ("registry", _data_dir())):
        if d and fold(p) == fold(d):
            return kind
    return False


PROTECTED_NAMES = LEDGER_NAMES + ("schema.json", "tools.json")


def _into_dir(b, args):
    """cp / mv / rsync / Copy-Item … whose TARGET is the data or the state folder itself (review B13 I1): denied when a
    source is named like one of keepsake's files, or may be a folder (a recursive flag, a trailing / or /., ditto, or
    an existing folder): it could put tools.json, approved.json, approved.json.bak or schema.json there."""
    target, plain, rec = None, [], b == "ditto"
    i = 0
    while i < len(args):
        a, low = args[i], args[i].lower()
        if low in TARGET_OPTS:
            target = args[i + 1] if i + 1 < len(args) else None
            i += 2; continue
        if low.startswith(("--target-directory=", "-destination:")):
            target = a.split("=", 1)[1] if "=" in a else a.split(":", 1)[1]
        elif low in ("--recursive", "--archive") or (low.startswith("-rec") and b not in POSIX_RECURSIVE):
            rec = True  # PowerShell -Recurse (any prefix)
        elif a.startswith("-") and not a.startswith("--") and b in POSIX_RECURSIVE and re.fullmatch(r"-[A-Za-z]*[rRa][A-Za-z]*", a):
            rec = True
        elif not a.startswith("-"):
            plain.append(a)
        i += 1
    if target is None:
        if len(plain) < 2:
            return False
        target, plain = plain[-1], plain[:-1]
    kind = _protected_dir(target)
    if not kind:
        return False
    names = [os.path.basename(s.replace("\\", "/").rstrip("/")).lower() for s in plain]
    if "tools.json" in names:
        return "registry"
    if any(n in PROTECTED_NAMES for n in names):
        return "ledger"
    if rec or any(s.replace("\\", "/").endswith(("/", "/.")) for s in plain):
        return kind
    try:
        return kind if any(os.path.isdir(_abs(s)) for s in plain) else False
    except (OSError, ValueError):
        return kind


def _opt_value(args, names, short=None):
    """The values of options that name an output file: `-o F`, `--output F`, `--output=F`, `-oF`, and a short-flag
    bundle ending in the letter (`-sSo F`)."""
    out = []
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a in names:
            out.append(nxt)
        elif any(a.startswith(n + "=") for n in names if n.startswith("--")):
            out.append(a.split("=", 1)[1])
        elif short and a.startswith("-") and not a.startswith("--") and len(a) > 2:
            if re.fullmatch(r"-[A-Za-z]*" + short, a):
                out.append(nxt)
            elif a[:2] == "-" + short:
                out.append(a[2:])
    return out


def _download_or_extract(b, args):
    """curl -o, wget -O (and a plain wget/curl -O into a protected folder under the remote name), tar -C and unzip -d
    into the data or state folder (review B13 I1)."""
    if b == "curl":
        hit = _first(_opt_value(args, ("-o", "--output"), "o"))
        if hit:
            return hit
        if any(a in ("-O", "--remote-name", "--remote-name-all") or re.fullmatch(r"-[A-Za-z]*O", a) for a in args):
            return _remote_name(args)
        return False
    if b == "wget":
        outs = _opt_value(args, ("-O", "--output-document"), "O")
        if outs:
            return _first(outs)
        return _remote_name(args)
    if b in ("tar", "bsdtar", "gtar"):
        dirs = _opt_value(args, ("-C", "--directory"))
        kind = next((k for k in map(_protected_dir, dirs) if k), False)
        if not kind:
            return False
        letters = "".join(a.lstrip("-") for k, a in enumerate(args)
                          if re.fullmatch(r"-?[A-Za-z]+", a) and (a.startswith("-") or k == 0) and a != "-C")
        create = ("c" in letters or "t" in letters or "--create" in args or "--list" in args) and "x" not in letters \
            and "--extract" not in args and "--get" not in args
        return False if create else kind
    if b == "unzip":
        dirs = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "-d"] + [a[2:] for a in args if a.startswith("-d") and len(a) > 2]
        return next((k for k in map(_protected_dir, dirs) if k), False)
    return False


def _remote_name(args):
    """A download saved under the URL's own file name in the current folder."""
    for a in args:
        if "://" in a:
            name = a.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
            if name.lower() in PROTECTED_NAMES:
                return _ledger_path(name)
    return False


DOTNET = re.compile(r"\[(?:System\.)?IO\.File\]::(\w+)\s*\(([^)]*)\)", re.I)
QUOTED = re.compile(r"""(['"])(.*?)\1""")
DOTNET_WRITES = ("write", "append", "create", "delete", "move", "replace", "copy", "openwrite", "encrypt", "decrypt",
                 "setattributes")


def _dotnet_hit(cmd):
    """PowerShell's [IO.File]::WriteAllText('…tools.json', …) and the like (review B13 I1): the quoted paths of a
    writing method (Copy: only its destination). A path in a variable is not seen."""
    for m in DOTNET.finditer(cmd):
        meth = m.group(1).lower()
        if not meth.startswith(DOTNET_WRITES):
            continue
        paths = [q[1] for q in QUOTED.findall(m.group(2))]
        if meth.startswith("copy"):
            paths = paths[1:2]
        hit = _first(paths)
        if hit:
            return hit
    return False


def _ledger_hit(seg):
    """"ledger" / "registry" when the command writes one of keepsake's own files, else False."""
    for k, w in enumerate(seg[:-1]):
        if w in REDIRECTS and _ledger_path(seg[k + 1]):
            return _ledger_path(seg[k + 1])
    if not seg:
        return False
    b, args = _base(seg[0]), seg[1:]
    if b in INTO_DIR:
        hit = _into_dir(b, args)
        if hit:
            return hit
    hit = _download_or_extract(b, args)
    if hit:
        return hit
    if b in WRITERS_ANY:
        return _first(a for a in args if not a.startswith("-"))
    if b in WRITERS_LAST:
        plain = [a for a in args if not a.startswith("-")]
        return bool(plain) and _ledger_path(plain[-1])
    if b == "sed" and any(a == "--in-place" or a.startswith(("-i", "--in-place=")) for a in args):
        return _first(args)
    if b == "dd":
        return _first(a for a in args if a.startswith("of="))
    return False


def ledger_file(path, cwd=None):
    """The Write/Edit/MultiEdit/NotebookEdit check: True when `path` (relative to cwd, symlinks followed) is the data
    dir's state/approved.json, approved.json.bak or schema.json (the real state dir only; review B6c-2 M3)."""
    if not isinstance(path, str) or not path.strip():
        return False
    p = os.path.expanduser(os.path.expandvars(path))
    if not os.path.isabs(p):
        p = os.path.join(cwd if isinstance(cwd, str) and cwd else os.getcwd(), p)
    return _in_state(p, follow=True)


def registry_file(path, cwd=None):
    """The Write/Edit check for B13: True when `path` (relative to cwd, symlinks followed) is the data dir's tools.json."""
    if not isinstance(path, str) or not path.strip():
        return False
    p = os.path.expanduser(os.path.expandvars(path))
    if not os.path.isabs(p):
        p = os.path.join(cwd if isinstance(cwd, str) and cwd else os.getcwd(), p)
    return _in_data(p, follow=True)


def _seg_denied(seg, prev, last, depth):
    """One simple command: strip what only wraps a command, follow the ones that carry a command (env -S, bash -c,
    eval, find -exec, watch, script -c, `… | sh`), then look for a mind decision."""
    if depth > 4:
        return False
    hit = _ledger_hit(seg)
    if hit:
        return hit
    i = 0
    while i < len(seg):
        w, b = seg[i], _base(seg[i])
        if ASSIGN.match(w) or w in KEYWORDS:
            i += 1
        elif b == "env":
            i += 1
            while i < len(seg) and (seg[i].startswith("-") or ASSIGN.match(seg[i])):
                o = seg[i]
                if o in ("-S", "--split-string"):
                    return _check(" ".join(seg[i + 1:]), depth + 1)
                if o.startswith("--split-string=") or (o.startswith("-S") and len(o) > 2):
                    return _check(o.split("=", 1)[1] if o.startswith("--") else o[2:] + " " + " ".join(seg[i + 1:]), depth + 1)
                i += 2 if o in ARG_OPTS["env"] else 1
        elif b == "uv" and i + 1 < len(seg) and seg[i + 1] == "run":
            i += 2
            while i < len(seg) and seg[i].startswith("-"):
                i += 2 if seg[i] in UV_RUN_ARGS else 1
        elif b == "find":
            for k in range(i + 1, len(seg)):
                if seg[k] in ("-exec", "-execdir", "-ok", "-okdir"):
                    end = next((m for m in range(k + 1, len(seg)) if seg[m] in (";", "+", "\\;")), len(seg))
                    hit = _seg_denied(seg[k + 1:end], None, None, depth + 1)
                    if hit:
                        return hit
            return False
        elif b == "watch":
            i += 1
            while i < len(seg) and seg[i].startswith("-"):
                i += 2 if seg[i] in WATCH_ARGS else 1
            return _check(" ".join(seg[i:]), depth + 1)
        elif b == "script":
            i += 1
            while i < len(seg) and seg[i].startswith("-"):
                o = seg[i]
                if o == "--command" or (not o.startswith("--") and o.endswith("c")):
                    return _check(seg[i + 1] if i + 1 < len(seg) else "", depth + 1)
                if o.startswith("--command="):
                    return _check(o.split("=", 1)[1], depth + 1)
                i += 1
            i += 1  # BSD script: the log file comes before the command
        elif b in ARG_OPTS:
            i += 1
            while i < len(seg) and (seg[i].startswith("-") or (b == "sudo" and ASSIGN.match(seg[i]))):
                i += 2 if seg[i] in ARG_OPTS[b] else 1
            if b == "timeout" and i < len(seg):
                i += 1  # the duration
        else:
            break
    seg = seg[i:]
    if not seg:
        return False
    hit = _ledger_hit(seg)
    if hit:  # behind a prefix (sudo, env, nohup …)
        return hit
    b = _base(seg[0])
    if b == "osascript":  # osascript -e 'do shell script "…"' runs the string in sh
        for w in seg[1:]:
            for m in DO_SHELL.finditer(w):
                hit = _check(re.sub(r"\\(.)", r"\1", m.group(1)), depth + 1)
                if hit:
                    return hit
        return False
    if b in ("eval", "iex", "invoke-expression"):  # PowerShell's eval: iex / Invoke-Expression [-Command] '…'
        rest = seg[2:] if b != "eval" and len(seg) > 1 and seg[1].lower() == "-command" else seg[1:]
        return _check(" ".join(rest), depth + 1)
    if b in SHELLS:
        for k, w in enumerate(seg[1:], 1):
            lw = w.lower()
            if (b in POSIX_SHELLS and POSIX_C.fullmatch(w)) or (b in ("pwsh", "powershell") and lw in ("-c", "-command",
                                                                                                    "-commandwithargs")):
                return _check(seg[k + 1] if k + 1 < len(seg) else "", depth + 1)
            if b == "cmd" and lw in ("/c", "/k"):
                return _check(" ".join(seg[k + 1:]), depth + 1)
        if "<<<" in seg[1:] and seg.index("<<<") + 1 < len(seg):  # `bash <<< '…'` runs the here-string
            return _check(seg[seg.index("<<<") + 1], depth + 1)
        if prev in ("|", "|&") and last and _base(last[0]) in ("echo", "printf"):
            return _check(" ".join(last[1:]), depth + 1)  # `echo '…' | sh` runs the echoed text
        return False
    if b in HTTP_TOOLS and any(APPROVE_ENDPOINT in w for w in seg[1:]):
        return "decision"  # the review page's Approve endpoint called from a tool (B6c)
    found = _mind_args(seg)
    if found is None:
        return False
    tool, args = found
    kind = _decision(args, tool)
    if kind or tool != "mind":
        return kind
    words = [a for a in args if not a.startswith("-")]
    return bool(words) and words[0] == "recall" and "--hook" in args and (prev in ("|", "|&") or "<" in args)


def _check(cmd, depth=0):
    try:
        words = _words(cmd)
    except ValueError:
        return False  # unbalanced quotes: the old pattern still applies
    last = None
    for prev, seg in _segments(words):
        if seg and _base(seg[0]) in ("cd", "pushd", "set-location", "sl") and len(seg) > 1:
            try:
                _CWD[0] = os.path.normpath(_abs(seg[-1].replace("\\", "/")))  # later relative paths are from there
            except (OSError, ValueError):
                pass
        hit = _seg_denied(seg, prev, last, depth)
        if hit:
            return hit
        last = seg
    return False


def _parsed_denied(cmd):
    return _check(cmd)


def denied(cmd, cwd=None):
    """The old guard.sh pattern (so guard.py never allows what guard.sh denies) or the stricter parser, on the
    command as written, with Windows backslash paths read as paths, and with PowerShell's backtick escapes removed
    (`de`cide` is `decide` there). `cwd` (the hook input's) resolves relative paths for the ledger check."""
    if DENY.search(cmd):
        return True
    forms = [cmd] + ([cmd.replace("\\", "/")] if "\\" in cmd else [])
    forms += [f.replace("`", "") for f in forms if "`" in f]
    for f in forms:
        _CWD[0] = cwd if isinstance(cwd, str) and cwd else None
        hit = _dotnet_hit(f)
        if hit:
            return hit
        _CWD[0] = cwd if isinstance(cwd, str) and cwd else None
        hit = _parsed_denied(f)
        if hit:
            return hit  # "decision", "settings" or True: always truthy when denied
    return False


SETTINGS_REASON = ("`mind uninstall`, `mind init --adopt-plugin` and the installer steps `minstall.py "
                   "register|setup|unregister` switch keepsake's hooks off or on, so only the user runs them, in their "
                   "own terminal (not from Claude Code).")


REGISTRY_REASON = ("keepsake's tools registry (tools.json in the data dir) is written by `mind tools add|update|remove` "
                   "only; an entry reaches sessions after the user approves it with `mind tools approve NAME` in their "
                   "own terminal.")


LEDGER_REASON = ("keepsake's approval ledger (state/approved.json, its copy approved.json.bak, the baseline marker "
                 "state/schema.json and the tools approval records state/tools-approvals.jsonl) is written by keepsake "
                 "only. Notes written outside keepsake are approved by the user on the review page (`mind serve`) or by "
                 "typing `memory approve N`; tools by `mind tools approve NAME` in their own terminal.")


AUTO_MEMORY_FALLBACK = "`--auto-memory-off` is the user's own choice: they run it in their own terminal."


def auto_memory_reason():
    """B21: the reason for a denied `mind config|init --auto-memory-off`, naming the configured user."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import mconfig
        name, he, his, _types, _clicks, _ex = mconfig.words()
        runs = "run" if he == "they" else "runs"
        return f"`--auto-memory-off` is {mconfig.possessive(name)} own choice: {he} {runs} it in {his} own terminal."
    except Exception:
        return AUTO_MEMORY_FALLBACK


def reason():
    try:  # the reason names the configured user (mconfig refuses quotes, backslashes and control characters)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import mconfig
        return mconfig.guard_reason() or FALLBACK
    except Exception:
        return FALLBACK


def _read_stdin():
    """stdin as UTF-8 whatever the code page (Windows pipes use the ANSI one below Python 3.15; -I ignores
    PYTHONUTF8): a command with Arabic in it must still be checked, not fail open on a decode error."""
    b = getattr(sys.stdin, "buffer", None)
    return b.read().decode("utf-8", "replace") if b is not None else sys.stdin.read()


def _write_stdout(text):
    """UTF-8 bytes to stdout (the deny reason may name the user in any script)."""
    b = getattr(sys.stdout, "buffer", None)
    if b is None:
        sys.stdout.write(text); sys.stdout.flush(); return
    sys.stdout.flush()
    b.write(text.encode("utf-8")); b.flush()


FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")


def _payload_cwd(raw):
    try:
        cwd = json.loads(raw).get("cwd")
        return cwd if isinstance(cwd, str) else None
    except Exception:
        return None


def _file_tool(raw):
    """None for anything but a file tool; else "ledger" or False (the Write|Edit|MultiEdit|NotebookEdit matcher)."""
    try:
        data = json.loads(raw)
        ti = data.get("tool_input") or {}
        if data.get("tool_name") not in FILE_TOOLS and ("command" in ti or not ("file_path" in ti or "notebook_path" in ti)):
            return None
        p, cwd = ti.get("file_path") or ti.get("notebook_path") or "", data.get("cwd")
        return "ledger" if ledger_file(p, cwd) else "registry" if registry_file(p, cwd) else False
    except Exception:
        return None


def main():
    """Exit code is always 0 (a PreToolUse hook's exit code 2 would block every command); the only output is the
    deny JSON. Errors fail open, silently (the hook command has no redirection: it must run in PowerShell too)."""
    try:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", newline="")
    except Exception:
        pass
    try:
        raw = _read_stdin()
        kind = _file_tool(raw)
        if kind is None:  # a Bash/PowerShell call
            kind = denied(command(raw), _payload_cwd(raw))
        if kind:
            why = {"settings": SETTINGS_REASON, "ledger": LEDGER_REASON, "registry": REGISTRY_REASON}.get(kind) or (
                auto_memory_reason() if kind == "automemory" else reason())
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": why}}
            _write_stdout(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n")
    except BaseException:
        pass
    return 0


if __name__ == "__main__":
    main()
    os._exit(0)  # nothing left to flush; never a non-zero code from interpreter shutdown
