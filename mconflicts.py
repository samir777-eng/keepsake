"""mconflicts: memory notes that may contradict each other (`mind conflicts`, MCP tool `conflicts`). Stdlib only,
read-only.

A pair is listed only when both notes have the same type and live in the same memory folder (scope), and either
  - different values for the same key: a port, a version, a path with the same last part, a URL on the same host, or
    a number attached to the same noun ("12 lamps" / "15 lamps"); the value sets must not overlap, the notes must
    share a content word, and apart from those values their words must be the same, give or take one word (so
    "app-one ... port 4100" vs "app-two ... port 4200" or "Phase 1 ... 12 lamps" vs "Phase 2 ... 15 lamps"
    are different subjects, not a conflict); or
  - a negation flip: they talk about the same thing (at least 2 shared content words, and at least half of the
    shorter claim's), one note only negates a word (never/don't/avoid/disable/... within 3 words before it; a note
    that also states the word plainly says both sides and flips nothing) that the other states plainly, and the words
    that are not shared are all on one side (one note is the other plus detail), or at most one word in all ("unit
    tests" vs "integration tests" is two subjects); or, with the two B9 rules (on by default, extra=False turns
    them off):
  - one value swapped: the same statement word for word (5+ tokens) except one token, and the two tokens are two
    version numbers (3.11 / 3.12) or share their first segment with a digit after it (linux-arm / linux-x86);
    everyday words such as front-end / back-end or README.md / CHANGELOG.md are two subjects. A value that looks
    like a secret is never quoted; or
  - a negation flip between the main clauses (the text before the first ";" or spaced dash), when a trailing reason
    or detail ("...; let CI do it") is what made each note add its own words.
Each note is compared by its CURRENT claim (a `now:` History line replaces the description), so a superseded value is
never reported again. Deterministic, no LLM, no index needed. The output says "may contradict": it is a lead for the
user, never a verdict. Nothing is ever edited: a fix goes through the inbox.
"""
import re
from pathlib import Path

import mapproved, mind, mindex, mstate

STOP = set(mindex.STOP) | {"port", "ports", "version"}

LIMIT_DEFAULT, LIMIT_MAX, CLAIM_MAX = 20, 50, 200
FIX = "a fix goes through the inbox: propose a correction; the user decides (nothing here edits a note)"
NEG = {"never", "not", "no", "don't", "dont", "doesn't", "isn't", "aren't", "won't", "can't", "cannot", "shouldn't",
       "mustn't", "avoid", "avoids", "avoided", "without", "disable", "disabled", "disables", "stop", "stopped",
       "forbid", "forbidden", "nor", "neither"}
POS = {"always", "do", "does", "use", "uses", "using", "enable", "enabled", "must", "should", "keep", "please"}
SCOPE_WORDS = 3  # a negation covers this many words after it
_URL = re.compile(r"https?://([\w.-]+)(?::\d+)?[^\s)>\]\"'`,;]*", re.I)
_PATH = re.compile(r"(?<![\w.:/])(?:~|/(?=[A-Za-z]))[\w.@+~-]*(?:/[\w.@+~-]+)+")
_HOSTPORT = re.compile(r"\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})\b", re.I)
_PORT = re.compile(r"\bports?\s*[:=#]?\s*(\d{2,5})\b", re.I)
_VERSION = re.compile(r"\bv(\d+(?:\.\d+)+)\b|\bversion\s+v?(\d+(?:\.\d+)*)\b", re.I)
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}:\d{2}\b")
_COUNT = re.compile(r"\b(\d+(?:\.\d+)?)\s+([a-z][a-z-]{2,})\b")
_WORD = re.compile(r"[a-z0-9][a-z0-9'-]*")
# B9 (bench/B9-SPIKE.md; on by default since 2026-11-25); extra=False gives the B6b rules only:
_CLAUSE = re.compile(r";|\s[\u2013\u2014-]\s")  # main clause = the text before the first ";" or spaced dash
_SEQ = re.compile(r"[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?", re.I)  # keeps 3.12, linux-arm, mac-xcode as one token


def _noun(w):
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def facts(claim, _main=True):
    """{content, negated, plain, keys, ctx, seq, main}: content words; words inside / outside a negation's reach;
    {key: {values}}; ctx = every non-stop word and number left once keys and counted values are taken out (to compare
    subjects); seq = the claim's tokens in order, dates left out (extra rule "one value swapped"); main = facts of the
    main clause when the claim has a trailing clause after ";" or a spaced dash, else None (extra rule)."""
    text = claim.replace("\u2019", "'").replace("\u2018", "'")
    seq = tuple(_SEQ.findall(_DATE.sub(" ", text)))  # original case: a lowercased JWT no longer looks like one
    head = _CLAUSE.split(text, 1)[0].strip() if _main else ""
    main = facts(head, _main=False) if head and head != text.strip() else None
    keys = {}

    def add(key, value):
        keys.setdefault(key, set()).add(value)

    for m in _URL.finditer(text):
        add(("url", m.group(1).lower()), m.group(0).rstrip(".").lower())
    text = _URL.sub(" ", text)
    for m in _HOSTPORT.finditer(text):
        add(("port", ""), m.group(1))
    text = _HOSTPORT.sub(" ", text)
    for m in _PATH.finditer(text):
        p = m.group(0).rstrip(".")
        add(("path", p.rstrip("/").rsplit("/", 1)[-1].lower()), p)
    text = _PATH.sub(" ", text)
    for m in _PORT.finditer(text):
        add(("port", ""), m.group(1))
    text = _PORT.sub(" port ", text)
    for m in _VERSION.finditer(text):
        add(("version", ""), m.group(1) or m.group(2))
    text = _DATE.sub(" ", _VERSION.sub(" ", text))
    low = text.lower()
    counted = set()
    for m in _COUNT.finditer(low):
        n = _noun(m.group(2))
        if n not in STOP:
            add(("count", n), m.group(1))
            counted.add(m.group(1))
    words = _WORD.findall(low)
    negated, plain, until = set(), set(), -1
    for i, w in enumerate(words):
        if w in NEG:
            until = i + SCOPE_WORDS
            continue
        (negated if i <= until else plain).add(w)
    content = {w for w in words if w not in STOP and w not in NEG and w not in POS and not w[0].isdigit() and len(w) > 1}
    ctx = frozenset(w for w in words if w not in STOP and w not in NEG and w not in POS and w not in counted)
    return {"content": frozenset(content), "negated": negated, "plain": plain, "keys": keys, "ctx": ctx, "seq": seq,
            "main": main, "secret": bool(mind.secret_kind(claim))}


def _similar(a, b):
    shared = a & b
    return len(shared) >= 2 and len(shared) >= 0.5 * min(len(a), len(b)), shared


def _value_reason(fa, fb):
    ka, kb = fa["keys"], fb["keys"]
    if len(fa["ctx"] ^ fb["ctx"]) > 1 or not fa["content"] & fb["content"]:
        return None  # another subject (app-one vs app-two, Phase 1 vs Phase 2)
    for key in sorted(set(ka) & set(kb)):
        if ka[key] & kb[key]:
            continue
        kind, sub = key
        lo, hi = sorted([", ".join(sorted(ka[key])), ", ".join(sorted(kb[key]))])
        label = {"port": "port", "version": "version", "count": f"{sub} count",
                 "path": f"path for '{sub}'", "url": f"url on {sub}"}[kind]
        return f"may contradict: different {label}: {lo} vs {hi}"
    return None


def _flip_reason(fa, fb):
    ok, shared = _similar(fa["content"], fb["content"])
    if not ok:
        return None
    only_a, only_b = fa["content"] - fb["content"], fb["content"] - fa["content"]
    if only_a and only_b and len(only_a) + len(only_b) > 1:
        return None  # each note adds its own words: two subjects (unit vs integration tests)
    neg_only = lambda f, w: w in f["negated"] and w not in f["plain"]  # a note stating both sides flips nothing
    flips = sorted(w for w in shared if (neg_only(fa, w) and w in fb["plain"] and w not in fb["negated"])
                   or (neg_only(fb, w) and w in fa["plain"] and w not in fa["negated"]))
    if flips:
        return f"may contradict: negation flip on '{flips[0]}': one says never/not/avoid, the other does not"
    return None


def _valueish(tok):
    """A token that reads as a value: a dotted or hyphenated token (3.12, linux-arm, v2-beta); a bare integer is not
    one ("Phase 1" vs "Phase 2" are two subjects)."""
    return "." in tok or "-" in tok


_VERNUM = re.compile(r"v?\d+(?:\.\d+)+")
_SEG = re.compile(r"[._-]")


def _swapped(x, y):
    """Two value-like tokens that read as two values of one thing: two version numbers (3.11 / 3.12 / 4.0), or the
    same first segment with a digit after it in at least one (linux-arm / linux-x86, node-18 / node-20). Everyday
    hyphenated or dotted words are two subjects (front-end / back-end, README.md / CHANGELOG.md, e2e-chrome /
    e2e-firefox: B9 review I2)."""
    if _VERNUM.fullmatch(x) and _VERNUM.fullmatch(y):
        return True
    sx, sy = _SEG.split(x, 1), _SEG.split(y, 1)
    return len(sx) == len(sy) == 2 and sx[0] == sy[0] and any(c.isdigit() for c in sx[1] + sy[1])


def _swap_reason(fa, fb):
    """Extra rule (B9 spike): the same statement word for word (5+ tokens) except one value-like token, swapped for
    another value of the same thing (_swapped)."""
    a, b = fa["seq"], fb["seq"]
    if len(a) != len(b) or len(a) < 5:
        return None
    diff = [(x, y) for x, y in zip(a, b) if x.lower() != y.lower()]
    if len(diff) != 1 or not all(_valueish(t.lower()) for t in diff[0]) or not _swapped(*(t.lower() for t in diff[0])):
        return None
    if fa.get("secret") or fb.get("secret") or any(mind.secret_kind(t) for t in diff[0]):
        return "may contradict: same statement with another value (values withheld: they look like a secret)"
    lo, hi = sorted(t.lower() for t in diff[0])
    return f"may contradict: same statement with another value: {lo} vs {hi}"


def _main_flip_reason(fa, fb):
    """Extra rule (B9 spike): a negation flip between the main clauses, when a trailing clause after ";" or a dash
    (a reason or a detail, "...; let CI do it") is what made each note add its own words."""
    if fa["main"] is None and fb["main"] is None:
        return None
    return _flip_reason(fa["main"] or fa, fb["main"] or fb)


def reason_facts(fa, fb, extra=True):
    """`extra` (B9, on by default) adds _swap_reason and _main_flip_reason after the B6b rules."""
    r = _value_reason(fa, fb) or _flip_reason(fa, fb)
    if r or not extra:
        return r
    return _swap_reason(fa, fb) or _main_flip_reason(fa, fb)


def reason(claim_a, claim_b, extra=True):
    """A one-line reason the two claims may contradict, or None. Symmetric."""
    return reason_facts(facts(claim_a), facts(claim_b), extra)


def _notes(cfg, project, skip):
    files = mind.project_notes(cfg, project) if project else list(mind.memory_files(cfg))
    out = []
    for f in files:
        if not mind.real_inside(f, f.parent) or (skip and skip(f)):
            continue
        try:
            text = f.read_text(errors="replace", encoding="utf-8")
        except OSError:
            continue
        fm = mind.frontmatter_all(text)
        desc = fm.get("description", "").strip().strip("'\"")
        claim = " ".join(mind.current_claim(desc, text)["claim"].split())
        name = fm.get("name", f.stem).strip("'\"")
        if not claim or mind.INJECTION.search(f"{name} {claim}"):
            continue
        shared = mind.shared_project(cfg, f, text)  # B21: one autoMemoryDirectory, many projects: compare within one
        out.append({"path": f, "stem": f.stem, "type": mind.note_type(fm) or "note",
                    "scope": str(f.parent) + (SHARED_SEP + shared if shared else ""),
                    "claim": claim, "facts": facts(claim)})
    return out


def find(cfg, project=None, skip=None, extra=True):
    """All pairs, best first: [{a, b, type, scope, reason}] (a and b are note dicts). `extra`: see reason_facts."""
    groups = {}
    for n in sorted(_notes(cfg, project, skip), key=lambda n: str(n["path"])):  # facts computed once per note
        groups.setdefault((n["type"], n["scope"]), []).append(n)
    pairs = []
    for key in sorted(groups):  # only notes of one type in one folder are ever paired
        notes = groups[key]
        for i, a in enumerate(notes):
            for b in notes[i + 1:]:
                r = reason_facts(a["facts"], b["facts"], extra)
                if r:
                    pairs.append({"a": a, "b": b, "type": a["type"], "scope": a["scope"], "reason": r})
    return sorted(pairs, key=lambda p: (str(p["a"]["path"]), str(p["b"]["path"])))


KNOWN_TYPES = ("feedback", "project", "user", "reference")  # mcapture.TYPES
SHARED_SEP = "\n"  # never in a folder path we compare: separates the folder from a note's metadata.project


def _scope_label(cfg, scope):
    if SHARED_SEP in scope:
        return scope.split(SHARED_SEP, 1)[1]
    d = Path(scope)
    if d == Path(cfg.global_memory):
        return "global"
    return mind.project_name(d.parent.name, cfg.home_slug, cfg.roots)


def _claim(c):
    return mind._clean(mind.safe_cut(c, CLAIM_MAX))  # checked on the full claim, then cut


def render(cfg, pairs, limit=LIMIT_DEFAULT, hide=None):
    """hide(path) -> True (the CLI inside Claude Code: a note waiting for approval, B23 M1): that note is named by
    mstate.held_name's rule with the waiting label and no claim, and the pair's reason (it quotes the claims) is
    withheld too, as `mind search`/`recall`/`brief` show a waiting note there."""
    head = [f"memory notes that may contradict each other: {len(pairs)} pair(s); read-only, nothing was changed.", FIX]
    if not pairs:
        return "\n".join(head + ["no conflicting notes found"])
    out = head
    for p in pairs[:limit]:
        held = [bool(hide and hide(n["path"])) for n in (p["a"], p["b"])]
        sa, sb = (mstate.held_name(n["path"]) if h else n["stem"] for n, h in zip((p["a"], p["b"]), held))
        ca, cb = (f"[{mapproved.LABEL}] {mind.HIDDEN}" if h else _claim(n["claim"])
                  for n, h in zip((p["a"], p["b"]), held))
        # a reason quotes values from the claims: when either claim is withheld, so is the reason (a lowercased value
        # can slip past the secret patterns that caught the claim)
        hidden = any(c.startswith("(withheld:") or mind.secret_kind(c) for c in (ca, cb))
        why = ("may contradict (reason withheld: a note waits for the user's approval)" if any(held) else
               "may contradict (reason withheld: a claim looks like a secret)" if hidden else _claim(p["reason"]))
        # a type is free frontmatter text: for a pair with a waiting note only a known type is printed (review R1 I1);
        # the scope label is a folder name or a metadata.project token (a short safe token, not injection-checked)
        typ = p["type"] if not any(held) or p["type"] in KNOWN_TYPES else "note"
        line = (f"\n- {sa} vs {sb} [{typ}, {_scope_label(cfg, p['scope'])}]: {why}\n"
                f"  A ({sa}): {ca}\n  B ({sb}): {cb}")
        out.append("\n".join(l if not mind.secret_kind(l) else "  (line withheld: looks like a secret)"
                             for l in line.split("\n")))
    if len(pairs) > limit:
        out.append(f"\n({len(pairs) - limit} more not shown; narrow with a project)")
    return "\n".join(out)


def known_project(cfg, project):
    return any(mind._norm(p) == mind._norm(project) for p in mind.projects(cfg))


def run(cfg, project=None, limit=LIMIT_DEFAULT):
    if project and not known_project(cfg, project):
        print(f"mind conflicts: unknown project '{project}'")
        return 1
    mute = mstate.muted()
    hide = mapproved.View(cfg).waiting if mind._in_claude_code() else None  # B23 M1: as mind search/recall/brief
    print(render(cfg, find(cfg, project, skip=lambda f: str(f) in mute or str(Path(f).resolve()) in mute), limit,
                 hide))
    return 0
