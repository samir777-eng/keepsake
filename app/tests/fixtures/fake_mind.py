"""A stand-in for keepsake's `mind.py app <command>` in the app's tests (standard library only).

It speaks the `mind app` contract: one JSON request on stdin, one JSON line on stdout. A normal answer is
`{"v": 1, "ok": true, "data": <app/tests/fixtures/<command>.json>}`. `FAKE_MIND_MODE` changes how it misbehaves:
  ok (default)          answer from the fixture file (no fixture: refuse with unknown_command, exit 2)
  contract2             `version` answers contract 2 (a newer keepsake)
  echo_env              data = this process's environment, plus _utf8_mode / _isolated from sys.flags
  echo_req              data = {"cmd": <command>, "req": <the request as read>}
  helper                start a helper that keeps stdout open for 10 s, answer, exit at once
  sleep                 sleep 30 s before answering (checks the timeout)
  junk                  print a line that is not JSON (and STDERR-SECRET on stderr)
  two_lines             print two valid JSON lines (stdout must be exactly one object)
  refuse_<code>         refuse with error <code>, exit 1 (refuse_note_changed -> "note_changed")
Two variables serve the end-to-end smoke (app/tests/e2e):
  FAKE_MIND_FIXTURES    a folder whose <command>.json answers first (the rest still come from this folder)
  FAKE_MIND_LOG         a file that gets one JSON line per request ({"cmd": ..., plus the request}); once an
                        `approve` is logged, those ids leave `rules` and `counts.rules` drops by as many, and
                        `approve` answers the ids it was sent. In this mode the fake is strict about gates:
                        approve / inbox-keep without a strong `confirmed`, and reject / inbox-drop / undo /
                        delete / settings-set / fix without `confirmed.method == "in_app"` are refused
                        (gate_required), as the app must send them (R12). settings-set that changes what
                        waits must name only approval_wait_for and expect_wait_for (else bad_request), and
                        expect_wait_for must be the fixture settings' approval.wait_for (else policy_changed,
                        as keepsake does under its lock); a loosening (a type stops waiting) needs a strong
                        `confirmed`, a tightening in_app. inbox-keep must send back the digest preview gave
                        (none: bad_request; another: note_changed)
`preview` with action "keep" answers a digest of the ids and edits in every mode (keepsake's digest is of the
suggestions as they will be saved; the fake's stands in for it: the app must only pass it back unchanged).
It never reads or writes anything but its own fixture files, FAKE_MIND_LOG and its lock folder (FAKE_MIND_LOG +
".lock"). The app sends several requests at once; on Windows an append is a seek to the end and a write, not one
atomic step, so two fakes appending together overwrote each other's lines. Appending and reading the log happen
under that lock, and lines end in "\n" only (no text-mode "\r\n").
"""
import contextlib
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STRONG_CMDS = {"approve", "inbox-keep"}
IN_APP_CMDS = {"reject", "inbox-drop", "undo", "delete", "settings-set", "fix"}
STRONG = {"biometric", "password", "keepsake_dialog"}
RULES = {"feedback", "user"}


def keep_digest(args):
    """The fake's digest for a keep: sha256 of the ids and edits (the app never computes or changes one)."""
    body = json.dumps({"ids": args.get("ids"), "edits": args.get("edits") or {}}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def fixture(cmd):
    """The fixture answering `cmd`: FAKE_MIND_FIXTURES first, then this folder; None when neither has one."""
    extra = os.environ.get("FAKE_MIND_FIXTURES")
    for folder in ([extra] if extra else []) + [HERE]:
        path = os.path.join(folder, cmd + ".json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    return None


def policy_gate(args, method):
    """settings-set that changes what waits, checked as keepsake does (mapp._settings_set / _set_policy)."""
    keys = set(args)
    if "approval_wait_for" not in keys or keys - {"approval_wait_for", "expect_wait_for"}:
        refuse("bad_request", "change approval_wait_for on its own, in its own call", 2)
    if "expect_wait_for" not in keys:
        refuse("bad_request", "the fake wants expect_wait_for with approval_wait_for", 2)
    want, expect = args["approval_wait_for"], args["expect_wait_for"]
    if not (isinstance(want, list) and isinstance(expect, list)):
        refuse("bad_request", "approval_wait_for and expect_wait_for are lists", 2)
    shown = set(((fixture("settings") or {}).get("approval") or {}).get("wait_for") or [])
    if set(expect) | RULES != shown | RULES:
        refuse("policy_changed", "what waits changed while it was open; nothing changed")
    if shown - set(want) and method not in STRONG:
        refuse("gate_required", "a type stops waiting: settings-set needs a strong confirmation")
    if not shown - set(want) and method != "in_app":
        refuse("gate_required", "a tightening is sent in_app by the app")
    data = fixture("settings") or {}
    data["approval"] = {"wait_for": sorted(set(want) | RULES)}
    say({"v": 1, "ok": True, "data": data})


@contextlib.contextmanager
def log_lock(log):
    """FAKE_MIND_LOG's lock: a folder made with mkdir, which is atomic on every system. Waits up to 10 s."""
    lock = log + ".lock"
    deadline = time.monotonic() + 10
    while True:
        try:
            os.mkdir(lock)
            break
        except (FileExistsError, PermissionError):  # Windows: mkdir while another fake's rmdir is pending -> WinError 5
            if time.monotonic() > deadline:
                refuse("busy", "the fake's log stayed locked for 10 s (" + lock + ")")
            time.sleep(0.005)
    try:
        yield
    finally:
        os.rmdir(lock)


def say(obj, code=0):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    sys.exit(code)


def refuse(code, message, exit_code=1):
    say({"v": 1, "ok": False, "error": {"code": code, "message": message}}, exit_code)


def main():
    mode = os.environ.get("FAKE_MIND_MODE", "ok")
    args = sys.argv[1:]
    if len(args) != 2 or args[0] != "app":
        refuse("bad_request", "usage: mind.py app <command>", 2)
    cmd = args[1]
    try:
        req = json.loads(sys.stdin.buffer.read().decode("utf-8") or "null")
    except ValueError:
        refuse("bad_request", "the request is not JSON", 2)
    if not isinstance(req, dict) or req.get("v") != 1 or req.get("v") is True:
        refuse("contract", "this keepsake speaks contract 1", 2)
    if mode == "sleep":
        time.sleep(30)
    elif mode == "junk":
        sys.stderr.write("STDERR-SECRET a note line in a traceback\n")
        sys.stdout.write("Traceback (most recent call last): not JSON\n")
        sys.exit(1)
    elif mode == "two_lines":
        sys.stdout.write('{"v": 1, "ok": true, "data": {}}\n{"v": 1, "ok": true, "data": {}}\n')
        sys.exit(0)
    elif mode == "echo_env":
        data = dict(os.environ)
        data.update(_utf8_mode=sys.flags.utf8_mode, _isolated=sys.flags.isolated)
        say({"v": 1, "ok": True, "data": data})
    elif mode == "echo_req":
        say({"v": 1, "ok": True, "data": {"cmd": cmd, "req": req}})
    elif mode == "helper":
        import subprocess
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])  # inherits stdout and stderr
    elif mode.startswith("refuse_"):
        refuse(mode[len("refuse_"):], "the fake refuses on purpose")
    if mode == "contract2" and cmd == "version":
        say({"v": 1, "ok": True, "data": {"contract": 2, "keepsake": "9.0.0-fake", "commands": [], "b26": True}})
    log = os.environ.get("FAKE_MIND_LOG")
    approved = []
    if log:
        line = dict(req)
        line["cmd"] = cmd
        with log_lock(log):
            with open(log, "a", encoding="utf-8", newline="") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
            with open(log, encoding="utf-8", newline="") as f:
                rows = f.read().split("\n")
        for row in filter(None, rows):
            r = json.loads(row)
            if r.get("cmd") == "approve" and (r.get("confirmed") or {}).get("method") in STRONG:
                approved += [x.get("id") for x in r.get("args", {}).get("items", [])]
        method = (req.get("confirmed") or {}).get("method") if isinstance(req.get("confirmed"), dict) else None
        cargs = req.get("args") if isinstance(req.get("args"), dict) else {}
        if cmd == "settings-set" and ("approval_wait_for" in cargs or "expect_wait_for" in cargs):
            policy_gate(cargs, method)
        if cmd in STRONG_CMDS and method not in STRONG:
            refuse("gate_required", cmd + " needs a strong confirmation")
        if cmd in IN_APP_CMDS and method != "in_app":
            refuse("gate_required", cmd + " is sent in_app by the app")
        if cmd == "inbox-keep":
            digest = cargs.get("digest")
            if not isinstance(digest, str) or not digest:
                refuse("bad_request", "inbox-keep needs the digest preview gave", 2)
            if digest != keep_digest(cargs):
                refuse("note_changed", "a suggestion changed since preview; nothing saved")
    pargs = req.get("args") if isinstance(req.get("args"), dict) else {}
    if cmd == "preview" and pargs.get("action") == "keep":
        ids = pargs.get("ids") or []
        say({"v": 1, "ok": True, "data": {"count": len(ids), "reason": "Keep %d suggestion(s)" % len(ids),
                                         "digest": keep_digest(pargs)}})
    data = fixture(cmd)
    if data is None:
        refuse("unknown_command", "the fake has no fixture for " + cmd, 2)
    if log and cmd == "approve":
        data = {"approved": [x.get("id") for x in req.get("args", {}).get("items", [])]}
    elif approved and cmd == "rules":
        gone = [x for x in data["items"] if x["id"] in approved]
        data["items"] = [x for x in data["items"] if x not in gone]
    elif approved and cmd == "counts":
        data["rules"] = max(0, data["rules"] - len(set(approved)))
    say({"v": 1, "ok": True, "data": data})


if __name__ == "__main__":
    main()
