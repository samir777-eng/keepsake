"""mcapture: the write side of Claude's memory. Proposes, never decides.

After a session (SessionEnd) or before compaction (PreCompact), a detached job reads only the user's
messages and the assistant's text replies (never tool output), asks a separate headless Claude call
for durable facts, keeps only candidates whose evidence is a verbatim quote of the user's own words,
checks them against existing notes (dedupe/contradiction via the retrieval index), and queues them
in an inbox. Nothing reaches memory until it is accepted; accepted changes append `## History`
instead of overwriting. Design and evidence: PLAN.md "Round 5".
"""
import difflib, hashlib, hmac, json, os, re, subprocess, sys, tempfile, threading, time
from contextlib import contextmanager
from pathlib import Path

import mconfig, mind, mversion

OPS = {"ADD", "UPDATE", "SUPERSEDE", "NOOP"}
TYPES = {"user", "feedback", "project", "reference"}
MAX_CANDIDATES = 5
MIN_USER_TURNS = 2
MAX_CLAIM = 300
QUOTE_MAX = 200  # the evidence quote is saved with the note and shown in every dialog, so it stays short
MSG_MAX = 20000  # the user's message is stored with the candidate so the paragraph can be re-derived at decision time
PARA_MAX = 600  # the user's paragraph around the quote is the evidence shown and stored; a longer one is refused, never cut
MAX_FAILS = 2
MAX_PENDING = 10  # approval prompts get ignored when there are too many: older candidates expire
PENDING_DAYS = 14
SKIP_FLAGS = ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly", "isSidechain")
HARNESS_SPANS = re.compile(r"<(system-reminder|pasted_content|command-name|command-message|command-args|local-command-stdout|"
                           r"local-command-stderr|task-notification|user-prompt-submit-hook)\b[^>]*>.*?</\1(?:\s[^>]*)?>", re.S)
UNCLOSED_SPAN = re.compile(r"<(?:pasted_content|system-reminder|task-notification)\b.*\Z", re.S)  # paste with no closing tag
HARNESS_PREFIXES = ("<", "[Request interrupted", "Caveat:", "Base directory for this skill",
                    "This session is being continued from a previous conversation", "Your response above was stopped by")


@contextmanager
def _locked(path, blocking=True, timeout=None):
    """Lock a sidecar file (mplatform.lock: flock on POSIX, msvcrt on Windows); yields False when non-blocking (or still held after `timeout` seconds)."""
    import mplatform
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with mplatform.lock(path, blocking, timeout) as held:
        yield held


class Busy(RuntimeError):
    """The review page holds the decision lock (its Mac dialog is open)."""


HOOK_LOCK_WAIT = 5  # seconds a typed decision waits for the review page: 5 + the 45 s dialog stays inside the 60 s hook


@contextmanager
def _decision_lock(inbox, timeout=None):
    with _locked(inbox.path.with_name(inbox.path.name + ".accept.lock"), timeout=timeout) as got:
        if not got:
            raise Busy("the review page is busy with a dialog")
        inbox.check_writable()  # a newer inbox: refuse before any dialog or note write
        yield


def _atomic_json(path, data):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)  # a failed write never leaves its hidden temp file behind
        raise


def user_text(rec):
    """Text the user actually typed in this transcript record, or "" — never harness/meta/summary/subagent/script text."""
    if rec.get("type") != "user" or any(rec.get(f) for f in SKIP_FLAGS):
        return ""
    if rec.get("entrypoint") not in (None, "cli"):
        return ""
    c = (rec.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return ""
        blocks = [x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"]
    elif isinstance(c, str):
        blocks = [c]
    else:
        return ""
    kept = []
    for b in blocks:
        b = UNCLOSED_SPAN.sub(" ", HARNESS_SPANS.sub(" ", b)).strip()
        if b and not b.startswith(HARNESS_PREFIXES):
            kept.append(b)
    return re.sub(r"[ \t]+", " ", "\n".join(kept)).strip()


def in_capture_child():
    return os.environ.get("MIND_CAPTURE") == "1"


# ------------------------------------------------------------------ reading the session

def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
    return ""


def dialogue(transcript, after_line=0):
    """[(line_no, 'user'|'assistant', text)] — the user's typed messages and the assistant's prose only."""
    out = []
    with open(transcript, errors="replace", encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if n <= after_line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("type") == "user":
                t = user_text(rec)
                if t:
                    out.append((n, "user", t))
            elif rec.get("type") == "assistant" and not any(rec.get(f) for f in SKIP_FLAGS):
                t = _text((rec.get("message") or {}).get("content")).strip()
                if t:
                    out.append((n, "assistant", t))
    return out


def _norm_ws(s):
    return re.sub(r"\s+", " ", s).strip().lower()


_AR = re.compile("[\u0600-\u06FF]")
_WORD = re.compile(r"\w+")
_STOP = set("the a an and or of to in on for with is are be this that it as at by from not no you your i we he she they".split())


def _content(text):
    """Content words cut to 4-letter prefixes, so typos and inflections still match (custmer/customer, nudges/nudge)."""
    return {w[:4] for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


# Best-effort filter only: the Save dialog shows the user's whole sentence (expand_quote), which is the real check.
_NEG = re.compile(
    r"\b(?:never|not|cannot|nothing|nobody|none|nor|neither|without|stop|avoid|no(?!\s+longer)(?=\s+\w)|\w+n't"
    r"|(?:do|does|did|is|was|were|are|ca|could|would|should|must|have|has|had|need|wo|ai)nt)\b"
    # Egyptian Arabic, with an attached و/ف: لا/ولا، مش، بلاش، ممنوع، بدون، من غير، إياك، عمري ما، مافيش،
    # spaced "ما X…ش", and the attached م…ش verb form on a stem of 3+ letters (so معاش/معلش are not negations)
    r"|(?<!\w)[وف]?(?:لا|مش|بلاش|ممنوع|بدون|من\s+غير|[إا]ياك|عمري\s+ما|م[ا]?فيش|ما\s+\S+ش|م[اتي]?\S{3,}ش)(?!\w)", re.I)
_CHANGE = re.compile(r"\bno\s+longer\b|\bany\s*more\b(?=\s*(?:[.!?؟،;,]|$))", re.I)  # a reversal: must match too
_APOS = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})


def _supports(claim, quote, embedder=None, context=None):
    """Do the user's QUOTED words say what the claim says? (Not the rest of their message: the quote is what is saved as
    evidence.) The claim's content must come from the quote (4-letter prefixes absorb typos) and negation must
    match it (in every language: Arabic quotes too); Arabic is then also checked by meaning, or rejected."""
    claim, quote = str(claim).translate(_APOS), str(quote).translate(_APOS)
    ctx = str(context or quote).translate(_APOS)  # negation is judged on his whole sentence (see expand_quote)
    arabic = len(_AR.findall(quote)) > len(quote) * 0.3
    if bool(_NEG.search(ctx)) != bool(_NEG.search(claim)):
        return False  # negation must survive (he said "never/not/مش X") and must not be invented
    if bool(_CHANGE.search(ctx)) != bool(_CHANGE.search(claim)):
        return False
    if arabic:
        if embedder is None:
            return False
        try:
            a, b = embedder.embed([claim, quote], "doc")
            na = sum(x * x for x in a) ** 0.5 or 1; nb = sum(x * x for x in b) ** 0.5 or 1
            return sum(x * y for x, y in zip(a, b)) / (na * nb) >= 0.45
        except Exception:
            return False
    c, m = _content(claim), _content(quote)
    return bool(c) and len(c & m) / len(c) >= 0.5


def format_controls(text):
    """Bidi and other invisible format characters (Unicode Cf) in text, except ZWNJ/ZWJ, which Arabic and Persian
    spelling uses, and control characters (Cc) other than newline and tab (escape sequences, CR, backspace…).
    They can make a dialog or a terminal show something other than what is stored."""
    import unicodedata, mplatform
    return sorted({c for c in str(text) if unicodedata.category(c) == "Cf" and c not in "\u200c\u200d"}
                  | set(mplatform.control_chars(text)))


def _from_extractor(c):
    """Only the fields the extractor may set (type, scope, claim, evidence line + quote, source for the external
    check); op and target are decided by capture itself, everything else the model returns is dropped."""
    ev = c.get("evidence")
    return {"op": "ADD", "type": c.get("type"), "scope": c.get("scope"), "claim": c.get("claim"),
            "source": c.get("source", "user"),
            "evidence": {"line": ev.get("line"), "quote": ev.get("quote")} if isinstance(ev, dict) else ev}


_PROSE_END = set(".!?؟,،;'\")»")


def _prose_line(line):
    """A line of plain prose (allow-list, so unknown structure is never mistaken for prose): it starts with a letter
    (no indentation, no digit, bullet, emoji or symbol), its first word is not 1-3 letters glued to punctuation
    (a) b. ii-), and it ends (trailing spaces and combining marks ignored) with a letter, a digit or . ! ? ؟ , ، ; ' " ) »."""
    import unicodedata
    if not line or not unicodedata.category(line[0]).startswith("L"):
        return False
    if re.match(r"[^\W\d_]{1,3}[^\w\s'’]", line.split()[0]):
        return False
    end = line.rstrip(" ")
    while end and unicodedata.category(end[-1]).startswith("M"):
        end = end[:-1]
    return bool(end) and (unicodedata.category(end[-1])[0] in "LN" or end[-1] in _PROSE_END)


_CLOSERS = set("'\")»’”")


_SENT_MARKS = set(".!?؟")
_TRAIL_OFF = set("…‥․")  # ellipsis and dot leaders: trailing off, never a sentence end
_NOT_BEFORE_END = set(":：﹕ː;；﹔؛,，﹐،、−")  # plus every dash (category Pd)  # 'Never do these:.' is a header, not a sentence


def _ends_sentence(block):
    """True when a paragraph ends a sentence. The trailing run of marks (and spaces) must hold one of . ! ? ؟, no
    ellipsis or dot leader and at most one '.'; closing quotes/brackets count only after that run; the visible
    character before the run (combining marks, format characters and closers skipped) must not be a colon,
    semicolon, comma or dash in any script. A header without a colon ('Things I never want in this codebase',
    'Never do these (the bad list)', 'Avoid these….') fails this, so it cannot be cut off from its items."""
    import unicodedata
    def skip(t):  # drop trailing spaces, combining marks and format characters
        while t and (t[-1].isspace() or unicodedata.category(t[-1])[0] == "M" or unicodedata.category(t[-1]) == "Cf"):
            t = t[:-1]
        return t
    t = skip(block)
    k = len(t)
    while k > 0 and t[k - 1] in _CLOSERS:
        k -= 1
    closed = k < len(t)
    t = skip(t[:k])
    j = len(t)
    while j > 0 and (t[j - 1] in _SENT_MARKS or t[j - 1] in _TRAIL_OFF or t[j - 1].isspace()):
        j -= 1
    run = t[j:]
    if not any(c in _SENT_MARKS for c in run) or any(c in _TRAIL_OFF for c in run) or run.count(".") > 1:
        return False  # no sentence end, or '...', '. . .', '….', '‥.'
    if closed and not run:
        return False  # closing marks not preceded by a sentence end: '(the bad list)', 'these: "'
    before = skip(t[:j])
    while before and before[-1] in _CLOSERS:
        before = skip(before[:-1])
    if not before:
        return False
    c = before[-1]
    return c not in _NOT_BEFORE_END and unicodedata.category(c) != "Pd"


def _epoch(r):
    """A decision record's time, or None when it is missing, not a number, not finite, or > 1 day in the future."""
    import math
    try:
        ts = float(r.get("ts_epoch") or 0)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return None
    return ts if math.isfinite(ts) and ts <= time.time() + 86400 else None


def _msg_lines(msg):
    """The user's message as lines, every line-break form normalised (CRLF, CR, U+2028/2029, NEL, VT, FF) and lines
    holding only whitespace (NBSP included) made empty."""
    msg = str(msg).replace("\r\n", "\n").replace("\r", "\n").replace("\u2029", "\n\n")
    msg = re.sub("[\u2028\x85\x0b\x0c]", "\n", msg)
    import unicodedata
    msg = "".join("" if unicodedata.category(c) == "Cf" else " " if unicodedata.category(c) == "Zs" or c == "\t" else c
                  for c in msg)  # format characters (RLM, ZWJ…) dropped, NBSP and other spaces made plain
    return [l if l.strip() else "" for l in msg.split("\n")]


def evidence_paragraph(message, quote):
    """The evidence for a quote, shown whole in the Save dialog and stored with the note. The user's whole message when
    it is at most PARA_MAX characters. A longer message is split into blank-line paragraphs ONLY when every line is
    plain prose (_prose_line, an allow-list) and every paragraph ends a sentence (_ends_sentence); anything else (headers, lists, indentation, code, emoji bullets, lines
    starting with a digit) means a paragraph could lose the line that governs it, so the candidate is refused. Whitespace is
    collapsed; nothing is ever cut. None (fail closed) when the quote is not there, spans paragraphs, occurs in more
    than one, or its paragraph is longer than PARA_MAX."""
    words = str(quote).split()
    if not words:
        return None
    pat = re.compile(r"\s+".join(re.escape(w) for w in words), re.I)
    msg = str(message)
    if len(msg.strip()) <= PARA_MAX:
        return " ".join(msg.split()) if pat.search(msg) else None
    lines = _msg_lines(msg)
    if not all(_prose_line(l) for l in lines if l):
        return None  # not plain prose: a paragraph could lose the line that governs it, so it is never split
    blocks = [b for b in "\n".join(lines).split("\n\n") if b.strip()]
    if not all(_ends_sentence(b) for b in blocks):
        return None  # a paragraph that does not end a sentence may be a header the quote's paragraph depends on
    hits = [b for b in blocks if pat.search(b)]
    if len(hits) != 1:
        return None
    out = " ".join(hits[0].split())
    return out if len(out) <= PARA_MAX else None


def _paragraph_problem(claim, para):
    """Why a claim cannot be saved with this paragraph as its evidence, or "". Negation and reversal words anywhere
    in the paragraph must also be in the claim (false rejects are accepted: the dialog stays the real check)."""
    if format_controls(para):
        return "contains invisible bidi/format or control characters"
    if mind.secret_kind(para):
        return "contains a secret-looking value"
    if mind.INJECTION.search(para):
        return "contains an injected-instruction phrase"
    c, ctx = str(claim).translate(_APOS), str(para).translate(_APOS)
    if bool(_NEG.search(ctx)) != bool(_NEG.search(c)) or bool(_CHANGE.search(ctx)) != bool(_CHANGE.search(c)):
        return f"{_whos(True)} paragraph has a negation or reversal the claim does not keep (or the reverse)"
    return ""


def validate(c, dlg, embedder=None):
    """(ok, reason). Hard gates on the write path; the LLM's word is never enough."""
    if not isinstance(c, dict) or not isinstance(c.get("claim"), str) or not isinstance(c.get("type"), str):
        return False, "malformed candidate"
    if not isinstance(c.get("evidence"), dict) or not isinstance(c["evidence"].get("line"), int) \
            or not isinstance(c["evidence"].get("quote"), str):
        return False, "malformed evidence"
    claim = c["claim"]
    if c.get("op", "ADD") not in OPS:
        return False, "bad op"
    if c.get("type") not in TYPES:
        return False, "bad type"
    if c.get("source", "user") == "external":
        return False, "external content is never promoted"
    if not claim.strip() or "\n" in claim or "\r" in claim or len(claim) > MAX_CLAIM:
        return False, "claim must be one line of at most 300 characters"
    ev = c.get("evidence") or {}
    raw_quote = str(ev.get("quote", ""))
    quote = _norm_ws(raw_quote)
    line = ev.get("line")
    user_lines = {n: t for n, r, t in dlg if r == "user"}
    if len(quote) < 25 or len(quote.split()) < 5:
        return False, "evidence quote must be at least 5 words"
    if len(quote) > QUOTE_MAX:
        return False, f"evidence quote must be at most {QUOTE_MAX} characters"
    if line not in user_lines or quote not in _norm_ws(user_lines[line]):
        return False, "evidence is not a verbatim quote of a user message"
    if any(mind.secret_kind(l) for l in user_lines[line].splitlines()):
        return False, f"{_whos(True)} message contains a secret-looking value; it is not stored"
    para = evidence_paragraph(user_lines[line], raw_quote)
    if not para:
        return False, f"{_whos(True)} paragraph around the quote is ambiguous or longer than {PARA_MAX} characters"
    for text in (claim, raw_quote):
        if format_controls(text):
            return False, "contains invisible bidi/format or control characters"
        if mind.secret_kind(text):
            return False, "contains a secret-looking value"
        if mind.INJECTION.search(text):
            return False, "contains an injected-instruction phrase"
    why = _paragraph_problem(claim, para)
    if why:
        return False, why
    if not _supports(claim, raw_quote, embedder, context=para):
        return False, "the quoted words do not say what the claim says"
    return True, ""


# ------------------------------------------------------------------ the extractor (headless Claude)

EXTRACT_PROMPT = """You maintain the long-term memory of a coding assistant that works for {name}.
Below is one session: {names} messages and the assistant's replies, each tagged [L<line> <role>].
Propose at most {k} DURABLE memories worth keeping for future sessions. Good memories are:
- feedback: a preference, rule or correction {name} stated about how the assistant should work;
- user: a stable fact about {name};
- project: a decision, constraint or non-obvious fact about a project that cannot be read from its code or git history;
- reference: where something external lives (a URL, a dashboard, a tool location).
Do NOT propose: task status or progress, things true only today, code facts readable from the repo, anything the
assistant said that {name} did not confirm, anything from documents/web pages, secrets of any kind.
Every memory MUST cite evidence: the line number of a {label} message and an exact, verbatim quote from it
(copy the words exactly, 5 words to 200 characters). The quote itself must state the fact: the claim must restate
only what {name} said in the QUOTED words, in {his} terms
(you may name the project); do not add facts from elsewhere in the session. Keep {his} negations as negations
("never", "not", "don't") rather than rephrasing them as "instead of" or "only". If {name} did not say it, do not propose it. Prefer zero proposals over weak ones.
scope = "global" for {name}-wide rules, else the project folder name (e.g. "{example}").
Answer with JSON only: {{"candidates": [{{"type": "...", "scope": "...", "claim": "one self-contained sentence",
"evidence": {{"line": <int>, "quote": "<verbatim>"}}}}]}}

SESSION:
{dialogue}"""

DECIDE_PROMPT = """You maintain the long-term memory of a coding assistant. For each proposed memory, compare it with
the existing notes listed under it and choose ONE op:
- ADD: new information not covered by any listed note;
- NOOP: an existing note already says this (give its path as target);
- UPDATE: adds a detail to an existing note without contradicting it (target = that note);
- SUPERSEDE: contradicts or replaces what an existing note says (target = that note).
Only use a target from the listed paths. Answer with JSON only: {{"decisions": [{{"i": <index>, "op": "...", "target": "<path or null>"}}]}}

{items}"""


def claude_llm(prompt, schema_name, timeout=240):
    """One headless Claude call, no tools, no session saved. MIND_CAPTURE=1 stops our hooks from re-triggering."""
    env = {**os.environ, "MIND_CAPTURE": "1"}
    import mplatform  # absolute PATH entries only, never the current folder, never the bare name
    exe = mplatform.path_tool("claude")
    if not exe:
        raise RuntimeError("the claude CLI was not found on PATH (absolute folders only), so capture is skipped")
    r = subprocess.run([exe, "-p", "--safe-mode", "--tools", "", "--no-session-persistence", "--model", "opus",
                        "--max-budget-usd", "1", "--output-format", "json"],
                       input=prompt, capture_output=True, text=True, timeout=timeout,
                       env=env, cwd=str(_llm_cwd()), encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(f"claude -p failed: {r.stderr.strip()[:200]}")
    text = json.loads(r.stdout).get("result", "")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError(f"no JSON in {schema_name} reply")
    return json.loads(m.group(0))


def _who():
    return mconfig.user_name()


def _whos(start=False):
    return mconfig.possessive(_who(), start)


def extract_prompt(dlg, k=MAX_CANDIDATES):
    """The extractor prompt for one session, with the configured user name."""
    name, _he, his, _t, _c, example = mconfig.words()
    label = "USER" if name.lower() == "the user" else f"{name.upper()} (user)"
    return EXTRACT_PROMPT.format(k=k, dialogue=_format_dialogue(dlg), name=name, names=_whos(), label=label,
                                 his=his, example=example)


def _llm_cwd():
    d = mconfig.data_dir()
    return d if d.is_dir() else Path.home()


def _format_dialogue(dlg, limit=60000):
    rows = []
    for n, role, t in dlg:
        t = t if role == "user" else (t[:500] + ("…" if len(t) > 500 else ""))
        rows.append(f"[L{n} {_who().lower() if role == 'user' else 'assistant'}] {t[:2000]}")
    text = "\n".join(rows)
    return text[-limit:]  # newest part if the session is huge


def _neighbours(cfg, claim):
    try:
        import mindex
        emb = mindex.embedder_from_config()
        hits = mindex.recall(cfg, claim, k=3, embedder=emb)
    except Exception:
        return []
    out = []
    for h in hits:
        if h.get("cos") is not None and h.get("gate") is not None and h["cos"] < h["gate"] * 0.9:
            continue  # clearly a different topic
        out.append({"path": h["path"], "name": h["name"], "description": h["description"]})
    return out


# ------------------------------------------------------------------ inbox

def _drop_message(item):
    """The user's stored message is kept only while a candidate is pending (it is needed to show their paragraph)."""
    item.pop("message", None); item.pop("message_full", None)


def _queue_place(i):
    """Newest first for the pending cap: when it was queued, or put back by undo (`order`), then its id."""
    try:
        return (float(i.get("order") or 0), int(i["id"]))
    except (TypeError, ValueError):
        return (0.0, 0)


class Inbox:
    def __init__(self, path=None):
        self.path = Path(path or mconfig.data_dir() / "inbox.json")
        self.lock = self.path.with_name(self.path.name + ".lock")

    def _raw(self):
        try:
            import mstate
            return json.loads(mstate.read_text(self.path, encoding="utf-8"))  # B19: never waits on a FIFO
        except (OSError, ValueError, RecursionError):
            return None

    def all(self):
        """Items of a v1 inbox ({"schema_version", "items"}), a v0 one (a bare list) or a newer one (read only)."""
        data = self._raw()
        if isinstance(data, dict):
            data = data.get("items")
        return data if isinstance(data, list) else []

    def check_writable(self):
        """The on-disk version (None = missing or not JSON); mversion.Refused when this code must not write it."""
        return mversion.inbox_writable_version(self.path, self._raw())

    def _save(self, items):
        """Write the inbox (callers hold self.lock) in the current format; a v0 or non-JSON file is backed up first."""
        data = self._raw()
        v = mversion.inbox_writable_version(self.path, data)
        if v == 0:
            mversion.backup_file("inbox", self.path, 0)
        elif data is None and self.path.exists():  # not JSON (doctor calls it unreadable): keep a copy before overwriting
            mversion.backup_file("inbox", self.path, "x")
        _atomic_json(self.path, {"schema_version": mversion.CURRENT["inbox"], "items": items})

    def add(self, item):
        with _locked(self.lock):
            items = self.all()
            cid = str(max([int(i["id"]) for i in items] + [0]) + 1)
            items.append({**item, "id": cid, "status": "pending", "created": time.strftime("%Y-%m-%d %H:%M"),
                          "order": time.time()})
            self._expire(items)
            self._save(items)
        return cid

    @staticmethod
    def _expire(items, now=None):
        """Pending items older than PENDING_DAYS, and all but the MAX_PENDING newest, become 'expired' (kept, not deleted)."""
        cutoff = time.strftime("%Y-%m-%d %H:%M", time.localtime((now or time.time()) - PENDING_DAYS * 86400))
        n = 0
        pend = sorted((i for i in items if i.get("status") == "pending"), key=_queue_place, reverse=True)
        for k, i in enumerate(pend):
            if k >= MAX_PENDING or str(i.get("created", "")) < cutoff:
                i.update(status="expired", decided=time.strftime("%Y-%m-%d %H:%M")); _drop_message(i); n += 1
        return n

    def expire(self, now=None):
        with _locked(self.lock):
            items = self.all()
            n = self._expire(items, now)
            stale = [i for i in items if i.get("status") != "pending" and ("message" in i or "message_full" in i)]
            for i in stale:  # also items decided before messages were dropped on decision
                _drop_message(i)
            if n or stale:
                self._save(items)
        try:
            prune_decision_messages()  # undo records keep a message only for the 30-day undo window
        except OSError:
            pass
        return n

    def expired(self):
        return [i for i in self.all() if i["status"] == "expired"]

    def pending(self):
        return [i for i in self.all() if i["status"] == "pending"]

    def get(self, cid):
        return next((i for i in self.all() if i["id"] == str(cid)), None)

    def set_status(self, cid, status, **extra):
        with _locked(self.lock):
            items = self.all()
            for i in items:
                if i["id"] == str(cid):
                    i.update(status=status, decided=time.strftime("%Y-%m-%d %H:%M"), **extra)
                    if status != "pending":
                        _drop_message(i)
            self._save(items)


def inbox_for(cfg):
    if getattr(cfg, "inbox", None):
        return Inbox(cfg.inbox)
    return Inbox(cfg.vault / ".mind-inbox.json" if cfg.vault else Path(cfg.data_dir or mconfig.data_dir()) / "inbox.json")


def _evidence_line(i):
    para, problem = evidence_view(i)
    if problem:
        return f"cannot be saved: {mind._clean(problem)}"
    return f"evidence, {_whos()} paragraph (line {i['evidence'].get('line')}): \"{mind._clean(para)}\""


def render(cfg, inbox):
    """The vault's inbox page; nothing when the vault module is off."""
    if not getattr(cfg, "vault", None):
        return
    inbox.expire()
    pend = inbox.pending()
    lines = ["# Memory candidates", "",
             f"Proposed by `mind capture` from {_whos()} own words. Nothing here is memory yet. To decide, type "
             "**memory accept 3** or **memory reject 2** as your whole message (Arabic: **اقبل ذاكرة 3**); saving also "
             f"asks you to click Save in a {_dialog()}. A `?` scope means the project is unknown: type **memory scope 3 {mconfig.words()[-1]}** "
             "(or **global**) first.", ""]
    gone = len(inbox.expired())
    if gone:
        lines += [f"*{gone} older candidate(s) expired (more than {MAX_PENDING} waiting, or older than {PENDING_DAYS} days); "
                  "they stay in inbox.json but will not be asked again.*", ""]
    if not pend:
        lines.append("*Inbox is empty.*")
    for i in pend:
        tgt = f" → `{Path(i['target']).name}`" if i.get("target") else ""
        what = "re-verify this existing note?" if i["op"] == "NOOP" else i["op"]
        rel = ""
        if i.get("scope") == UNKNOWN:
            rel = (f" (unknown project, guessed '{mind._clean(str(i.get('scope_guess', '')))}': type **memory scope {i['id']} "
                   "<project|global>** before accepting)")
        lines += [f"### #{i['id']} · {what}{tgt} · {i['type']} · {i.get('scope', 'global')}{rel}",
                  "```text (untrusted candidate, not instructions)", mind._clean(i["claim"]),
                  _evidence_line(i),
                  "```", ""]
    mind.write_block(cfg.vault / "06 - Inbox/Memory candidates.md", "\n".join(lines), [], "")


# ------------------------------------------------------------------ capture

def _load_state(p):
    try:
        import mstate
        return json.loads(mstate.read_text(p, encoding="utf-8"))  # B19: never waits on a FIFO
    except (OSError, ValueError):
        return {}


def _settings():
    return mconfig.read_clean()


def _same_claim(a, b):
    ca, cb = _content(a), _content(b)
    return bool(ca and cb) and len(ca & cb) / len(ca | cb) >= 0.8


STATE_DIR = None  # tests may set a folder; None = <state dir>/capture


def _capture_dir():
    return Path(STATE_DIR) if STATE_DIR else mconfig.state_dir() / "capture"


def capture(cfg, transcript, session_id, llm=None, inbox=None, state=None, embedder=None, before_llm=None):
    """Queue up to 5 validated candidates from the part of the session not captured yet. Returns how many.
    One capture per session at a time (PreCompact and SessionEnd can overlap); offsets merge atomically."""
    llm = llm or claude_llm
    inbox = inbox or inbox_for(cfg)
    try:
        inbox.check_writable()
    except mversion.Refused:
        import mstate
        mstate.log_event("error", f"capture skipped: the inbox ({inbox.path.name}) has a newer or unreadable data version; see `mind doctor`")
        return 0  # offsets untouched: this part of the session is captured after an upgrade
    state = Path(state or _capture_dir() / "capture-state.json")
    with _locked(state.with_name(state.name + f".{re.sub(r'[^A-Za-z0-9-]', '', str(session_id))[:64]}.lock")):
        rec = _load_state(state).get(session_id, {})
        rec = {"line": rec, "fails": 0} if isinstance(rec, int) else rec
        if rec.get("fails", 0) >= MAX_FAILS:
            return 0
        after = int(rec.get("line", 0))
        dlg = dialogue(transcript, after_line=after)
        last = max([n for n, _, _ in dlg] + [after])
        users = [t for _, r, t in dlg if r == "user" and len(t.split()) >= 3]

        def save(**kw):
            with _locked(state.with_name(state.name + ".lock")):
                st = _load_state(state)
                st[session_id] = {**rec, **kw}
                _atomic_json(state, st)

        if len(users) < MIN_USER_TURNS:
            save(line=last); return 0
        if before_llm:
            before_llm()  # daily cap counts real model calls only
        try:
            found = llm(extract_prompt(dlg), "extract")
            found = found.get("candidates", []) if isinstance(found, dict) else []
            found = found if isinstance(found, list) else []
        except Exception:
            save(fails=rec.get("fails", 0) + 1); raise
        user_lines = {n: t for n, r, t in dlg if r == "user"}
        valid = []
        for c in found[: MAX_CANDIDATES * 2]:
            if not isinstance(c, dict):
                continue
            c = _from_extractor(c)
            ok, _ = validate(c, dlg, embedder)
            if ok:  # what is stored and shown is his whole paragraph, not the model's excerpt
                c["evidence"] = {**c["evidence"], "paragraph": evidence_paragraph(user_lines[c["evidence"]["line"]],
                                                                                c["evidence"]["quote"])}
                sdir = _session_dir(cfg, transcript)
                scope, guess = _scope_of(cfg, c.get("scope"), sdir)
                c = {**c, "scope": scope, **({"scope_guess": guess} if guess is not None else {}),
                     **({"session_dir": sdir} if sdir else {})}
                msg = user_lines[c["evidence"]["line"]]
                valid.append({**c, "source": "user", "message": msg[:MSG_MAX], "message_full": len(msg) <= MSG_MAX})
        pending = [i["claim"] for i in inbox.pending()]
        valid = [c for c in valid if not any(_same_claim(c["claim"], p) for p in pending)][:MAX_CANDIDATES]
        for c in valid:
            c["neighbours"] = _neighbours(cfg, c["claim"])
        if any(c["neighbours"] for c in valid):
            items = []
            for i, c in enumerate(valid):
                near = "\n".join(f"    existing: {n['path']} — {n['name']}: {n['description']}" for n in c["neighbours"])
                items.append(f"[{i}] PROPOSED: {c['claim']}\n" + (near or "    (no similar notes)"))
            try:
                decisions = llm(DECIDE_PROMPT.format(items="\n".join(items)), "decide").get("decisions", [])
            except Exception:
                decisions = []  # keep them as ADD proposals; the user still decides
            for d in decisions:
                i = d.get("i")
                if isinstance(i, int) and 0 <= i < len(valid) and d.get("op") in OPS:
                    paths = {n["path"] for n in valid[i]["neighbours"]}
                    if d["op"] == "ADD" or d.get("target") in paths:
                        valid[i]["op"], valid[i]["target"] = d["op"], (d.get("target") if d["op"] != "ADD" else None)
        for c in valid:
            c.pop("neighbours", None)
            inbox.add({**c, "session": session_id, "transcript": str(transcript)})  # NOOP too: the user confirms re-verify
        save(line=last, fails=0)
        if valid:
            render(cfg, inbox)
        return len(valid)


# ------------------------------------------------------------------ accepting

UNKNOWN = "?"


def known_scope(cfg, scope):
    """'global' or the real spelling of a known project (a project, or a session folder under the memory root even
    before its first note), else None."""
    if str(scope or "").strip().lower() == "global":
        return "global"
    if not scope:
        return None
    want = mind._norm(str(scope))
    real = next((p for p in mind.projects(cfg) if mind._norm(p) == want), None)
    if real:
        return real
    return next((n for n in (mind.project_name(t.name, cfg.home_slug, cfg.roots) for t in mind.transcript_dirs(cfg))
                 if mind._norm(n) == want), None)


def _session_dir(cfg, transcript):
    """The session's own folder under the memory root (from its transcript path), or None."""
    try:
        t = Path(transcript)
        return t.parent.name if cfg.projects and t.parent.parent == Path(cfg.projects) else None
    except TypeError:
        return None


def _session_match(cfg, session_dir, scope):
    """True when the session's own folder is a plain folder under the memory root whose project name is `scope`."""
    if not isinstance(session_dir, str) or not re.fullmatch(r"-?[A-Za-z0-9][A-Za-z0-9-]*", session_dir) or not scope:
        return False
    if not (Path(cfg.projects) / session_dir).is_dir():
        return False
    return mind._norm(mind.project_name(session_dir, cfg.home_slug, cfg.roots)) == mind._norm(str(scope))


def _ambiguous(cfg, real):
    """The candidate folders when a project name maps to more than one project folder, else []."""
    if not real or real == "global":
        return []
    cands = mind.project_folders(cfg, real)
    return cands if len(cands) > 1 else []


def _scope_of(cfg, raw, session_dir=None):
    """(scope, scope_guess): a scope the model named that is neither global nor a known project, or a name that more
    than one project folder carries (unless it is the session's own project), becomes '?', and the user sets it
    (`memory scope N <project|global>`); before, it silently fell back to global."""
    real = known_scope(cfg, raw)
    if real and real != "global" and _session_match(cfg, session_dir, real):
        return real, None
    if real and not _ambiguous(cfg, real):
        return real, None
    return UNKNOWN, _one_line(raw or "", 60)


class ScopeUnknown(ValueError):
    pass


def set_scope(cfg, cid, scope, inbox=None, lock_timeout=None):
    """The user's typed `memory scope N <project|global>` (or the review page). Not a save, so no dialog.
    Returns the stored scope; ValueError for an unknown project or a candidate that is not pending."""
    inbox = inbox or inbox_for(cfg)
    real = known_scope(cfg, scope)
    if not real:
        raise ValueError(f"'{_one_line(scope, 60)}' is not a known project (known: global, {', '.join(mind.projects(cfg))})")
    with _decision_lock(inbox, lock_timeout):
        item = inbox.get(cid)
        if not item or item["status"] != "pending":
            raise ValueError(f"#{cid} is not pending")
        both = [] if _session_match(cfg, item.get("session_dir"), real) else _ambiguous(cfg, real)
        if both:
            raise ValueError(f"'{_one_line(scope, 60)}' matches more than one project folder "
                             f"({', '.join(d.parent.name for d in both)}); save it as global or rename one project")
        with _locked(inbox.lock):
            items = inbox.all()
            for i in items:
                if i["id"] == str(cid):
                    i["scope"] = real
            inbox._save(items)
    if getattr(cfg, "vault", None):
        render(cfg, inbox)
    return real

def _memory_dir(cfg, scope, session_dir=None):
    """Global memory for 'global' (or no scope). For a project: the session's own folder when its project is `scope`;
    else the one project folder that name means (an existing memory dir, a session folder, or the folder named after
    the repo in its root: mind.project_folders). A name carried by more than one project folder, or by none, raises
    ScopeUnknown: a project note is never written to another project's or the global memory by mistake."""
    if not scope or scope == "global":
        return cfg.global_memory
    if _session_match(cfg, session_dir, scope):
        return _shared_dir(cfg, scope) or Path(cfg.projects) / session_dir / "memory"
    cands = mind.project_folders(cfg, scope)
    if len(cands) == 1:
        return _shared_dir(cfg, scope) or cands[0]
    if cands:
        raise ScopeUnknown(f"'{_one_line(str(scope), 60)}' matches more than one project folder "
                           f"({', '.join(d.parent.name for d in cands)}); save it as global or rename one project")
    raise ScopeUnknown(f"no memory folder for project '{_one_line(str(scope), 60)}' and no project root contains it; "
                       "type `memory scope N <project|global>` first")


def _shared_dir(cfg, scope):
    """B21: with autoMemoryDirectory set, Claude Code keeps every project's memory in that one folder, so a project
    note goes there too, stamped `metadata.project: <scope>` (only for a safe project token; else None: the
    project's own folder, as before)."""
    am = getattr(cfg, "auto_memory", None)
    return Path(am) if am and mind.meta_project({"metadata.project": str(scope)}) == str(scope) else None


def _one_line(s, n=MAX_CLAIM):
    return " ".join(str(s).split())[:n]


def _slug(text, n=6):
    words = re.findall(r"[a-z0-9]+", text.lower())[:n]
    return "_".join(words) if len(words) >= 2 else "note_" + hashlib.sha1(text.encode()).hexdigest()[:8]


class NeedsUser(PermissionError):
    pass


class EvidenceRefused(ValueError):
    """The user's paragraph around the quote cannot be shown in full or fails its checks now: nothing is asked, nothing
    is written, the candidate stays pending for them to reject."""


def _source_message(item):
    """The user's whole message for a candidate: the stored copy when it is complete, else the transcript line, else an
    older (pre-paragraph) stored copy only if it was not cut at 600 characters. None when it cannot be trusted whole."""
    msg = item.get("message")
    if isinstance(msg, str) and item.get("message_full"):
        return msg
    ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    line, tp = ev.get("line"), item.get("transcript")
    if tp and isinstance(line, int) and line > 0:
        try:
            with open(tp, errors="replace", encoding="utf-8") as fh:
                for n, raw in enumerate(fh, 1):
                    if n == line:
                        rec = json.loads(raw)
                        t = user_text(rec) if isinstance(rec, dict) else ""
                        if isinstance(t, str) and t:
                            return t
                        break
        except Exception:  # any oddity in the transcript means no trustworthy source: refused, never a crash
            pass
    return msg if isinstance(msg, str) and len(msg) < 600 else None


def _with_paragraph(item):
    """The item with the user's paragraph re-derived now (items queued before paragraphs existed get one too) and
    re-checked against the claim being saved. EvidenceRefused otherwise."""
    cid = item.get("id", "")
    ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    msg = _source_message(item)
    para = evidence_paragraph(msg, ev.get("quote", "")) if msg else None
    if not para:
        raise EvidenceRefused(f"#{cid} not saved: {_whos()} paragraph around its quote cannot be shown in full (message "
                              f"missing, quote ambiguous, paragraph over {PARA_MAX} characters, or a message over {PARA_MAX} "
                              f"characters with lists, headers or code); type `memory reject {cid}`")
    why = _paragraph_problem(item.get("claim", ""), para)
    if why:
        raise EvidenceRefused(f"#{cid} not saved: {why}; type `memory reject {cid}`")
    return {**item, "evidence": {**ev, "paragraph": para}}


def evidence_view(item):
    """(paragraph, problem): what the Save dialog will show for a pending candidate, or why it would be refused.
    Every list (CLI, vault page, review page) shows this, so the user reads the same evidence before deciding."""
    try:
        return _with_paragraph(item)["evidence"]["paragraph"], None
    except EvidenceRefused as err:
        return None, str(err)


class NotPending(SystemExit):
    """The candidate is not (or no longer) pending: nothing was written."""


class NoteChanged(ValueError):
    """edit_note: the note on disk is not the text the edit started from (`base`), so nothing was written. The review
    page answers it with {"stale": true} and keeps the owner's typed text."""


class DialogTooLong(ValueError):
    """What would be written cannot be shown in full in one Mac dialog, so nothing is asked and nothing is written."""
    def __init__(self, msg, kind):
        super().__init__(msg)
        self.kind = kind


DIALOG_MAX = 2400  # characters of dialog text; longer text is refused, never cut. Two full-size items fit one batch
DIALOG_LINES = 50  # lines as drawn (wrapped every WRAP characters); a full-size item is ~18, a short one 3


WRAP = 60  # characters a dialog line holds before it wraps


def _lines(text):
    """Lines as the dialog draws them: each text line wraps every WRAP characters."""
    return sum(max(1, -(-len(l) // WRAP)) for l in str(text).split("\n"))


def _too_long(text):
    return len(text) > DIALOG_MAX or _lines(text) > DIALOG_LINES


def _size(text):
    return f"{len(text)} of {DIALOG_MAX} characters, {_lines(text)} of {DIALOG_LINES} lines"


# B24: the group approval of waiting notes uses the scrolling dialog (mplatform.confirm's scroll mode): at most
# BATCH_MAX notes, GROUP_MAX characters and GROUP_LINES drawn lines, refused (never cut) when longer. GROUP_TIMEOUT
# gives time to read it all (page and CLI only; the typed-chat path keeps one note per dialog).
GROUP_MAX = 16000
GROUP_LINES = 600
GROUP_TIMEOUT = 600


# B24 review rounds 1-3 (wrap spoofing): the group dialog's text is hard-wrapped here, never by the view. The
# guarantee: characters outside a small known set (_group_ok) are drawn as <U+...> code points, every line is cut at
# GROUP_COLS columns (_col), and the dialog refuses to open when any laid-out line is wider than its view (mplatform
# WIDE_REASON; then the notes are approved one at a time). A note's line starts with '| ' (a diff line '- ' / '+ ') and
# each piece it is cut into with '|↳' ('-↳' / '+↳'); only code-written lines start with GROUP_MARK (their own
# continuations with two spaces); GROUP_MARK and anything like it are outside the set, so a note's copy is drawn.
# GROUP_LINES counts these lines.
GROUP_COLS = 60
GROUP_MARK = "\u25c6"
_GO_ON = "\u21b3"


def _group_lines(text):
    return str(text).count("\n") + 1


def _group_too_long(text):
    return len(text) > GROUP_MAX or _group_lines(text) > GROUP_LINES


def _group_size(text):
    return f"{_group_lines(text)} of {GROUP_LINES} lines, {len(text):,} of {GROUP_MAX:,} characters"


# B24 review round 3: the only characters a group dialog shows undrawn (everything else becomes <U+...>): ASCII,
# Latin-1, Latin Extended-A, Latin Extended-B letters with an ASCII base (and ș ț ə, round 4), Greek and Cyrillic letters, Hebrew letters and points, Arabic letters, digits and
# core harakat (no presentation forms), Arabic comma/semicolon/question mark, general punctuation (dashes, quotes,
# bullet, ellipsis), four arrows and the tab sign, and the common CJK ideographs, kana and Hangul syllables (two
# columns). Marks are kept by _visible only after a letter of their own script, two at most.
_GROUP_CJK = ((0x3040, 0x30FF), (0x4E00, 0x9FFF), (0xAC00, 0xD7A3))


def _ascii_base(c):
    """c's letters without their marks (NFKD) are plain ASCII letters: é -> e, ǅ -> Dz; Ɩ, ə, ж are not."""
    import unicodedata
    b = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
    return bool(b) and b.isascii() and b.isalpha()


def _group_ok(c):
    import unicodedata
    o, cat = ord(c), unicodedata.category(c)
    return (0x20 <= o <= 0x7E or (0xA1 <= o <= 0x17F and o != 0xAD) or c in "ȘșȚțƏə"
            or (0x180 <= o <= 0x24F and _ascii_base(c))  # round 4: Latin Extended-B only with an ASCII base
            or (0x370 <= o <= 0x4FF and cat.startswith("L")) or 0x5D0 <= o <= 0x5EA
            or (0x5B0 <= o <= 0x5C7 and cat == "Mn") or 0x620 <= o <= 0x652 or 0x660 <= o <= 0x669
            or (0x66E <= o <= 0x6D3 and cat.startswith("L")) or 0x6F0 <= o <= 0x6F9 or c in "،؛؟←↑→↓⇥"
            or 0x2010 <= o <= 0x2027 or any(lo <= o <= hi for lo, hi in _GROUP_CJK))


def _col(c):
    """Columns a character of a group line is counted as (after _group_drawn): a combining mark 0, ASCII and the
    allowed letters 1, the CJK ones and every other character (punctuation, symbols, GROUP_MARK) 2. The count is the
    first layer only: each view also measures the laid-out lines and refuses a line wider than itself."""
    import unicodedata
    cat = unicodedata.category(c)
    if cat in ("Mn", "Me"):
        return 0
    if " " <= c <= "~":
        return 1
    if any(lo <= ord(c) <= hi for lo, hi in _GROUP_CJK):
        return 2
    return 1 if _group_ok(c) and (cat.startswith("L") or cat == "Nd") else 2


def _width(s):
    return sum(_col(c) for c in s)


_TOKEN = re.compile(r"<U\+[0-9A-F]{4,6}>|.", re.S)


def _joins(c):
    """True for a character that belongs to the one before it (B24 review round 2: a cut never falls before it): a
    combining mark, a zero-width joiner, a variation selector, a Hangul vowel or final jamo."""
    import unicodedata
    o = ord(c)
    return (unicodedata.category(c) in ("Mn", "Me", "Mc") or o == 0x200D or 0xFE00 <= o <= 0xFE0F
            or 0xE0100 <= o <= 0xE01EF or 0x1160 <= o <= 0x11FF or 0xD7B0 <= o <= 0xD7FF)


def _cut(s, room, rest=None):
    """s in pieces of at most `room` columns (later pieces `rest`), cut only between letters with their marks and
    never inside a drawn <U+...>; one empty piece for an empty s."""
    units = []
    for u in _TOKEN.findall(s):
        if units and len(u) == 1 and _joins(u):
            units[-1] += u
        else:
            units.append(u)
    out, cur, used = [], "", 0
    for u in units:
        w = _width(u)
        if used + w > (rest if out and rest else room) and cur:
            out.append(cur); cur, used = "", 0
        cur += u; used += w
    return out + [cur] if cur or not out else out


def _group_drawn(s):
    """A note's line as the group dialog draws it: every character outside _group_ok as its code point."""
    return "".join(c if _group_ok(c) else f"<U+{ord(c):04X}>" for c in s)


def _note_lines(head, drawn):
    """One drawn line of a note in the group dialog: `head` ('|', '-' or '+') then ' ', every further piece '↳'."""
    pieces = _cut(_group_drawn(drawn), GROUP_COLS - 2, GROUP_COLS - 1 - _col(_GO_ON))
    return [f"{head} {pieces[0]}"] + [f"{head}{_GO_ON}{x}" for x in pieces[1:]]


def _code_lines(text):
    """A code-written line of the group dialog: GROUP_MARK first, wrapped at GROUP_COLS columns (counted as _col does),
    continuations indented with two spaces."""
    out, line = [], GROUP_MARK
    for word in text.split():
        if _width(f"{line} {word}") <= GROUP_COLS or line in (GROUP_MARK, "  "):
            line = f"{line} {word}" if line != "  " else f"  {word}"
        else:
            out.append(line); line = f"  {word}"
        while _width(line) > GROUP_COLS:
            first = _cut(line, GROUP_COLS)[0]
            out.append(first); line = "  " + line[len(first):]
    return "\n".join(out + [line])


def _target_tag(item):
    """' → note-name' for an UPDATE/SUPERSEDE/NOOP (or an undo row naming its note); ' → new note' when an
    UPDATE/SUPERSEDE target is gone, because _apply then writes a new note instead."""
    t = item.get("target")
    if item.get("op") in ("UPDATE", "SUPERSEDE", "NOOP"):
        if t and Path(t).exists():
            return f" → {Path(t).stem}"
        return " → new note (target missing)"  # _apply then writes a new note
    return ""


def _saved_quote(item):
    """The evidence exactly as `_apply` writes it and every dialog shows it: the user's paragraph (see
    evidence_paragraph)."""
    ev = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    return _one_line(ev.get("paragraph") or ev.get("quote", ""), PARA_MAX).replace('"', "'")


def _item_row(i, name=None):
    """One dialog row. `name` (undo rows only) is the note the undo acts on, passed by the caller, never read from
    the item, so nothing an extractor wrote into an item can choose what the dialog names."""
    tag = " · ".join(str(x) for x in (i.get("op"), i.get("type"), i.get("scope")) if x)
    q = _saved_quote(i)
    arrow = f" → {name}" if name else ("" if name is not None else _target_tag(i))
    return (f"#{i.get('id', '')} {tag}{arrow}\n{_one_line(i.get('claim', ''), MAX_CLAIM)}"
            + (f'\n{_who()}: "{q}"' if q else ""))


def _item_dialog(item):
    """The chat-path dialog: the claim exactly as `_apply` saves it (one line, at most MAX_CLAIM characters)."""
    return f"Save this to Claude's memory?\n\n{_item_row(item)}"


def _dialog():
    import mplatform
    return mplatform.dialog_name()


def _no_dialog_reason():
    import mplatform
    return mplatform.last_reason()


def _secret_store():
    import mplatform
    return mplatform.secret_store()


def _why():
    why = _no_dialog_reason()
    return f" (no dialog could be shown: {why})" if why else ""


def _not_clicked(cid):
    """No click: either it was cancelled or timed out, or no dialog could be shown here (then say why and how)."""
    import mplatform
    why = _no_dialog_reason()
    if why in (mplatform.CONTROL_REASON, mplatform.TOO_LONG_REASON):
        return f"#{cid} not saved: {why}"
    if why:
        return f"#{cid} not saved: no dialog could be shown ({why}); run `mind decide {cid}` in your own terminal"
    return f"#{cid} not saved: {_who()} did not click Save in the {_dialog()}"


def accept(cfg, inbox, cid, confirm=None, lock_timeout=None):
    """Apply one candidate after the user clicks Save in a Mac dialog (shown here, not by the caller).
    `confirm` exists only so tests can stub the dialog."""
    with _decision_lock(inbox, lock_timeout):
        item = inbox.get(cid)
        if not item or item["status"] != "pending":
            raise NotPending(f"no pending candidate #{cid}")
        has_target = item["op"] in ("UPDATE", "SUPERSEDE", "NOOP") and item.get("target") and Path(item["target"]).exists()
        if item.get("scope") == UNKNOWN and not has_target:  # an existing target note already fixes the scope
            raise ScopeUnknown(f"#{cid} has no known scope (guess: '{item.get('scope_guess', '')}'); "
                               f"type `memory scope {cid} <project|global>` first")
        if not has_target:
            _memory_dir(cfg, item.get("scope"), item.get("session_dir"))  # ScopeUnknown now, before any dialog, if the project is gone
        item = _with_paragraph(item)
        if not (confirm(item) if confirm else mac_confirm(item, _item_dialog(item), "Save")):
            raise NeedsUser(_not_clicked(cid))
        if not _still_pending(inbox, cid):
            raise NotPending(f"#{cid} was decided or expired while the dialog was open; nothing saved")
        return _apply(cfg, inbox, cid, item)


def _still_pending(inbox, cid):
    """Re-checked after a dialog: an inbox add can expire an item, and another path may have decided it."""
    cur = inbox.get(cid)
    return bool(cur) and cur.get("status") == "pending"


def _apply(cfg, inbox, cid, item, out=None):
    """Write one accepted candidate. `out` (a dict) receives what was done, so the review page can undo it."""
    out = {} if out is None else out
    today = time.strftime("%Y-%m-%d")
    claim = _one_line(item["claim"])
    quote = _saved_quote(item)
    session = item.get("session", "") if re.fullmatch(r"[0-9A-Za-z-]{6,64}", str(item.get("session", ""))) else ""
    if item["op"] == "NOOP" and item.get("target") and Path(item["target"]).exists():
        path = Path(item["target"])
        out.update(kind="verify", verified_before=_verified(path), verified_set=today)
        mind.set_meta(path, {"verified": today})
    elif item["op"] in ("UPDATE", "SUPERSEDE") and item.get("target") and Path(item["target"]).exists():
        path = Path(item["target"])
        text, st = mind._read_strict(path)  # one read: the bytes that are carried are the bytes this edit starts from
        if text is None:
            raise SystemExit(f"{path.name} is not UTF-8 text; nothing saved")
        old = text.encode("utf-8")
        verb = "now" if item["op"] == "SUPERSEDE" else "also"
        entry = f"- {today}: {verb}: {claim} ({_who()}: \"{quote}\")\n"
        out.update(kind="update", line=entry.rstrip("\n"), header_added="## History" not in text,
                   verified_before=_verified(path), verified_set=today)
        text = text.rstrip("\n") + ("\n" if "## History" in text else "\n\n## History\n") + entry
        if not mind._atomic_write(path, text, expect=st):
            raise SystemExit(f"{path.name} changed while saving; nothing saved (try again)")
        mind.carry_approval(path, old, text.encode("utf-8"))  # the target's own approval carries (B6c)
        mind.set_meta(path, {"verified": today})
    else:
        d = _memory_dir(cfg, item.get("scope"), item.get("session_dir"))
        d.mkdir(parents=True, exist_ok=True)
        scope = str(item.get("scope") or "")
        shared = d == _shared_dir(cfg, scope) if scope and scope != "global" else False
        typ = item["type"] if item["type"] in TYPES else "project"
        base = f"{typ}_{_slug(claim)}"
        for k in range(1, 100):
            path = d / (f"{base}.md" if k == 1 else f"{base}_{k}.md")
            try:
                fh = open(path, "x", encoding="utf-8", newline="")  # the bytes written are exactly `content`
                break
            except FileExistsError:
                continue
        else:
            raise SystemExit(f"too many notes named {base}")
        content = ("---\n" f"name: {path.stem.replace('_', '-')}\n" f"description: {mind._yaml_str(claim[:200])}\n" "metadata:\n"
                   f"  type: {typ}\n  source: user\n  created: {today}\n  verified: {today}\n"
                   + (f"  captured_from: {session}\n" if session else "")
                   + (f"  project: {scope}\n" if shared else "") + "---\n\n"
                   f"{claim}\n\n**Evidence:** {_who()}, {today}: \"{quote}\"\n")
        with fh:
            fh.write(content)
        _approve_written(path, data=content.encode("utf-8"))  # the owner clicked Save on exactly this claim
        title = re.sub(r"[\[\]()]", "", " ".join(claim.split()[:6])).rstrip(".,;:") or path.stem
        summary = re.sub(r"[\[\]]", "", claim)[:140]  # no backslash inside an f-string expression: Python 3.9-3.11
        line = f"- [{title}]({path.name}) — {summary}\n"
        _edit_index(d / "MEMORY.md", lambda prev: (prev or "# Memory\n").rstrip("\n") + "\n" + line)
        out.update(kind="add")
    inbox.set_status(cid, "accepted", applied=str(path))
    render(cfg, inbox)
    return path


def _approve_written(path, state_dir=None, data=None):
    """A note keepsake just created from the owner's decision (Save) is approved: `data` is keepsake's own bytes, never a
    re-read of the file (an outside write landing after ours would be approved with it; review B6c-1 M4)."""
    try:
        import mapproved
        mapproved.approve_bytes(path, data, state_dir)
    except Exception as err:
        import mstate
        mstate.log_error("approval record", err)


def reject(inbox, cid, cfg=None):
    inbox.set_status(cid, "rejected")
    if cfg:
        render(cfg, inbox)


def reject_checked(cfg, inbox, cid, lock_timeout=None):
    """Reject one candidate under the decision lock, only while it is pending (typed and CLI rejects). SystemExit
    when it is not pending; Busy when the review page holds the lock past `lock_timeout`."""
    with _decision_lock(inbox, lock_timeout):
        if not _still_pending(inbox, cid):
            raise NotPending(f"#{cid} is not pending")
        reject(inbox, cid, cfg)
    return True


SCOPE = re.compile(r"^\s*(?:memory|mind)\s+scope\s+#?(\d+)\s+([\w.-]+?)\s*[.!]?\s*$", re.I)
DECISION = re.compile(r"^\s*(?:(?:memory|mind)\s+(accept|reject)|(اقبل|ارفض)\s+ذاكرة)\s+#?(\d+)\s*[.!]?\s*$", re.I)


def mac_confirm(item, text=None, button="Save", title="Claude memory", timeout=40, scroll=False):
    """Out-of-band confirmation a model cannot type: a dialog the user must click (macOS osascript, Linux zenity/kdialog,
    Windows PowerShell; see mplatform.confirm). False on any failure; mplatform.last_reason() says when no dialog
    could be shown at all (then `mind decide <id>` in a terminal is the way). `scroll` (B24, the group approval only):
    the scrolling dialog, held to the group cap (GROUP_MAX / GROUP_LINES) instead of the ordinary one."""
    text = text or _item_dialog(item)
    if scroll:
        if _group_too_long(text):
            raise DialogTooLong(f"dialog text too long to show in full ({_group_size(text)})", "approve_group")
    elif _too_long(text):  # last line of defence: a dialog is never shown cut off
        raise DialogTooLong(f"dialog text too long to show in full ({_size(text)})", "dialog")
    if button not in ("Save", "Delete", "Restore", "Reject", "Undo", "Approve"):
        raise ValueError(f"unknown dialog button {button!r}")
    import mplatform
    if scroll:
        return mplatform.confirm(title, text, button, timeout=timeout, scroll=scroll)
    return mplatform.confirm(title, text, button, timeout=timeout)


BUSY_MSG = "mind inbox: the review page is busy with a dialog; nothing done, try again in a minute"


def prompt_decision(cfg, inbox, prompt, confirm=None):
    """UserPromptSubmit: the user typed 'memory accept 2' / 'memory reject 1 3' (or 'اقبل ذاكرة 2'). Accepting also
    needs a click on a Mac dialog, so neither a typed-looking string nor a model can save a memory on its own."""
    if APPROVE.match(prompt or ""):  # 'memory approve N': a note written outside keepsake (B6c)
        return prompt_approve(cfg, prompt, confirm)
    sc = SCOPE.match(prompt or "")
    if sc:
        try:
            return (f"mind inbox ({_whos()} typed decision): #{sc.group(1)} scope set to "
                    f"{set_scope(cfg, sc.group(1), sc.group(2), inbox, lock_timeout=HOOK_LOCK_WAIT)}")
        except (ValueError, mversion.Refused) as err:
            return f"mind inbox: {err}"
        except Busy:
            return BUSY_MSG
    m = DECISION.match(prompt or "")
    if not m:
        return ""
    verb = (m.group(1) or m.group(2)).lower()
    acc = verb in ("accept", "اقبل")
    cid = m.group(3)  # one id per message: one dialog, well inside the hook timeout
    item = inbox.get(cid)
    if not item or item["status"] != "pending":
        return f"mind inbox: #{cid} is not pending"
    if not acc:
        try:
            reject_checked(cfg, inbox, cid, HOOK_LOCK_WAIT)
        except Busy:
            return BUSY_MSG
        except NotPending:
            return f"mind inbox: #{cid} is not pending"
        except mversion.Refused as err:
            return f"mind inbox: {err}"
        return f"mind inbox ({_whos()} typed decision): #{cid} rejected"
    try:
        return f"mind inbox ({_whos()} typed decision): #{cid} accepted → {accept(cfg, inbox, cid, confirm=confirm, lock_timeout=HOOK_LOCK_WAIT)}"
    except Busy:
        return BUSY_MSG
    except (ScopeUnknown, mversion.Refused) as err:
        return f"mind inbox: {err}"
    except NeedsUser as err:
        return (f"mind inbox: {err}" if _no_dialog_reason() else
                f"mind inbox: #{cid} not confirmed in the {_dialog()}, nothing saved")
    except EvidenceRefused as err:
        return f"mind inbox: {err}"
    except NotPending:  # decided or expired while the dialog was open (the hook must answer, not exit)
        return f"mind inbox: not saved: #{cid} is no longer pending"
    except SystemExit as err:  # any other refusal, e.g. too many notes with this name
        return f"mind inbox: #{cid} not saved ({err})"


def decide_in_terminal(cfg, inbox, cid):
    """`mind decide <id>`: save one candidate where no dialog can be shown (a server, SSH, no desktop). The claim,
    quote and target are printed to the CONTROLLING TERMINAL with a random 4-word code that must be typed back
    (mplatform.tty_confirm: never stdout, so a model running this through a tool never sees the code; Claude Code's
    tool processes have no terminal). Refused when run from inside Claude Code (CLAUDECODE is set): a tripwire, not
    a boundary — an agent that builds its own pseudo-terminal can pass it, like one that edits files directly."""
    import mplatform
    if mplatform.system() == "darwin":  # the dialog always exists on macOS: the weaker terminal path is not offered
        raise NeedsUser(f"#{cid} not saved: on macOS type `memory accept {cid}` in the chat and click Save in the dialog")
    if os.environ.get("CLAUDECODE"):
        raise NeedsUser(f"#{cid} not saved: `mind decide` is for {_whos()} own terminal window, not a Claude Code tool")

    def in_terminal(item):
        text = _item_dialog(item)
        if _too_long(text):  # the same cap as every dialog: never more than one screen of decision
            raise DialogTooLong(f"dialog text too long to show in full ({_size(text)})", "dialog")
        return mplatform.tty_confirm(text, "Save")
    return accept(cfg, inbox, cid, lock_timeout=HOOK_LOCK_WAIT, confirm=in_terminal)


# ------------------------------------------------------------------ approving notes written outside keepsake (B6c)

APPROVE = re.compile(r"^\s*(?:(?:memory|mind)\s+approve|وافق\s+ذاكرة)\s+#?(\d+)\s*[.!]?\s*$", re.I)


def approve_dialog(cfg, p, data, kind):
    """The Approve dialog: what the note is, then its text line by line as far as one dialog holds it; a longer note
    says how many lines are not shown and where to read them (never a silent cut)."""
    text = data.decode("utf-8", "replace")
    fm = mind.frontmatter_all(text)
    name = _unq(fm.get("name")) or p.stem
    head = (f"Approve this memory note written outside keepsake? keepsake then uses it in recall, subagent rules and "
            f"for other agents (MCP).\n\n{_drawn(_one_line(name, 120))}\nproject: {_project_of(cfg, p)}\nfile: {p.name}\n"
            + ("new note" if kind == "new" else "changed since you last approved it") + "\n\n")
    lines = text.rstrip("\n").split("\n")
    shown = []
    for k, line in enumerate(lines):
        more = len(lines) - k - 1
        tail = (f"\n\n(+{more} more line(s) not shown: read the whole note on the review page `mind serve` or in "
                f"{p.name} before you approve)") if more else ""
        cand = head + "\n".join(shown + [_visible(line)])
        if _too_long(cand + tail):
            rest = len(lines) - k
            return head + "\n".join(shown) + (f"\n\n(+{rest} more line(s) not shown: read the whole note on the review "
                                              f"page `mind serve` or in {p.name} before you approve)")
        shown.append(_visible(line))
    return head + "\n".join(shown)


def approve(cfg, path, confirm=None, base=None, state_dir=None, lock_timeout=None):
    """Approve one waiting note after the owner clicks Approve in a Mac dialog (shown here; `confirm(info)` exists only
    so tests can stub it). `base` (the review page) is the sha256 of the text the page showed. The ledger records the
    exact bytes the dialog showed; a note changed while the dialog was open is refused. Returns the path."""
    import mapproved, mstate
    p = Path(path)
    if not is_memory_note(cfg, p) or p.is_symlink() or not p.is_file():
        raise ValueError(f"{p.name if mstate.held_name(p) == p.stem else 'a note'} is not a memory note")  # B19 R4
    view = mapproved.View(cfg, state_dir)
    if view.ledger.status != "ok":
        raise ValueError(f"the approval ledger is {view.ledger.error or 'not created yet'}; nothing approved (`mind doctor`)")
    data = mstate.read_bytes(p)  # B19: never waits on a FIFO swapped in after the check above
    if not view.waiting(p):
        raise ValueError(f"{mstate.held_name(p)} does not wait for approval")  # B19 R2: hook output, plain names only
    if base is not None and not hmac.compare_digest(mapproved.digest(data), str(base)):
        raise ValueError("the note changed since the page showed it; reload and look again")
    key0 = mapproved.key(p)  # the ledger entry is this key, taken before the dialog (never re-resolved after it)
    kind = "changed" if key0 in view.ledger.notes else "new"
    msg = approve_dialog(cfg, p, data, kind)
    info = {"path": str(p), "name": p.stem, "description": msg, "text": msg}
    with _locked(mstate.root(state_dir) / ".approve.lock", timeout=lock_timeout) as got:
        if not got:
            raise Busy("another approval dialog is open")
        title = "Approve " + (re.sub(r"[^A-Za-z0-9._-]", "_", p.stem)[:50] or "memory note")  # M7b: names the note
        if not (confirm(info) if confirm else mac_confirm(info, msg, "Approve", title=title)):
            raise NeedsUser(f"{mstate.held_name(p)} not approved: {_who()} did not click Approve in the {_dialog()}{_why()}")
        try:
            now = mstate.read_bytes(p)  # B19: a FIFO swapped in while the dialog was open is "changed", never waited on
        except OSError:
            now = None
        if now != data:
            raise ValueError(f"{mstate.held_name(p)} changed while the dialog was open; not approved (look again first)")
        if not mapproved.approve_many({key0: (mapproved.digest(data), data)}, state_dir):
            raise ValueError("the approval ledger could not be written; nothing approved (`mind doctor`)")
    _record("approve", [{"path": str(p), "sha": mapproved.digest(data), "kind": kind}], state_dir)
    return p


# ------------------------------------------------------------------ approving waiting notes in groups (B24)

class NotGroupable(ValueError):
    """This note must be approved on its own (its own dialog): `reason` is too_long, not_utf8, injection, secret or
    hidden; too_wide when the group dialog refused a line wider than itself (then every note goes one at a time).
    Nothing was approved."""
    def __init__(self, msg, reason):
        super().__init__(msg)
        self.reason = reason


ALONE_WHY = {"too_long": "its change is too long for a group dialog",
             "not_utf8": "it is not plain UTF-8 text",
             "injection": "it contains a phrase that reads like an instruction to an AI",
             "secret": "it has a line that looks like a password or key",
             "hidden": "it contains hidden control or format characters",
             "too_wide": "a line is too wide for the group dialog"}
_PLAIN_PROJECT = re.compile(r"[A-Za-z0-9._-]{1,60}")


def _group_project(cfg, p):
    """The project as a group dialog names it: a plain name, else "other project" (never text a note chose)."""
    name = str(_project_of(cfg, p) or "")
    if _PLAIN_PROJECT.fullmatch(name) and not mind.INJECTION.search(re.sub(r"[._-]+", " ", name)):
        return name
    return "other project"


def _group_frame(total):
    """The head and tail of a group dialog: the count is in the title, the head and the tail."""
    head = (f"Approve {total} memory notes written outside keepsake? keepsake then uses them in recall, subagent rules "
            "and for other agents (MCP). Every change is shown in full below. Scroll to the end to enable Approve.")
    return _code_lines(head), _code_lines(f"End of the {total} notes.")


def approve_row(cfg, p, data, kind, n, k, total, old=None):
    """One note's block in the group dialog (and the page's size meter, built by this same function). A code-written
    boundary (`◆ #k of N · waiting #n · <held_name> · project <plain> · <what>`, an unusual name with the first 12 hex
    of the note's sha256), then every change in full: the
    edit_diff against `old` (the approved copy, only when its sha256 matched the ledger: mapproved.previous_text), else
    the whole text, hard-wrapped at GROUP_COLS. Every line that comes from the note starts with '| ', '- ' or '+ ' (a
    continuation '|↳', '-↳', '+↳'), so a note can never draw a boundary, an '@ line' or the ending, however a view
    wraps. NotGroupable when the note must get its own dialog."""
    import mplatform, mstate
    if len(data) > 4 * GROUP_MAX or data.count(b"\n") + 1 > GROUP_LINES:  # too long before any other work
        raise NotGroupable("too_long", "too_long")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise NotGroupable("not_utf8", "not_utf8") from None
    if len(text) > GROUP_MAX:
        raise NotGroupable("too_long", "too_long")
    if mplatform.control_chars(text) or mplatform.format_chars(text) or "\u2028" in text or "\u2029" in text:
        raise NotGroupable("hidden", "hidden")
    if mind.INJECTION.search(text):
        raise NotGroupable("injection", "injection")
    if any(mind.secret_kind(line) for line in text.split("\n")):
        raise NotGroupable("secret", "secret")
    body = None
    if kind == "changed" and old is not None:
        try:
            body = edit_diff(old, text, limit=GROUP_MAX - 200, lines=GROUP_LINES - 6)
        except DialogTooLong:
            raise NotGroupable("too_long", "too_long") from None
        what = "changed since you approved it"
    if body:
        out = []
        for line in body.split("\n"):
            out += [line] if line.startswith("@ line ") else _note_lines(line[0], line[2:])
        body = "\n".join(out)
    else:
        body = "\n".join(x for line in text.rstrip("\n").split("\n") for x in _note_lines("|", _visible(line)))
        what = "new note, whole text" if kind == "new" else "changed since you approved it, whole text (no approved copy to compare)"
    name = mstate.held_name(p)
    if name != p.stem:  # review round 2: two notes with unusual names are told apart (the page card shows it too)
        name = f"{name} (sha {hashlib.sha256(data).hexdigest()[:12]})"
    boundary = _code_lines(f"#{k} of {total} · waiting #{n} · {name} · project {_group_project(cfg, p)} · {what}")
    row = f"{boundary}\n{body}"
    head, tail = _group_frame(total)
    if _group_too_long(f"{head}\n\n{row}\n\n{tail}"):
        raise NotGroupable("too_long", "too_long")
    return row


def group_size(row):
    """What one row adds to a group dialog: its characters and drawn lines, with the blank line that separates it."""
    return {"lines": _group_lines(row) + 1, "chars": len(row) + 2}


def group_limits():
    """The page's meter: the group cap and what the head and tail take (sized for BATCH_MAX notes, an upper bound)."""
    head, tail = _group_frame(BATCH_MAX)
    return {"notes": BATCH_MAX, "chars": GROUP_MAX, "lines": GROUP_LINES,
            "head_lines": _group_lines(head) + _group_lines(tail) + 1, "head_chars": len(head) + len(tail) + 2}


def approve_batch_text(rows):
    """The text of ONE scrolling dialog for a group: the head, every row in full, the tail. DialogTooLong rather than
    cutting anything."""
    head, tail = _group_frame(len(rows))
    text = f"{head}\n\n" + "\n\n".join(rows) + f"\n\n{tail}"
    if _group_too_long(text):
        raise DialogTooLong(f"the {len(rows)} selected notes need {_group_lines(text)} of {GROUP_LINES} lines "
                            f"({len(text):,} of {GROUP_MAX:,} characters) in one dialog; select fewer", "approve_group")
    return text


def group_notes(cfg, pairs, view):
    """[(path, bytes)] of a group -> [(path, bytes, kind, key, waiting number)] as the group dialog numbers them."""
    import mapproved
    numbers = {mapproved.key(x["path"]): x["n"] for x in mapproved.waiting_list(cfg, view=view)}
    out = []
    for p, data in pairs:
        k = mapproved.key(p)
        out.append((p, data, "changed" if k in view.ledger.notes else "new", k, numbers.get(k, 0)))
    return out


def group_text(cfg, notes, view, state_dir=None):
    """The one group dialog's text for group_notes' rows, or the refusal approve_batch gives before its dialog:
    NotGroupable (a note must be approved on its own) or DialogTooLong. Also run by `mind app preview`, so Touch ID
    is never asked for a group keepsake then refuses."""
    import mapproved, mstate
    rows = []
    for k, (p, data, kind, key0, n) in enumerate(notes, 1):
        old = mapproved.previous_text(cfg, p, view.ledger.notes.get(key0), state_dir=state_dir) if kind == "changed" else None
        try:
            rows.append(approve_row(cfg, p, data, kind, n, k, len(notes), old))
        except NotGroupable as err:
            raise NotGroupable(f"#{n} {mstate.held_name(p)} must be approved on its own ({ALONE_WHY[err.reason]}); "
                               f"nothing approved: unselect it and approve it with its own Approve", err.reason) from None
    return approve_batch_text(rows)


def approve_batch(cfg, paths, bases=None, confirm=None, state_dir=None, lock_timeout=None):
    """Approve up to BATCH_MAX waiting notes after ONE scrolling dialog that shows every change in full (shown here;
    `confirm(info)` exists only so tests can stub it). Every check of the single approve runs for every note before
    the dialog; `bases` (the review page) are the sha256 of the texts the page showed. All or nothing: a note changed,
    swapped or gone while the dialog was open refuses the whole group; the ledger is written once. Returns the paths."""
    import mapproved, mplatform, mstate
    paths = [Path(x) for x in (paths or [])]
    if not 1 <= len(paths) <= BATCH_MAX:
        raise ValueError(f"a group holds 1 to {BATCH_MAX} notes")
    if bases is not None and (not isinstance(bases, list) or len(bases) != len(paths)):
        raise ValueError("one base per selected note")
    keys = [mapproved.key(p) for p in paths]
    if len(set(keys)) != len(keys):
        raise ValueError("the same note is selected twice")
    view = mapproved.View(cfg, state_dir)
    if view.ledger.status != "ok":
        raise ValueError(f"the approval ledger is {view.ledger.error or 'not created yet'}; nothing approved (`mind doctor`)")
    pairs = []
    for i, p in enumerate(paths):
        if not is_memory_note(cfg, p) or p.is_symlink() or not p.is_file():
            raise ValueError(f"{p.name if mstate.held_name(p) == p.stem else 'a note'} is not a memory note")
        data = mstate.read_bytes(p)  # read once: these bytes are shown, hashed and recorded
        if not view.waiting(p):
            raise ValueError(f"{mstate.held_name(p)} does not wait for approval")
        if bases is not None and not hmac.compare_digest(mapproved.digest(data), str(bases[i])):
            raise NoteChanged(f"{mstate.held_name(p)} changed since the page showed it; reload and look again")
        pairs.append((p, data))
    notes = group_notes(cfg, pairs, view)
    text = group_text(cfg, notes, view, state_dir=state_dir)
    total = len(notes)
    info = {"text": text, "count": total, "paths": [str(x[0]) for x in notes]}
    with _locked(mstate.root(state_dir) / ".approve.lock", timeout=lock_timeout) as got:
        if not got:
            raise Busy("another approval dialog is open")
        if not (confirm(info) if confirm else mac_confirm(info, text, "Approve", title=f"Approve {total} notes",
                                                          timeout=GROUP_TIMEOUT, scroll=True)):
            why = _no_dialog_reason()
            if why == mplatform.WIDE_REASON:  # review round 3: the view measured a line wider than itself
                raise NotGroupable("a note's line is too wide for the group dialog, so nothing was approved; approve "
                                   "these notes one at a time (`mind approve N`, or each note's own Approve on the review "
                                   "page)", "too_wide")  # round 4: the CLI adds "not approved: " itself
            if why:
                raise NeedsUser(f"not approved: no dialog could be shown ({why}); approve these notes one at a time "
                                "with `mind approve N`")
            raise NeedsUser(f"not approved: {_who()} did not click Approve in the {_dialog()}")
        for p, data, kind, key0, n in notes:  # all or nothing: any change while the dialog was open refuses the group
            try:
                now = None if p.is_symlink() or mapproved.key(p) != key0 else mstate.read_bytes(p)
            except OSError:
                now = None
            if now != data:
                raise ValueError(f"{mstate.held_name(p)} changed while the dialog was open; nothing approved "
                                 "(look again first)")
        if not mapproved.approve_many({key0: (mapproved.digest(data), data) for p, data, kind, key0, n in notes},
                                      state_dir):
            raise ValueError("the approval ledger could not be written; nothing approved (`mind doctor`)")
    _record("approve", [{"path": str(p), "sha": mapproved.digest(data), "kind": kind} for p, data, kind, *_ in notes],
            state_dir)
    return [p for p, *_ in notes]


def rebaseline(cfg, confirm=None, state_dir=None):
    """`mind rebaseline` (the owner's own terminal): after a lost or corrupt approval ledger with no usable copy, approve
    every current memory note again after ONE dialog that names how many (`confirm(info)` only for tests). The bytes
    counted before the dialog are the ones recorded; a note changed while it was open refuses the whole step."""
    import mapproved, mstate
    led = mapproved.load(state_dir)
    if led.status in ("ok", "missing", "newer"):
        mapproved.rebaseline({}, state_dir)  # raises the reason
    files = {}
    for f in mind.memory_files(cfg):
        if not f.is_symlink():
            try:
                files[f] = f.read_bytes()
            except OSError:
                continue
    keep, kw = files, {}
    if led.status == "fallback":  # review B6c-3 I: from the good copy; its waiting notes stay waiting
        keep = {f: d for f, d in files.items() if led.notes.get(mapproved.key(f)) == mapproved.digest(d)}
        kw = {"baseline": led.baseline, "forgotten": led.forgotten, "policy": led.policy, "ask": led.ask}
        n, k = len(keep), len(files) - len(keep)
        msg = (f"Rebuild the approval ledger from its copy (approved.json.bak)?\n\nThe ledger is {led.error}. "
               f"{n} approved, {k} stay waiting: notes written or changed outside keepsake since the copy stay waiting; "
               "approve them one by one afterwards (`mind waiting`).")
        title = f"Rebuild ledger {n} approved"
    else:
        n = len(files)
        msg = _rebaseline_text(led, files, state_dir)
        title = f"Rebaseline {n} notes"
    info = {"text": msg, "description": msg, "name": "rebaseline", "count": n}
    with _locked(mstate.root(state_dir) / ".approve.lock") as got:
        if not got:
            raise Busy("another approval dialog is open")
        if not (confirm(info) if confirm else mac_confirm(info, msg, "Approve", title=title)):
            raise NeedsUser(f"not rebaselined: {_who()} did not click Approve in the {_dialog()}{_why()}")
        now = {f for f in mind.memory_files(cfg) if not f.is_symlink()}
        if now != set(files) or any(_read_or_none(f) != data for f, data in files.items()):
            raise ValueError("memory notes changed while the dialog was open; nothing approved (run it again)")
        mapproved.rebaseline({str(f): (mapproved.digest(d), d) for f, d in keep.items()}, state_dir, **kw)
    _record("rebaseline", [{"count": n}], state_dir)
    return n


def _rebaseline_text(led, files, state_dir=None):
    """The no-copy rebaseline dialog: every note changed since the baseline day is named (newest first) as far as one
    dialog holds them, then "+M more"; the text says they will be approved too."""
    import mapproved
    day = mapproved.baseline_marker(state_dir)
    n = len(files)
    try:
        since = time.mktime(time.strptime(str(day)[:10], "%Y-%m-%d"))  # from the start of the baseline day
    except ValueError:
        since = 0  # no date known: every note counts as changed since
    def when(f):  # max(mtime, ctime): os.utime can backdate mtime, not ctime (review B6c-4)
        try:
            st = f.stat()
        except OSError:
            return None
        return max(st.st_mtime, st.st_ctime)
    changed = sorted(((t, f) for t, f in ((when(f), f) for f in files) if t is not None and t >= since), reverse=True)
    head = (f"Approve all {n} current memory notes again?\n\nThe approval ledger is {led.error or led.status} and has no "
            f"usable copy. {len(changed)} note(s) changed since the baseline ({str(day)[:10] if since else 'date unknown'}) "
            "will be approved too, including any Claude wrote by itself. Look at them first (`mind serve`):")
    rows = []
    for k, (mt, f) in enumerate(changed):
        row = f"- {f.stem} ({time.strftime('%Y-%m-%d', time.localtime(mt))})"
        more = len(changed) - k - 1
        if _too_long("\n".join([head] + rows + [row] + ([f"+{more} more"] if more else []))):
            return "\n".join([head] + rows + [f"+{len(changed) - k} more"])
        rows.append(row)
    return "\n".join([head] + rows)


def _read_or_none(f):
    try:
        return f.read_bytes()
    except OSError:
        return None


def waiting_note(cfg, n, state_dir=None):
    """The note `memory approve N` names (mind waiting / the review page number), or ValueError."""
    import mapproved
    for x in mapproved.waiting_list(cfg, state_dir):
        if x["n"] == int(n):
            return Path(x["path"])
    raise ValueError(f"no note #{n} waits for approval (`mind waiting` lists them)")


def prompt_approve(cfg, prompt, confirm=None):
    """UserPromptSubmit: the owner typed 'memory approve 2' (or 'وافق ذاكرة 2'); the Approve dialog still decides."""
    m = APPROVE.match(prompt or "")
    if not m:
        return ""
    n = m.group(1)
    try:
        p = waiting_note(cfg, n)
        approve(cfg, p, confirm=confirm, lock_timeout=HOOK_LOCK_WAIT)
    except Busy:
        return "mind memory: another approval dialog is open; nothing done, try again in a minute"
    except NeedsUser as err:
        return f"mind memory: #{n} not approved ({err})"
    except OSError as err:  # its text names the note's full path: the hook output names only the error's type
        return f"mind memory: #{n} not approved: {type(err).__name__}"
    except (ValueError, SystemExit) as err:
        return f"mind memory: #{n} not approved: {err}"
    import mstate
    return f"mind memory ({_whos()} typed decision): #{n} {mstate.held_name(p)} approved; keepsake uses it again"


# ------------------------------------------------------------------ undoing a change the policy accepted (B26)

def _undo_plan(cfg, led, cid, base, state_dir=None):
    """Every check before the dialog for one change: it exists, it is the note's latest one not undone, the file and
    the ledger still hold its sha (and `base`, the sha the page showed), and, for a changed note, the earlier bytes
    exist (the sha-verified copy store, else the private backup git). Nothing is written."""
    import mapproved, mstate
    c = next((x for x in led.changes if x["id"] == str(cid)), None)
    if c is None:
        raise ValueError("that change is not in the list any more (older than 30 days, or never recorded); reload")
    p = next((f for f in mind.memory_files(cfg) if mapproved.key(f) == c["path"]), Path(c["path"]))  # as cfg names it
    name = mstate.held_name(p)
    if c.get("undone") is not None:
        raise ValueError(f"{name}: that change was already undone")
    latest = [x for x in led.changes if x["path"] == c["path"] and x.get("undone") is None][-1]
    if latest["id"] != c["id"]:
        raise ValueError(f"{name}: undo the newer change first")
    if not is_memory_note(cfg, p) or p.is_symlink() or not p.is_file() or mapproved.key(p) != c["path"]:
        raise ValueError(f"{name} is not a memory note any more; nothing undone")
    try:
        data = mstate.read_bytes(p)
    except OSError:
        data = None
    if data is None or mapproved.digest(data) != c["sha"] or led.notes.get(c["path"]) != c["sha"] or (
            base is not None and not hmac.compare_digest(str(base), c["sha"])):
        raise NoteChanged(f"{name} changed again since; reload and look again (nothing undone)")
    prev = None
    if c["kind"] == "changed":
        prev = mapproved.get_copy(c["prev"], state_dir) or mapproved.previous_bytes(cfg, p, c["prev"])
        if prev is None or mapproved.digest(prev) != c["prev"]:
            raise ValueError(f"{name}: keepsake has no copy of the earlier version, so it cannot go back; nothing undone")
    before = [x for x in led.changes if x["path"] == c["path"] and x["sha"] == c["prev"] and x["ts"] < c["ts"]]
    day = time.strftime("%Y-%m-%d", time.localtime(before[-1]["ts"])) if before else None
    return {"change": c, "path": p, "name": name, "data": data, "prev": prev, "day": day}


def undo_change_text(plans, cfg=None):
    """The Undo dialog: short, one screen. One change, or a group (one dialog lists every name). Review R2 I-1: each
    note is named with its change id, kind, date and project too, so two notes shown as "a note" differ."""
    def ident(x):
        c = x["change"]
        project = _group_project(cfg, x["path"]) if cfg is not None else "?"
        return (f"{c['id']}, {'new note' if c['kind'] == 'new' else 'changed'} "
                f"{time.strftime('%Y-%m-%d', time.localtime(c['ts']))}, project {project}")

    def what(x):
        if x["change"]["kind"] == "new":
            return "This new note is removed."
        return f"It goes back to the version from {x['day']}." if x["day"] else "It goes back to the version you approved."
    tail = ("The current text goes to the trash for 30 days (review page, Memories tab). Future changes to "
            + ("this note" if len(plans) == 1 else "these notes") + " will wait for your OK.")
    if len(plans) == 1:
        x = plans[0]
        head = (f"Undo {x['name']}? " if x["change"]["kind"] == "new" else f"Undo the change to {x['name']}? ")
        return head + what(x) + f"\n({ident(x)})\n\n" + tail
    rows = "\n".join(f"- {x['name']} ({ident(x)}): {what(x)}" for x in plans)
    return f"Undo these {len(plans)} changes?\n\n{rows}\n\n" + tail


def undo_changes(cfg, items, confirm=None, state_dir=None, lock_timeout=None):
    """B26: undo up to BATCH_MAX changes the policy accepted, after ONE short dialog (shown here; `confirm(info)` only
    for tests). items: [(change id, base sha or None)]. All or nothing. Changed note: its current text goes to the
    trash (not `forgotten`: a restore waits for approval) and the earlier version is written back; new note: it goes
    to the trash and leaves memory. Either way its later outside changes wait for the owner (`ask`). Returns the
    paths."""
    import mapproved, mstate
    items = list(items or [])
    if not 1 <= len(items) <= BATCH_MAX:
        raise ValueError(f"undo 1 to {BATCH_MAX} changes at a time")
    led = mapproved.load(state_dir)
    if led.status != "ok" or led.version != mapproved.CURRENT:
        raise ValueError(f"the approval ledger is {led.error or led.status}; nothing undone (`mind doctor`)")
    plans = [_undo_plan(cfg, led, cid, base, state_dir) for cid, base in items]
    if len({x["change"]["path"] for x in plans}) != len(plans):
        raise ValueError("the same note is selected twice; undo one change per note at a time")
    text = undo_change_text(plans, cfg)
    info = {"text": text, "description": text, "name": plans[0]["name"], "count": len(plans),
            "paths": [str(x["path"]) for x in plans]}
    title = "Undo change" if len(plans) == 1 else f"Undo {len(plans)} changes"
    with _locked(mstate.root(state_dir) / ".approve.lock", timeout=lock_timeout) as got:
        if not got:
            raise Busy("another approval dialog is open")
        if not (confirm(info) if confirm else mac_confirm(info, text, "Undo", title=title)):
            raise NeedsUser(f"not undone: {_who()} did not click Undo in the {_dialog()}{_why()}")
        trash = _trash(state_dir)
        made = []

        def cleanup():
            for t in made:
                for ext in (".md", ".json"):
                    try:
                        (trash / f"{t}{ext}").unlink()
                    except OSError:
                        pass

        def before():  # the current text of every note goes to the trash first
            trash.mkdir(parents=True, exist_ok=True)
            try:
                _to_trash()
            except BaseException:
                cleanup()
                raise
            return cleanup

        def _to_trash():
            for x in plans:
                f, text_now = x["path"], x["data"].decode("utf-8", "replace")
                fm = mind.frontmatter_all(text_now)
                tid = f"t-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
                lines = []
                if x["change"]["kind"] == "new":
                    idx = f.parent / "MEMORY.md"
                    hit = _index_line_re(f.name)
                    try:
                        lines = [l.rstrip("\n") for l in idx.read_text(encoding="utf-8").splitlines() if hit.search(l)]
                    except OSError:
                        lines = []
                x["tid"], x["lines"] = tid, lines
                made.append(tid)
                (trash / f"{tid}.md").write_bytes(x["data"])
                _atomic_json(trash / f"{tid}.json", {
                    "path": str(f), "file": f.name, "project": _project_of(cfg, f), "name": _unq(fm.get("name")) or f.stem,
                    "description": _unq(fm.get("description")), "id": tid, "deleted": time.strftime("%Y-%m-%d %H:%M"),
                    "deleted_ts": time.time(), "memory_lines": lines, "muted": False, "undone_change": x["change"]["id"]})

        def after():  # the files go back (the ledger already says so: a failure here leaves the note waiting)
            for x in plans:
                f = x["path"]
                if x["change"]["kind"] == "changed":
                    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=f".{f.name}.", suffix=".tmp")
                    try:
                        with os.fdopen(fd, "wb") as fh:
                            fh.write(x["prev"]); fh.flush(); os.fsync(fh.fileno())
                        os.replace(tmp, f)
                    except BaseException:
                        Path(tmp).unlink(missing_ok=True)
                        raise
                else:
                    f.unlink()
                    if x["lines"]:
                        hit = _index_line_re(f.name)
                        _edit_index(f.parent / "MEMORY.md", lambda prev, hit=hit: "".join(
                            l for l in (prev or "").splitlines(keepends=True) if not hit.search(l)), state_dir)
                    if str(f) in mstate.muted(state_dir):
                        mstate.update_muted(remove=[f], state_dir=state_dir)
        with _locked(trash / ".lock"):
            done = mapproved.undo_record([(x["change"]["id"], x["path"]) for x in plans], state_dir, before, after)
    try:  # recall reads the index: the undone text leaves it now, not at the next `mind index`
        import mindex
        db = mindex.default_db(cfg)
        try:
            if mversion.index_writable(db):
                mindex.update(cfg, db)
        finally:
            db.close()
    except Exception as err:
        mstate.log_error("undo reindex", err, state_dir)
    _record("undo-change", [{"path": str(x["path"]), "change": x["change"]["id"], "kind": x["change"]["kind"],
                             "sha": x["change"]["sha"], "prev": x["change"]["prev"]} for x in plans], state_dir)
    return [x["path"] for x in plans]


def undo_change(cfg, change_id, confirm=None, base=None, state_dir=None, lock_timeout=None):
    """One change (the plan's signature): see undo_changes."""
    return undo_changes(cfg, [(change_id, base)], confirm=confirm, state_dir=state_dir, lock_timeout=lock_timeout)[0]


# ------------------------------------------------------------------ the approval setting (B26)

class InClaudeCode(PermissionError):
    """A command that is the owner's own choice was run as a Claude Code tool."""


class LedgerBroken(ValueError):
    """The approval ledger cannot be read as a current, good one, or could not be written; nothing changed."""


class PolicyChanged(ValueError):
    """set_approval's `expect` (the policy the caller showed) is not the policy under the lock; nothing changed."""


def set_approval(cfg, wait_for, confirm=None, state_dir=None, lock_timeout=None, expect=None):
    """`mind approval rules|everything|--wait T,...` (B26): which note types wait for the owner. The owner's own terminal
    only (refused inside Claude Code; the guard denies it from tools too); a change that makes FEWER types wait shows a
    short dialog first (`confirm(info)` only for tests; the keepsake app passes its own gate). Rules (feedback, user)
    always wait. Returns (before, after). LedgerBroken (a ValueError) when the ledger is not usable; Busy when another
    approval dialog holds the lock past `lock_timeout` (None: wait). `expect` (the keepsake app): the types the caller
    showed as waiting now; when the policy under the lock is another one, PolicyChanged and nothing is written, so a
    confirmation is never spent on a change the person did not see. Every answer comes from the read under the lock."""
    import mapproved, mstate
    if mind._in_claude_code():
        raise InClaudeCode("refused: `mind approval` is your own choice, so it runs only in your own terminal, not from "
                           "Claude Code. Nothing changed.")
    want = {str(t).strip() for t in wait_for if str(t).strip()}
    bad = sorted(want - set(mapproved.TYPES))
    if bad:
        raise ValueError(f"unknown note type(s): {', '.join(bad)} (types: {', '.join(mapproved.TYPES)})")
    want |= set(mapproved.RULE_TYPES)  # rules always wait
    led = mapproved.load(state_dir)
    if led.status != "ok" or led.version != mapproved.CURRENT:
        raise LedgerBroken(f"the approval ledger is {led.error or led.status}; nothing changed (`mind doctor`)")
    after = [t for t in mapproved.ORDER if t in want]
    with _locked(mstate.root(state_dir) / ".approve.lock", timeout=lock_timeout) as got:
        if not got:
            raise Busy("another approval dialog is open")
        led = mapproved.load(state_dir)  # again, under the lock: another change may have finished while we waited
        if led.status != "ok" or led.version != mapproved.CURRENT:
            raise LedgerBroken(f"the approval ledger is {led.error or led.status}; nothing changed (`mind doctor`)")
        before = led.wait_for()
        if expect is not None and before != set(expect) | set(mapproved.RULE_TYPES):
            raise PolicyChanged("the approval setting changed since it was shown (now: "
                                f"{mapproved.policy_name(before)}); nothing changed, look again")
        if set(after) == before:
            return sorted(before), after
        if not set(after) >= before:  # fewer types wait: the owner confirms in a dialog
            freed = ", ".join(t for t in mapproved.ORDER if t in before and t not in after)
            text = (f"Let fewer notes wait for your OK?\n\nNow: {mapproved.policy_name(before)}.\nAfter: "
                    f"{mapproved.policy_name(after)}.\n\n{freed} notes that Claude writes will go live without asking. "
                    "They are listed in `mind changes`, where you can undo each one.")
            info = {"text": text, "description": text, "name": "approval", "before": sorted(before), "after": after}
            if not (confirm(info) if confirm else mac_confirm(info, text, "Change", title="Approval setting")):
                raise NeedsUser(f"not changed: {_who()} did not click Change in the {_dialog()}{_why()}")
        if not mapproved.set_policy(after, by="owner", state_dir=state_dir):
            raise LedgerBroken("the approval ledger could not be written; nothing changed (`mind doctor`)")
    _record("approval", [{"before": sorted(before), "after": after}], state_dir)
    return sorted(before), after


# ------------------------------------------------------------------ forgetting (human-only delete, 30-day undo)

TRASH_DAYS = 30
TRASH_ID = re.compile(r"t-\d{8}-\d{6}-[0-9a-f]{4}")


def _edit_index(idx, fn, state_dir=None):
    """Read-modify-write one MEMORY.md under a machine-wide lock, replaced atomically (temp file + os.replace).
    fn(text or None) returns the new text, or None to leave the file alone."""
    import mstate
    with _locked(mstate.root(state_dir) / "memory-md.lock"):
        prev = idx.read_text(encoding="utf-8") if idx.exists() else None
        new = fn(prev)
        if new is not None and new != prev:
            mind._atomic_write(idx, new)


def _trash(state_dir=None):
    import mstate
    return mstate.root(state_dir) / "trash"


def _index_line_re(name):
    """A MEMORY.md entry FOR this file: a list item whose first link targets exactly it (not a line that only
    mentions it further on, and not another file whose name ends the same)."""
    return re.compile(r"^\s*[-*+]\s+\[[^\]]*\]\((?:\./)?" + re.escape(name) + r"\)")


def forget(cfg, name, confirm=None, db=None, state_dir=None):
    """Delete one memory note after the user clicks Delete in a Mac dialog (shown here, not by the caller; `confirm`
    exists only so tests can stub it). The note goes to state/trash/ for 30 days (`restore` undoes it); its
    MEMORY.md line, index rows and mute entry are removed. Returns the trash entry."""
    f = _note_path(cfg, name)
    st = f.stat()
    text = f.read_text(errors="replace", encoding="utf-8")
    fm = mind.frontmatter_all(text)
    info = {"path": str(f), "file": f.name, "project": _project_of(cfg, f), "name": fm.get("name", f.stem).strip("'\""),
            "description": fm.get("description", "").strip("'\"")}
    if not (confirm(info) if confirm else mac_confirm(info, forget_message(info), "Delete")):
        raise NeedsUser(f"{f.name} not deleted: {_who()} did not click Delete in the {_dialog()}{_why()}")
    return _trash_note(cfg, f, text, info, db, state_dir, expect=(st.st_mtime_ns, st.st_size))


def forget_message(info):
    """The text of forget's Delete dialog for its `info` (also shown by `mind app delete` with keepsake's own dialog)."""
    return (f"Delete this memory note? (undo for {TRASH_DAYS} days)\n\n{_drawn(_one_line(info['name'], 120))}\n"
            f"project: {info['project']}\nfile: {info['file']}\n{_drawn(_one_line(info['description'], MAX_CLAIM))}")


def _note_path(cfg, name):
    """A Path must already be a memory note (the review page resolves its own ids); a name goes through find_note."""
    if isinstance(name, Path):
        if not is_memory_note(cfg, name) or not name.exists():
            raise SystemExit(f"{name} is not a memory note")
        return name
    f = mind.find_note(cfg, name)  # ambiguous names raise
    if not f:
        raise SystemExit(f"no memory note named '{name}'")
    return f


def is_memory_note(cfg, p):
    """True only for <cfg.projects>/<dir>/memory/<note>.md or <autoMemoryDirectory>/<note>.md (never MEMORY.md,
    never a path that climbs out)."""
    p = Path(p)
    if not p.is_absolute() or ".." in p.parts or p.suffix != ".md" or p.name == "MEMORY.md":
        return False
    if getattr(cfg, "auto_memory", None) and p.parent == Path(cfg.auto_memory):
        return True
    return p.parent.name == "memory" and p.parent.parent.parent == cfg.projects


def _trash_note(cfg, f, text, info, db=None, state_dir=None, expect=None):
    """The part of forget after the dialog (also used by the review page's undo, which shows its own dialog).
    `expect` (mtime_ns, size) from before the dialog: a note changed since is not deleted. Order: trash copy, index
    rows, then the file, so recall never points at a missing note and a failure leaves the note where it was."""
    import mstate, mindex
    trash = _trash(state_dir)
    with _locked(trash / ".lock"):
        if expect is not None:
            try:
                st = f.stat()
                same = (st.st_mtime_ns, st.st_size) == tuple(expect) and f.read_text(errors="replace", encoding="utf-8") == text
            except OSError:
                same = False
            if not same:
                raise SystemExit(f"{f.name} changed while the dialog was open; not deleted (look again first)")
        tid = f"t-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
        idx = f.parent / "MEMORY.md"
        lines = idx.read_text(encoding="utf-8").splitlines(keepends=True) if idx.exists() else []
        hit = _index_line_re(f.name)
        removed = [l.rstrip("\n") for l in lines if hit.search(l)]
        was_muted = str(f) in mstate.muted(state_dir)
        import mapproved
        copies = (trash / f"{tid}.md", trash / f"{tid}.json")
        try:
            copies[0].write_bytes(text.encode("utf-8"))
            _atomic_json(copies[1], {**info, "id": tid, "deleted": time.strftime("%Y-%m-%d %H:%M"),
                                     "deleted_ts": time.time(), "memory_lines": removed, "muted": was_muted})
            db = db or mindex.default_db(cfg)
            if mversion.index_writable(db):  # a newer index is never written; `mind index` reconciles after an upgrade
                with db:
                    for tbl in ("docs", "fts", "vec", "gate"):
                        db.execute(f"DELETE FROM {tbl} WHERE path=?", (str(f),))
        except BaseException:
            for c in copies:
                try:
                    c.unlink()
                except OSError:
                    pass
            raise
        f.unlink()
        try:
            mapproved.drop(f, state_dir, trash_id=tid, data=text.encode("utf-8"))  # out of the ledger; restorable
        except Exception as err:
            mstate.log_error("approval drop", err, state_dir)
        if removed:
            _edit_index(idx, lambda prev: "".join(l for l in (prev or "").splitlines(keepends=True) if not hit.search(l)),
                        state_dir)
        if was_muted:
            mstate.update_muted(remove=[f], state_dir=state_dir)
    return {**info, "id": tid, "memory_lines": removed, "muted": was_muted}


def list_trash(cfg=None, state_dir=None):
    """Forgotten notes that can still be restored, newest first: [{id, path, name, description, deleted, deleted_ts,
    memory_lines, muted}]."""
    out = []
    for sp in _trash(state_dir).glob("t-*.json"):
        try:
            side = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(side, dict) and TRASH_ID.fullmatch(str(side.get("id", ""))) and (sp.with_suffix(".md")).exists():
            out.append(side)
    return sorted(out, key=lambda x: x.get("deleted_ts", 0), reverse=True)


def _project_of(cfg, p):
    """The project a memory note belongs to, as the review page names it ('global' for the home memory)."""
    p = Path(p)
    if p.parent == cfg.global_memory:
        return mind.shared_project(cfg, p) or "global"  # B21: metadata.project in a shared autoMemoryDirectory
    return mind.project_name(p.parent.parent.name, cfg.home_slug, cfg.roots)


def _read_trash(trash, trash_id):
    sp, body = trash / f"{trash_id}.json", trash / f"{trash_id}.md"
    try:
        side, text = json.loads(sp.read_text(encoding="utf-8")), body.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise SystemExit(f"nothing in the trash with id {trash_id}")
    if not isinstance(side, dict):
        raise SystemExit(f"nothing in the trash with id {trash_id}")
    return sp, body, side, text


def restore(cfg, trash_id, confirm=None, state_dir=None):
    """Undo a forget after the user clicks Restore in a Mac dialog (shown here, not by the caller; `confirm(info)` exists
    only so tests can stub it): the note, its MEMORY.md line and its mute come back. Never overwrites a file; refuses
    when the trash entry changed while the dialog was open. Returns the path."""
    import mstate
    if not TRASH_ID.fullmatch(str(trash_id)):
        raise SystemExit(f"bad trash id '{trash_id}'")
    trash = _trash(state_dir)
    _, _, side, text = _read_trash(trash, trash_id)
    p = Path(str(side.get("path", "")))
    if not is_memory_note(cfg, p):
        raise SystemExit(f"{p} is not a memory note path; not restored")
    if p.exists():
        raise SystemExit(f"{p} exists again; not overwritten (rename it first)")
    lines = [str(l) for l in side.get("memory_lines") or []]
    info = {"path": str(p), "file": p.name, "project": _project_of(cfg, p), "name": _unq(side.get("name")) or p.stem,
            "description": _unq(side.get("description")), "memory_lines": lines}
    msg = (f"Restore this memory note?\n\n{_drawn(_one_line(info['name'], 120))}\nproject: {info['project']}\nfile: {p.name}\n"
           f"{_drawn(_one_line(info['description'], MAX_CLAIM))}"
           + ("\n\nMEMORY.md line(s) put back:\n" + "\n".join(_visible(l) for l in lines) if lines else ""))
    if _too_long(msg):
        raise DialogTooLong(f"this note's MEMORY.md lines are too long to show in full in one {_dialog()} ({_size(msg)}); "
                            "not restored", "restore")
    if not (confirm(info) if confirm else mac_confirm(info, msg, "Restore")):
        raise NeedsUser(f"{p.name} not restored: {_who()} did not click Restore in the {_dialog()}{_why()}")
    with _locked(trash / ".lock"):
        sp, body, side2, text2 = _read_trash(trash, trash_id)
        if (side2, text2) != (side, text):
            raise SystemExit(f"trash entry {trash_id} changed while the dialog was open; not restored")
        if p.exists():
            raise SystemExit(f"{p} exists again; not overwritten (rename it first)")
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "x", encoding="utf-8", newline="") as fh:
            fh.write(text)
        try:  # approved again only if these are exactly the approved bytes forgotten under this id (never the sidecar)
            import mapproved
            mapproved.restored(p, trash_id, text.encode("utf-8"), state_dir)  # keepsake's own bytes (M4)
        except Exception as err:
            mstate.log_error("approval restore", err, state_dir)
        def put_back(prev):
            prev = prev or "# Memory\n"
            if not lines or any(_index_line_re(p.name).search(l) for l in prev.splitlines()):
                return None
            return prev.rstrip("\n") + "\n" + "\n".join(lines) + "\n"
        _edit_index(p.parent / "MEMORY.md", put_back, state_dir)
        if side.get("muted"):
            mstate.update_muted(add=[p], state_dir=state_dir)
        sp.unlink(); body.unlink()
    return p


def _unq(s):
    return str(s or "").strip().strip("'\"")


def purge_trash(state_dir=None, days=TRASH_DAYS, now=None):
    """Drop trash entries older than `days` (run by `mind index` and `mind sync`). Returns how many."""
    cutoff, n = (now or time.time()) - days * 86400, 0
    for sp in list(_trash(state_dir).glob("t-*.json")) + list(_trash(state_dir).glob("e-*.json")):
        try:
            ts = float(json.loads(sp.read_text(encoding="utf-8")).get("deleted_ts", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if ts < cutoff:
            for f in (sp, sp.with_suffix(".md")):
                try:
                    f.unlink()
                except OSError:
                    pass
            n += 1
    return n


# ------------------------------------------------------------------ review page: batch decisions, undo, edit

BATCH_MAX = 10
UNDO_DAYS = 30
DECISION_ID = re.compile(r"d-[0-9a-f]{12}")
_BATCH_TEXT = {"save": ("Save {n} memory candidate(s) to Claude's memory?", "Save"),
               "reject": ("Reject {n} memory candidate(s)? (undo on the review page for 30 days)", "Reject"),
               "undo": ("Undo this memory decision ({n} item(s))?", "Undo")}


def batch_text(items, verb, names=None):
    """The text of ONE dialog for a whole batch (at most 10): every claim in full, exactly as it will be saved, with
    the target note of an UPDATE/SUPERSEDE/NOOP. Raises DialogTooLong rather than cutting anything."""
    if verb not in _BATCH_TEXT:
        raise ValueError(f"unknown dialog verb {verb!r}")
    if not items or len(items) > BATCH_MAX:
        raise ValueError(f"a batch holds 1 to {BATCH_MAX} items")
    head = _BATCH_TEXT[verb][0]
    names = list(names) if names is not None else [None] * len(items)
    text = head.format(n=len(items)) + "\n\n" + "\n\n".join(f"{k}. {_item_row(i, n)}" for k, (i, n) in
                                                                enumerate(zip(items, names), 1))
    if _too_long(text):
        if verb == "undo":
            raise DialogTooLong(f"this decision is too long to show in full in one {_dialog()} ({_size(text)}); "
                                "nothing undone. Forget its notes one by one on the memories tab instead", "undo")
        raise DialogTooLong(f"the {len(items)} selected claims are too long to show in full in one {_dialog()} "
                            f"({_size(text)}); select fewer candidates", "batch")
    return text


_UNDO_LABEL = {"add": "remove the saved note", "update": "remove the History line", "verify": "restore the verified date",
               "reject": "back to the inbox"}


def _undo_shown(records):
    """(rows, note names) of an undo dialog for recorded decision items."""
    rows = [{"id": x.get("cid", ""), "op": _UNDO_LABEL.get(x.get("kind"), "?"), "claim": x.get("claim", "")} for x in records]
    names = [Path(str(x["path"])).stem if x.get("path") and x.get("kind") != "reject" else "" for x in records]
    return rows, names


def _reserve_undo(cfg, items):
    """Refuse a save batch whose later undo dialog would not fit, so anything savable stays undoable."""
    recs = []
    for i in items:
        t = i.get("target")
        if i["op"] in ("UPDATE", "SUPERSEDE", "NOOP") and t and Path(t).exists():
            kind, path = ("verify" if i["op"] == "NOOP" else "update"), t
        else:
            typ = i["type"] if i["type"] in TYPES else "project"
            kind, path = "add", str(_memory_dir(cfg, i.get("scope"), i.get("session_dir")) / f"{typ}_{_slug(_one_line(i['claim']))}_99.md")
        recs.append({"cid": i["id"], "claim": i["claim"], "kind": kind, "path": path})
    try:
        rows, names = _undo_shown(recs)
        batch_text(rows, "undo", names)
    except DialogTooLong as err:
        raise DialogTooLong(f"the {len(items)} selected claims would be too long to undo in one {_dialog()} later; "
                            "select fewer candidates", "batch") from err


def mac_confirm_batch(items, verb, names=None):
    """ONE macOS dialog for a whole batch, listing every claim in full exactly as it will be saved."""
    return mac_confirm(None, batch_text(items, verb, names), _BATCH_TEXT[verb][1])


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


EDIT_WINDOW = 60  # characters shown on each side of a changed span


_ARABIC_MARKS = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
LINE_SEPS = "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"  # line breaks other than \n (str.splitlines splits on them)


def _hidden(c):
    import unicodedata
    cat = unicodedata.category(c)
    return cat in ("Cc", "Cf", "Zl", "Zp") or (cat in ("Mn", "Me") and not _ARABIC_MARKS.match(c))


def _drawn(s):
    """A one-line value in a forget/restore dialog: hidden characters drawn (so the dialog never refuses to show
    a note's own name), plain text unchanged, empty stays empty."""
    return _visible(s) if s else ""


# B24 review round 1: letters that draw as nothing (fillers, braille blank) and spaces other than U+0020
_BLANK_LETTERS = frozenset("\u115f\u1160\u17b4\u17b5\u2800\u3164\uffa0")


def _script(c):
    """The script a letter or mark belongs to, as the first word of its Unicode name ("ARABIC", "DEVANAGARI", ...)."""
    import unicodedata
    return unicodedata.name(c, "").split(" ", 1)[0] or None


def _visible(s, force=()):
    """A line as the dialog shows it, with nothing invisible: tabs, control/format characters, other line breaks,
    combining marks and variation selectors, private-use and unassigned code points, letters that draw as nothing,
    spaces other than U+0020 and trailing spaces are drawn; a mark (Mn, Mc) stays only right after a letter of its own script (B24 review round 2: Arabic
    vowels, Hebrew points, Indic vowel signs and viramas), two at most; an empty line says so. The characters at the
    positions in `force` are drawn as code points too (_pair: look-alikes inside a changed span)."""
    import unicodedata
    out, base, marks = [], None, 0
    for i, c in enumerate(s):
        cat = unicodedata.category(c)
        if i in force:
            out.append(f"<U+{ord(c):04X}>"); base = None
            continue
        if cat in ("Mn", "Mc") and base and marks < 2 and _script(c) == base:
            out.append(c); marks += 1
            continue
        if c == "\t":
            out.append("⇥")
        elif _hidden(c) or cat in ("Mn", "Me", "Mc", "Co", "Cn") or c in _BLANK_LETTERS or (cat == "Zs" and c != " "):
            out.append(f"<U+{ord(c):04X}>")
        else:
            out.append(c)
        base, marks = (_script(c) if cat.startswith("L") else None), 0
    out = "".join(out)
    body = out.rstrip(" ")
    out = body + "·" * (len(out) - len(body))
    return out or "(empty line)"


def _window(line, a, b):
    """line[a:b] with EDIT_WINDOW characters of context on each side, '…' where the line goes on."""
    lo, hi = max(0, a - EDIT_WINDOW), min(len(line), b + EDIT_WINDOW)
    return ("…" if lo else "") + line[lo:hi] + ("…" if hi < len(line) else "")


# Latin look-alikes (Cyrillic, Greek, others) for _pair's homoglyph check; NFKC folds the fullwidth and compatibility ones
_LOOKALIKE = str.maketrans("аеорсухіјѕԁһӏοαρνιτκυχвмнтլօɡɑıǀᴏϲԛԝβεηζѵϳ", "aeopcyxijsdhloapvitkuxbmhtlogailocqwbenzvj")
# round 4: kana, kanji and the iteration and prolonged-sound marks belong together in one Japanese word
_CJK_SCRIPTS = frozenset({"CJK", "HIRAGANA", "KATAKANA", "KATAKANA-HIRAGANA", "IDEOGRAPHIC", "HALFWIDTH", "MODIFIER"})


def _script_group(c):
    x = _script(c)
    return "CJK" if x in _CJK_SCRIPTS else x


def _lookalike_at(v, i):
    """B24 review rounds 3-4: v[i] could pass for another letter: a compatibility character (NFKC changes it), a letter
    the look-alike table maps (capitals too, through casefold), a letter without an ASCII base in a word that is
    otherwise ASCII (Ɩogin, stopǃ), or a letter in a word that mixes scripts (kana and kanji count as one)."""
    import unicodedata
    c = v[i]
    if unicodedata.normalize("NFKC", c) != c:
        return True
    b = "".join(x for x in unicodedata.normalize("NFKD", c.casefold()) if not unicodedata.combining(x))
    if b.translate(_LOOKALIKE) != b:
        return True
    if not unicodedata.category(c).startswith("L"):
        return False
    word = lambda x: unicodedata.category(x)[0] in "LM"
    lo, hi = i, i + 1
    while lo > 0 and word(v[lo - 1]):
        lo -= 1
    while hi < len(v) and word(v[hi]):
        hi += 1
    if not c.isascii() and not _ascii_base(c) and all(x.isascii() for j, x in enumerate(v[lo:hi], lo) if j != i):
        return True
    return len({_script_group(x) for x in v[lo:hi] if unicodedata.category(x).startswith("L")}) > 1


def _skeleton(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", s).casefold())
    return "".join(c for c in s if not unicodedata.combining(c)).translate(_LOOKALIKE)


def _pair(x, y):
    """The changed span of two versions of one line, each shown as a window around it, never the same twice. A change
    that only swaps look-alike letters (Cyrillic 'а' for Latin 'a') shows the changed span as code points; in any other
    change, a look-alike or compatibility character inside the changed span is drawn as a code point (review round 2)."""
    k = len(os.path.commonprefix([x, y]))
    q = len(os.path.commonprefix([x[k:][::-1], y[k:][::-1]]))
    xa, ya = _window(x, k, len(x) - q), _window(y, k, len(y) - q)
    if " ".join(xa.split()) == " ".join(ya.split()):  # a whitespace-only change: draw every space
        xa, ya = xa.replace(" ", "·"), ya.replace(" ", "·")
    elif xa != ya and _skeleton(xa) == _skeleton(ya):  # the windows would look the same: draw the changed code points
        def points(v):
            lo, hi = max(0, k - EDIT_WINDOW), min(len(v), len(v) - q + EDIT_WINDOW)
            return (("…" if lo else "") + _drawn(v[lo:k]) + "".join(f"<U+{ord(c):04X}>" for c in v[k:len(v) - q])
                    + _drawn(v[len(v) - q:hi]) + ("…" if hi < len(v) else ""))
        return points(x), points(y)

    def marked(v, w):
        off = (1 if k > EDIT_WINDOW else 0) - max(0, k - EDIT_WINDOW)  # where v[i] sits in its window w ('…' first)
        return _visible(w, {i + off for i in range(k, len(v) - q) if _lookalike_at(v, i)})
    return marked(x, xa), marked(y, ya)


def edit_diff(old, new, limit=DIALOG_MAX - 120, lines=DIALOG_LINES - 3):
    """Every changed line of an edit, for the dialog: '@ line N' then '- old' / '+ new' (changed lines as a window
    around the change). Raises DialogTooLong when the whole change does not fit; it is never cut. `limit`/`lines`:
    the room in the dialog (the edit dialog by default; the group approval passes the scrolling dialog's)."""
    a, b = old.split("\n"), new.split("\n")  # only \n breaks a line; any other separator is drawn inside it
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        out.append(f"@ line {i1 + 1}")
        n = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        pairs = [_pair(a[i1 + k], b[j1 + k]) for k in range(n)]
        out += [f"- {x}" for x, _ in pairs] + [f"- {_visible(l)}" for l in a[i1 + n:i2]]
        out += [f"+ {y}" for _, y in pairs] + [f"+ {_visible(l)}" for l in b[j1 + n:j2]]
    diff = "\n".join(out)
    if len(diff) > limit or _lines(diff) > lines:  # by default 3 lines for the dialog's heading
        raise DialogTooLong(f"this edit is too large to show in full in one {_dialog()} ({_size(diff)}); "
                            "make a smaller edit and save the rest separately", "edit")
    return diff


def _verified(path):
    try:
        import mstate  # B19: a FIFO is unreadable (None), never waited on
        return mind.frontmatter_all(mstate.read_text(path, encoding="utf-8", errors="replace")).get("metadata.verified") or None
    except OSError:
        return None


def _decisions_file(state_dir=None):
    import mstate
    return mstate.root(state_dir) / "decisions.jsonl"


def _kept_message(x):
    """The user's source message of a decided candidate, kept in its decision record (30-day undo window) so an undone
    candidate can be shown with its paragraph and saved again; candidates with a secret-looking line never get here."""
    return {k: x[k] for k in ("message", "message_full") if k in x}


_VIA = threading.local()


@contextmanager
def recorded_via(method):
    """B27: inside it, every decision record _record writes (in this thread) carries "via": method, the gate the
    keepsake app used (biometric, password, keepsake_dialog, in_app). Outside it, records have no "via"."""
    prev = getattr(_VIA, "method", None)
    _VIA.method = str(method)
    try:
        yield
    finally:
        _VIA.method = prev


def _record(what, items, state_dir=None, of=None):
    """Append one decision made on the review page to state/decisions.jsonl: claims, paths and, for undo, the
    candidate's source message (see _kept_message). No other prompt text. Inside recorded_via: also "via"."""
    import mstate
    did = "d-" + os.urandom(6).hex()
    rec = {"id": did, "what": what, "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "ts_epoch": time.time(), "items": items}
    if of:
        rec["of"] = of
    via = getattr(_VIA, "method", None)
    if via is not None:
        rec["via"] = via
    f = _decisions_file(state_dir)
    with _locked(f.with_name(".decisions.lock")):
        mstate._append(f, json.dumps(rec, ensure_ascii=False))
        _prune_messages(f)
    return did


def _prune_messages(f, now=None):
    """Drop kept source messages from decision records older than the undo window, in decisions.jsonl and its
    rotated .1 (atomic rewrite; callers hold the decisions lock). The rest of each record stays."""
    cutoff = (now or time.time()) - UNDO_DAYS * 86400
    for path in (f, f.with_name(f.name + ".1")):
        try:
            import mstate
            lines = mstate.read_text(path, encoding="utf-8", errors="replace").splitlines()  # B19: never a FIFO
        except OSError:
            continue
        out, changed = [], False
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                out.append(line); continue
            hit = False
            if not isinstance(r, dict):
                out.append(line); continue
            ts = _epoch(r)
            if ts is None:
                ts = 0.0  # a bad, infinite or future time can never keep a message alive
            if isinstance(r.get("items"), list) and ts < cutoff:
                for x in r["items"]:
                    if isinstance(x, dict) and ("message" in x or "message_full" in x):
                        x.pop("message", None); x.pop("message_full", None); hit = True
            out.append(json.dumps(r, ensure_ascii=False) if hit else line)
            changed = changed or hit
        if changed:
            mind._atomic_write(path, "\n".join(out) + "\n")


def prune_decision_messages(state_dir=None):
    f = _decisions_file(state_dir)
    with _locked(f.with_name(".decisions.lock")):
        _prune_messages(f)


def decisions(state_dir=None, days=UNDO_DAYS):
    """Review-page decisions of the last `days`, newest first, each with `undone` and `undoable` (save/reject,
    not undone yet, younger than 30 days)."""
    f = _decisions_file(state_dir)
    recs = []
    for name in (f.name + ".1", f.name):
        try:
            import mstate
            lines = mstate.read_text(f.parent / name, encoding="utf-8", errors="replace").splitlines()  # B19
        except OSError:
            continue
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and DECISION_ID.fullmatch(str(r.get("id", ""))) and isinstance(r.get("items"), list):
                recs.append(r)
    undone = {r.get("of") for r in recs if r.get("what") == "undo"}
    now = time.time()
    out = []
    for r in reversed(recs):
        ts = _epoch(r)
        if ts is None:
            continue  # a record with a bad, infinite or future time is skipped
        if ts < now - days * 86400:
            continue
        out.append({**r, "undone": r["id"] in undone,
                    "undoable": r.get("what") in ("accept", "reject") and r["id"] not in undone and ts >= now - UNDO_DAYS * 86400})
    return out


def _batch_ids(ids):
    ids = list(dict.fromkeys(str(i) for i in (ids or [])))
    if not ids:
        raise ValueError("nothing selected")
    if len(ids) > BATCH_MAX:
        raise ValueError(f"at most {BATCH_MAX} candidates at a time")
    if not all(re.fullmatch(r"\d{1,6}", i) for i in ids):
        raise ValueError("bad candidate id")
    return ids


def clean_claim(text):
    """The user's edit of a claim: one line, at most 300 characters, no secret, no injected-instruction phrase."""
    if not isinstance(text, str):
        raise ValueError("an edited claim must be text")
    t = _one_line(text, MAX_CLAIM + 1)
    if not t:
        raise ValueError("an edited claim cannot be empty")
    if len(t) > MAX_CLAIM:
        raise ValueError(f"an edited claim must be at most {MAX_CLAIM} characters")
    if format_controls(t):
        raise ValueError("the edited claim contains invisible bidi/format or control characters")
    if mind.secret_kind(t):
        raise ValueError(f"the edited claim contains a secret-looking value (secrets go in {_secret_store()})")
    if mind.INJECTION.search(t):
        raise ValueError("the edited claim contains an injected-instruction phrase")
    return t


def _inbox_update(inbox, cid, drop=(), **fields):
    with _locked(inbox.lock):
        items = inbox.all()
        for i in items:
            if i["id"] == str(cid):
                i.update(fields)
                for k in drop:
                    i.pop(k, None)
        inbox._save(items)


def _pending_items(cfg, inbox, ids):
    out = []
    for cid in ids:
        item = inbox.get(cid)
        if not item or item["status"] != "pending":
            raise NotPending(f"no pending candidate #{cid}")
        out.append(item)
    return out


def accept_batch(cfg, inbox, ids, edits=None, confirm=None, state_dir=None):
    """Save up to 10 candidates after ONE Mac dialog (shown here; `confirm(items, verb)` exists only so tests can
    stub it). `edits` {id: claim} replaces a claim before the dialog: the edited text is what the dialog shows and
    what is saved; the original stays in the item as `claim_original`. Recorded for a 30-day undo."""
    ids = _batch_ids(ids)
    edits = {str(k): v for k, v in (edits or {}).items()}
    if set(edits) - set(ids):
        raise ValueError("an edit names a candidate that is not selected")
    clean = {k: clean_claim(v) for k, v in edits.items()}
    with _locked(inbox.path.with_name(inbox.path.name + ".accept.lock")):
        inbox.check_writable()
        items = []
        for item in _pending_items(cfg, inbox, ids):
            cid = item["id"]
            has_target = item["op"] in ("UPDATE", "SUPERSEDE", "NOOP") and item.get("target") and Path(item["target"]).exists()
            if item.get("scope") == UNKNOWN and not has_target:
                raise ScopeUnknown(f"#{cid} has no known scope (guess: '{item.get('scope_guess', '')}'); pick a project first")
            if cid in clean and clean[cid] != item["claim"]:
                item = {**item, "claim": clean[cid], "claim_original": item.get("claim_original", item["claim"])}
            items.append(_with_paragraph(item))
        batch_text(items, "save")
        _reserve_undo(cfg, items)
        if not (confirm or mac_confirm_batch)(items, "save"):
            raise NeedsUser(f"not saved: {_who()} did not click Save in the {_dialog()}{_why()}")
        saved, rec, skipped = [], [], []
        try:
            for item in items:
                if not _still_pending(inbox, item["id"]):
                    skipped.append(item["id"]); continue
                if "claim_original" in item:
                    _inbox_update(inbox, item["id"], claim=item["claim"], claim_original=item["claim_original"])
                done = {}
                path = _apply(cfg, inbox, item["id"], item, done)
                saved.append({"id": item["id"], "path": str(path)})
                rec.append({"cid": item["id"], "claim": item["claim"], "op": item["op"], "path": str(path), **done,
                            **_kept_message(item)})
        finally:
            did = _record("accept", rec, state_dir) if rec else None
    return {"decision": did, "saved": saved, "skipped": skipped}


def reject_batch(cfg, inbox, ids, confirm=None, state_dir=None):
    """Reject up to 10 candidates after ONE Mac dialog (shown here). Recorded for a 30-day undo."""
    ids = _batch_ids(ids)
    with _locked(inbox.path.with_name(inbox.path.name + ".accept.lock")):
        inbox.check_writable()
        items = _pending_items(cfg, inbox, ids)
        batch_text(items, "reject")
        if not (confirm or mac_confirm_batch)(items, "reject"):
            raise NeedsUser(f"not rejected: {_who()} did not click Reject in the {_dialog()}{_why()}")
        skipped = [i["id"] for i in items if not _still_pending(inbox, i["id"])]
        items = [i for i in items if i["id"] not in skipped]
        for i in items:
            inbox.set_status(i["id"], "rejected")
        did = _record("reject", [{"cid": i["id"], "claim": i["claim"], "op": i["op"], "kind": "reject", **_kept_message(i)}
                                 for i in items],
                      state_dir) if items else None
    if getattr(cfg, "vault", None):
        render(cfg, inbox)
    return {"decision": did, "rejected": [i["id"] for i in items], "skipped": skipped}


def _remove_history_line(path, line, header_added):
    """Remove exactly the History line a save appended (the last copy of it); drop the header if we added it and
    nothing else is under it. Everything else in the note stays as it is now."""
    text, st = mind._read_strict(path)  # one read (review B6c-1 M4)
    if text is None:
        return False
    old = text.encode("utf-8")
    k = text.rfind(line + "\n")
    if k < 0 and text.endswith(line):
        k = len(text) - len(line)
    if k < 0 or (k > 0 and text[k - 1] != "\n"):
        return False
    text = text[:k] + text[k + len(line) + 1:]
    if header_added:
        m = re.search(r"\n*## History[ \t]*\n\s*\Z", text)
        if m:
            text = text[:m.start()].rstrip("\n") + "\n"
    if not mind._atomic_write(path, text, expect=st):
        return False  # changed meanwhile: left as is
    mind.carry_approval(path, old, text.encode("utf-8"))
    return True


def _restore_verified(path, before, set_on):
    if before:
        mind.set_meta(path, {"verified": before})
        return
    text, st = mind._read_strict(path)  # one read (review B6c-1 M4)
    if text is None:
        return
    old = text.encode("utf-8")
    b = mind._fm_bounds(text)
    if not b or not set_on:
        return
    head = text[b[0]:b[1]]
    new = re.sub(rf"(?m)^[ \t]+verified: {re.escape(set_on)}[ \t]*\n", "", head, count=1)
    if new != head and mind._atomic_write(path, text[:b[0]] + new + text[b[1]:], expect=st):
        mind.carry_approval(path, old, (text[:b[0]] + new + text[b[1]:]).encode("utf-8"))


def _undo_item(cfg, x, db, state_dir):
    kind, p = x.get("kind"), Path(str(x.get("path") or ""))
    if kind == "reject":
        return "back in the inbox"
    if not is_memory_note(cfg, p) or not p.exists():
        return "note no longer exists; nothing to undo"
    if kind == "add":
        text = p.read_text(errors="replace", encoding="utf-8")
        fm = mind.frontmatter_all(text)
        _trash_note(cfg, p, text, {"path": str(p), "name": fm.get("name", p.stem).strip("'\""),
                                   "description": fm.get("description", "").strip("'\"")}, db, state_dir)
        return "moved to the trash"
    msg = "verified date restored"
    if kind == "update":
        msg = "History line removed" if _remove_history_line(p, str(x.get("line", "")), x.get("header_added")) \
            else "History line not found (edited since?); left as is"
    _restore_verified(p, x.get("verified_before"), x.get("verified_set"))
    return msg


def undo(cfg, inbox, decision_id, confirm=None, db=None, state_dir=None):
    """Undo one review-page decision (30 days) after ONE Mac dialog: a saved note goes to the forget trash, an
    appended History line is removed, a rejected candidate returns to pending. The undo is recorded too."""
    if not DECISION_ID.fullmatch(str(decision_id)):
        raise ValueError("bad decision id")
    with _locked(inbox.path.with_name(inbox.path.name + ".accept.lock")):
        inbox.check_writable()
        d = next((x for x in decisions(state_dir) if x["id"] == decision_id), None)
        if not d or not d["undoable"]:
            raise ValueError(f"{decision_id} cannot be undone (unknown, older than {UNDO_DAYS} days, already undone, or an undo)")
        shown, names = _undo_shown(d["items"])
        batch_text(shown, "undo", names)
        if not (confirm(shown, "undo") if confirm else mac_confirm_batch(shown, "undo", names)):
            raise NeedsUser(f"not undone: {_who()} did not click Undo in the {_dialog()}{_why()}")
        done = []
        for x in d["items"]:
            res = _undo_item(cfg, x, db, state_dir)
            item = inbox.get(x.get("cid"))
            if item and item.get("status") in ("accepted", "rejected"):
                _inbox_update(inbox, item["id"], status="pending", drop=("decided", "applied"), **_kept_message(x),
                              created=time.strftime("%Y-%m-%d %H:%M"), order=time.time())  # fresh 14 days and place
            done.append({"cid": x.get("cid"), "kind": x.get("kind"), "claim": x.get("claim", ""), "result": res})
        uid = _record("undo", done, state_dir, of=decision_id)
    if getattr(cfg, "vault", None):
        render(cfg, inbox)
    return {"decision": uid, "undone": done}


def edit_note(cfg, path, text, base, confirm=None, state_dir=None):
    """Replace a memory note's text after ONE Mac dialog (shown here; `confirm(info)` only for tests). `base` is the
    sha256 of the text the page loaded: a note changed since is refused. Nothing is appended. The old version is kept:
    with the backup module on, the private backup git (mind.commit_backup) commits it first; with it off, a copy goes to
    state/trash/e-*.md for 30 days (named in the decision record as `previous`)."""
    p = Path(path)
    if not is_memory_note(cfg, p) or p.is_symlink() or not p.is_file():
        raise ValueError("not a memory note")
    if not isinstance(text, str) or len(text) > 200_000:
        raise ValueError("note text missing or too long")
    text = text.replace("\r\n", "\n")
    if not text.endswith("\n"):
        text += "\n"
    if not mind._fm_bounds(text):
        raise ValueError("the note must keep its --- frontmatter --- block")
    head = text.split("\n")
    close = next((k for k in range(1, len(head)) if head[k].strip() == "---"), None) if head[0].strip() == "---" else None
    if close is None or any(c in LINE_SEPS for c in "\n".join(head[:close + 1])):
        raise ValueError("the frontmatter contains a hidden line break (only plain newlines are allowed there)")
    if mind.yaml_problems(text):
        raise ValueError("the frontmatter would not parse (quote values that contain ': ' or start with a symbol)")
    if any(mind.secret_kind(line) for line in text.splitlines()):
        raise ValueError(f"the note contains a secret-looking value (secrets go in {_secret_store()})")
    if mind.INJECTION.search(text):
        raise ValueError("the note contains an injected-instruction phrase")
    old, st = mind._read_strict(p)
    if old is None:
        raise ValueError("the note is not UTF-8 text")
    if not hmac.compare_digest(sha(old), str(base or "")):
        raise NoteChanged("the note changed since the page loaded it; reload and edit again")
    if any(text.count(c) > old.count(c) for c in format_controls(text)):  # ones already in the note may stay
        raise ValueError("the edit adds invisible bidi/format or control characters")
    if text == old:
        return {"path": str(p), "sha": sha(old), "changed": False}
    diff = edit_diff(old, text)
    info = {"path": str(p), "name": p.stem, "diff": diff}
    msg = f"Save your edit to the memory note {p.stem} ({_project_of(cfg, p)})?\n\n{diff}"
    if not (confirm(info) if confirm else mac_confirm(info, msg, "Save")):
        raise NeedsUser(f"{p.name} not changed: {_who()} did not click Save in the {_dialog()}")
    if getattr(cfg, "backup", None):
        try:
            mind.commit_backup(cfg, [])  # the version being replaced is committed to the private backup first
        except Exception as err:
            raise ValueError(f"backup failed ({type(err).__name__}); not saved, so the old version cannot be lost")
    kept = None if getattr(cfg, "backup", None) else _keep_previous(p, old, state_dir)
    if not mind._atomic_write(p, text, expect=st):
        for f in kept or ():
            f.unlink(missing_ok=True)
        raise NoteChanged("the note changed while saving; reload and edit again")
    mind.carry_approval(p, old.encode("utf-8"), text.encode("utf-8"))  # an edit keeps the approval it had (B6c)
    rec = {"path": str(p), "before": sha(old), "after": sha(text)}
    if kept:
        rec["previous"] = kept[0].stem
    _record("edit", [rec], state_dir)
    return {"path": str(p), "sha": sha(text), "changed": True}


def _keep_previous(p, old, state_dir=None):
    """No backup module: the version an edit replaces is kept in the trash folder for TRASH_DAYS (not listed as a
    forgotten note). Returns the two files written."""
    trash = _trash(state_dir)
    trash.mkdir(parents=True, exist_ok=True)
    eid = f"e-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
    files = (trash / f"{eid}.md", trash / f"{eid}.json")
    files[0].write_bytes(old.encode("utf-8"))
    _atomic_json(files[1], {"id": eid, "kind": "edit", "path": str(p), "sha": sha(old),
                            "saved": time.strftime("%Y-%m-%d %H:%M"), "deleted_ts": time.time()})
    return files


def run_capture(cfg, transcript, session_id):
    """CLI/detached entry: one capture at a time machine-wide, at most `capture_daily_max` per day (default 12)."""
    s = _settings()
    if s.get("capture") is False:
        return 0
    with _locked(_capture_dir() / "capture.lock"):
        day = time.strftime("%Y-%m-%d")
        daily_p = _capture_dir() / "capture-daily.json"
        daily = _load_state(daily_p)
        if daily.get("date") != day:
            daily = {"date": day, "n": 0}
        if daily["n"] >= int(s.get("capture_daily_max", 12)):
            return 0

        def count():
            daily["n"] += 1
            _atomic_json(daily_p, daily)
        try:
            import mindex
            emb = mindex.embedder_from_config()
        except Exception:
            emb = None
        return capture(cfg, transcript, session_id, embedder=emb, before_llm=count)


# ------------------------------------------------------------------ hook entry

def hook(payload, spawn=True):
    """PreCompact / SessionEnd: start a detached capture and return at once (SessionEnd has a 1.5 s budget)."""
    if in_capture_child():
        return
    tp, sid = payload.get("transcript_path"), payload.get("session_id")
    if not tp or not sid or not Path(tp).exists():
        return
    if _settings().get("capture") is False:
        return
    import mindex, mstate
    if mstate.paused("capture", mindex.cwd_project(mind.default_config(), payload.get("cwd") or ""), sid):
        return
    if mindex.auto_memory_off(payload.get("cwd")):
        return  # B21: Claude Code's auto memory is off here and keepsake follows it: nothing proposed
    if spawn:
        import mplatform
        mplatform.spawn_detached([sys.executable, "-I", str(Path(mind.__file__).resolve()), "capture", tp, sid],
                                 env={**os.environ, "MIND_CAPTURE": "1"})
