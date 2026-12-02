"""Platform layer: the human-only confirmation dialog, file locks, detached background jobs, the browser, symlink
support and where secrets belong, for macOS, Linux and Windows. Stdlib only, and it must import on Python 3.9
(the guard hook runs the system Python).

The dialog is the core of the honest guarantee: every memory write needs a click in a dialog shown by the deciding
Python function itself, showing exactly the text that will be written. So, on every platform:
- the text reaches the dialog as an argument or an environment variable, never inside a script or a shell command
  (never through a shell), and is shown as plain text (no markup, no escapes);
- the default button is Cancel; a timeout, a missing tool, no graphical session or any exception means "not saved".
When no dialog can be shown, `last_reason()` says why and `tty_confirm()` (used by `mind decide <id>`) is the only
other path: it needs the controlling terminal, see its docstring for what that does and does not prove.
"""
import contextlib, hmac, os, re, secrets, shutil, subprocess, sys, time

_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9 ]{0,30}")  # titles and button labels are fixed by the caller: never text
_TITLE = re.compile(r"[A-Za-z][A-Za-z0-9 ._-]{0,60}")  # a title may also carry a note's file name (B6c): no quotes
_last_reason = ""


def system(override=None):
    """'darwin', 'linux' or 'win32' (other POSIX systems are treated like Linux)."""
    s = override or sys.platform
    return s if s in ("darwin", "win32") else "linux"


def last_reason():
    """Why the last confirm() could not show a dialog at all ('' when a dialog was shown, whatever the answer)."""
    return _last_reason


def dialog_name(override=None):
    return "Mac dialog" if system(override) == "darwin" else "dialog"


def _tail(err):
    """The end of a tool's error output, printable only, for a reason line."""
    t = "".join(c if c.isprintable() else " " for c in str(err or "").strip())
    return " ".join(t.split())[-160:] or "no message"


def _no_dialog(reason):
    global _last_reason
    _last_reason = reason
    return False


# ------------------------------------------------------------------ the confirmation dialog

MAX_TEXT, MAX_LINES = 3000, 80  # a hard ceiling for any dialog or terminal text (mind's own cap is 2400 / 50)
TOO_LONG_REASON = "the text is too long to show in full in one dialog, so it is not shown and nothing is saved"


def line_count(text):
    """Lines in the text, counting every kind of line break (\\n, U+2028, U+2029)."""
    return len(re.split("\n|\u2028|\u2029", text))


def _refusal(text):
    """Why this text must never be shown for a decision ('' when it may)."""
    if not isinstance(text, str):
        return "invalid dialog text"
    if control_chars(text) or format_chars(text) or "\u2028" in text or "\u2029" in text:
        return CONTROL_REASON  # U+2028/U+2029 break lines in some dialogs and not in others
    if len(text) > MAX_TEXT or line_count(text) > MAX_LINES:
        return TOO_LONG_REASON
    return ""


CONTROL_REASON = "the text contains control or invisible format characters, so it is not shown and nothing is saved"


def control_chars(text):
    """C0/C1 control characters (Unicode Cc) other than newline and tab: escape sequences, CR, backspace, bell…
    can make a terminal or a console draw a different sentence than the one that is saved."""
    import unicodedata
    return sorted({c for c in str(text) if unicodedata.category(c) == "Cc" and c not in "\n\t"})


def format_chars(text):
    """Invisible format characters (Unicode Cf: bidi overrides, zero-width space, BOM…) except ZWNJ/ZWJ, which
    Arabic and Persian spelling uses. Capture already refuses them; the dialog refuses them again."""
    import unicodedata
    return sorted({c for c in str(text) if unicodedata.category(c) == "Cf" and c not in "\u200c\u200d"})


def confirm(title, text, ok_label, timeout=40, platform=None):
    """Show `text` exactly, with Cancel (default) and `ok_label`; True only when the human clicked `ok_label`.
    Cancel, timeout, a missing tool, no graphical session or any exception -> False."""
    global _last_reason
    _last_reason = ""
    try:
        if not (_TITLE.fullmatch(title or "") and _LABEL.fullmatch(ok_label or "")):
            return _no_dialog("invalid dialog title or button label")
        if _refusal(text):
            return _no_dialog(_refusal(text))
        s = system(platform)
        if s == "darwin":
            return _mac(title, text, ok_label, timeout)
        if s == "win32":
            return _windows(title, text, ok_label, timeout)
        return _linux(title, text, ok_label, timeout)
    except Exception as e:  # never raise: no click, no save
        return _no_dialog(_last_reason or f"dialog failed: {type(e).__name__}")


OSASCRIPT = "/usr/bin/osascript"


def _mac(title, text, ok_label, timeout):
    if not os.path.exists(OSASCRIPT):
        return _no_dialog(f"{OSASCRIPT} is missing")
    try:  # the text goes in as an argument, never into the script, so it is shown exactly as given
        r = subprocess.run([OSASCRIPT, "-e", "on run argv",
                            "-e", f'display dialog (item 1 of argv) with title "{title}" buttons {{"Cancel", "{ok_label}"}} '
                                  f'default button "Cancel" cancel button "Cancel" giving up after {int(timeout)}',
                            "-e", "end run", "--", text],  # "--": a text starting with "-" is never an option
                           capture_output=True, text=True, timeout=int(timeout) + 5, env={"PATH": "/usr/bin:/bin"}, encoding="utf-8",
                           errors="replace")
        if r.returncode and "(-128)" not in (r.stderr or ""):  # -128 = Cancel; any other error: nothing was shown
            return _no_dialog(f"osascript failed: {_tail(r.stderr)}")
        return r.returncode == 0 and f"button returned:{ok_label}" in r.stdout and "gave up:true" not in r.stdout
    except Exception:
        return False


# what a dialog needs from the session environment (display, session bus, locale); nothing else is passed on
LINUX_ENV = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "HOME",
             "LANG", "LC_ALL", "LC_MESSAGES", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE")


DIALOG_DIRS = ("/usr/bin", "/usr/local/bin", "/bin")


def _linux_env():
    env = {k: os.environ[k] for k in LINUX_ENV if os.environ.get(k)}
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    return env


# A small Tk dialog, run by this same Python in a child process (a hook never hosts a Tk main loop). The script is a
# constant; text, title, button label and timeout come in through the environment. Cancel has the focus and is the
# default button; Escape, closing the window and the timer all cancel. The text sits in a read-only Text widget,
# which shows it as plain text. Any error before the window is up exits 3 (= no dialog was shown).
TK_SCRIPT = r"""
import os, sys
try:
    import tkinter as tk
    import tkinter.font as tkfont
    root = tk.Tk()
    root.title(os.environ["MIND_DIALOG_TITLE"])
    root.attributes("-topmost", True)
    text = os.environ["MIND_DIALOG_TEXT"]
    answer, ui = [], {}
    def close(ok):
        answer.append(ok)
        root.destroy()
    def on_scroll(first, last):  # Save stays disabled until the end of the text has been on screen
        ui["scroll"].set(first, last)
        if float(last) >= 1.0 and "save" in ui:
            ui["save"].configure(state="normal")
    # the button bar is packed first, at the bottom, so a tall text can never push it out of the window
    bar = tk.Frame(root)
    bar.pack(side="bottom", pady=(0, 10))
    cancel = tk.Button(bar, text="Cancel", width=10, default="active", command=lambda: close(False))
    save = tk.Button(bar, text=os.environ["MIND_DIALOG_OK"], width=10, state="disabled", command=lambda: close(True))
    cancel.pack(side="left", padx=6)
    save.pack(side="left", padx=6)
    frame = tk.Frame(root)
    frame.pack(side="top", fill="both", expand=True, padx=10, pady=(10, 6))
    ui["scroll"] = tk.Scrollbar(frame, orient="vertical")
    box = tk.Text(frame, wrap="word", width=90, height=5, padx=8, pady=8, yscrollcommand=on_scroll)
    ui["scroll"].configure(command=box.yview)
    ui["scroll"].pack(side="right", fill="y")
    box.pack(side="left", fill="both", expand=True)
    box.insert("1.0", text)
    box.configure(state="disabled")
    # height: the wrapped lines at the real width, capped by what fits the screen (room kept for the title bar,
    # a desktop panel, the padding and the buttons), so the whole window is always on screen
    line_px = max(1, tkfont.nametofont(box.cget("font")).metrics("linespace"))
    fit = max(5, min(40, (root.winfo_screenheight() - 220) // line_px))
    root.update_idletasks()
    lines = box.count("1.0", "end", "displaylines")
    lines = lines[0] if isinstance(lines, tuple) else (lines or 1)
    box.configure(height=max(3, min(fit, lines)))
    ui["save"] = save
    root.bind("<Return>", lambda e: e.widget.invoke() if isinstance(e.widget, tk.Button) else close(False))
    root.bind("<Escape>", lambda e: close(False))
    root.protocol("WM_DELETE_WINDOW", lambda: close(False))
    root.after(int(os.environ["MIND_DIALOG_TIMEOUT"]) * 1000, lambda: close(False))
    cancel.focus_set()
    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    root.geometry("+%d+%d" % (max(0, (root.winfo_screenwidth() - w) // 2), max(0, (root.winfo_screenheight() - h) // 3)))
    root.update_idletasks()
    first, last = box.yview()
    on_scroll(str(first), str(last))  # everything already visible: Save is enabled at once
except Exception as e:
    sys.stderr.write("Tk dialog failed: %s" % type(e).__name__)
    sys.exit(3)
root.mainloop()
if answer and answer[0] is True:
    sys.stdout.write("MIND-OK")
    sys.exit(0)
sys.exit(1)
"""


def rtl(text):
    """True when the text has right-to-left letters (Unicode bidi class R or AL: Hebrew, Arabic…)."""
    import unicodedata
    return any(unicodedata.bidirectional(c) in ("R", "AL") for c in text)


def tk_available():
    import importlib.util
    try:
        return importlib.util.find_spec("tkinter") is not None and importlib.util.find_spec("_tkinter") is not None
    except (ImportError, ValueError):
        return False


def _linux(title, text, ok_label, timeout):
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return _no_dialog("no graphical session (DISPLAY / WAYLAND_DISPLAY not set)")
    zenity = find_tool("zenity", DIALOG_DIRS, platform="linux")  # fixed system dirs, not PATH; kdialog is never used: Yes is its default
    env = _linux_env()
    feed = None
    if zenity:  # --text-info reads the text from stdin into a read-only, scrollable plain-text view (no --html,
        # no markup, no escapes); OK stays disabled until the checkbox is ticked; the size fits a 768-px screen
        tool, ok_codes = "zenity", (0, 1, 5)  # 0 = OK, 1 = Cancel/closed, 5 = timeout; anything else: not shown
        argv = [zenity, "--text-info", f"--title={title}",
                f"--checkbox=I have read all of this and want to {ok_label.lower()}", f"--ok-label={ok_label}",
                "--cancel-label=Cancel", f"--timeout={int(timeout)}", "--width=720", "--height=520"]
        feed = text
    elif tk_available():
        if rtl(text):  # Tk has no bidi layout: Arabic/Hebrew would be drawn scrambled
            return _no_dialog("this dialog can't show right-to-left text correctly; install zenity or use `mind decide`")
        tool, ok_codes = "the Tk dialog", (0, 1)
        argv = [sys.executable, "-I", "-c", TK_SCRIPT]
        env.update(MIND_DIALOG_TEXT=text, MIND_DIALOG_TITLE=title, MIND_DIALOG_OK=ok_label,
                   MIND_DIALOG_TIMEOUT=str(int(timeout)))
    else:
        return _no_dialog("no dialog tool found (install zenity, or Python's Tk: python3-tk)")
    try:
        io_kw = {"input": feed} if feed is not None else {"stdin": subprocess.DEVNULL}
        r = subprocess.run(argv, capture_output=True, text=True, timeout=int(timeout) + 5, env=env, **io_kw, encoding="utf-8",
                           errors="replace")
    except subprocess.TimeoutExpired:
        return False  # shown and never answered
    except Exception as e:
        return _no_dialog(f"{tool} could not start: {type(e).__name__}")
    if r.returncode not in ok_codes:
        return _no_dialog(f"{tool} failed (exit {r.returncode}): {_tail(r.stderr)}")
    if tool == "zenity":
        return r.returncode == 0
    return r.returncode == 0 and r.stdout.strip() == "MIND-OK"


# A small WinForms dialog built by a constant PowerShell script (passed as -EncodedCommand, so no command-line quoting
# can touch it). Text, title, button label and timeout come in through environment variables and are only ever data:
# the text fills a read-only, multi-line TextBox with a vertical scrollbar, sized to fit the screen's working area.
# The OK button stays disabled until "I have read all of this" is ticked; Cancel is both the Accept (Enter) and the
# Cancel (Escape) button; a timer closes with Cancel. Any error exits 3 (= no dialog was shown).
# Not run on a real Windows yet: the public repo's Windows CI must show it once (open, scroll, tick, cancel, timeout).
WIN_SCRIPT = ";".join([
    "$ErrorActionPreference='Stop'",
    "try{Add-Type -AssemblyName System.Windows.Forms",
    "Add-Type -AssemblyName System.Drawing",
    "[System.Windows.Forms.Application]::EnableVisualStyles()",
    "$wa=[System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea",
    "$f=New-Object System.Windows.Forms.Form",
    "$f.Text=$env:MIND_DIALOG_TITLE",
    "$f.TopMost=$true",
    "$f.StartPosition='CenterScreen'",
    "$f.FormBorderStyle='FixedDialog'",
    "$f.MaximizeBox=$false",
    "$f.MinimizeBox=$false",
    "$f.Width=[Math]::Min(760,$wa.Width-40)",
    "$f.Height=[Math]::Min(560,$wa.Height-40)",
    "$tb=New-Object System.Windows.Forms.TextBox",
    "$tb.Multiline=$true",
    "$tb.ReadOnly=$true",
    "$tb.ScrollBars='Vertical'",
    "$tb.WordWrap=$true",
    "$tb.Dock='Fill'",
    "$tb.Text=($env:MIND_DIALOG_TEXT -replace \"`r?`n\",\"`r`n\")",
    "$p=New-Object System.Windows.Forms.Panel",
    "$p.Dock='Bottom'",
    "$p.Height=84",
    "$cb=New-Object System.Windows.Forms.CheckBox",
    "$cb.UseMnemonic=$false",
    "$cb.AutoSize=$true",
    "$cb.Left=12",
    "$cb.Top=10",
    "$cb.Text='I have read all of this and want to '+$env:MIND_DIALOG_OK.ToLower()",
    "$ok=New-Object System.Windows.Forms.Button",
    "$ok.UseMnemonic=$false",
    "$ok.Text=$env:MIND_DIALOG_OK",
    "$ok.Width=110",
    "$ok.Top=42",
    "$ok.Enabled=$false",
    "$ok.DialogResult=[System.Windows.Forms.DialogResult]::OK",
    "$cancel=New-Object System.Windows.Forms.Button",
    "$cancel.Text='Cancel'",
    "$cancel.Width=110",
    "$cancel.Top=42",
    "$cancel.DialogResult=[System.Windows.Forms.DialogResult]::Cancel",
    "$cancel.Left=$f.ClientSize.Width-250",
    "$ok.Left=$f.ClientSize.Width-128",
    "$cb.Add_CheckedChanged({$ok.Enabled=$cb.Checked})",
    "$p.Controls.AddRange(@($cb,$cancel,$ok))",
    "$f.Controls.Add($p)",
    "$f.Controls.Add($tb)",
    "$tb.BringToFront()",
    "$f.AcceptButton=$cancel",
    "$f.CancelButton=$cancel",
    "$t=New-Object System.Windows.Forms.Timer",
    "$t.Interval=[int]$env:MIND_DIALOG_TIMEOUT*1000",
    "$t.Add_Tick({$t.Stop();$f.DialogResult=[System.Windows.Forms.DialogResult]::Cancel;$f.Close()})",
    "$f.Add_Shown({$cancel.Focus();$t.Start()})",
    "$r=$f.ShowDialog()}catch{exit 3}",
    "if($r -eq [System.Windows.Forms.DialogResult]::OK -and $cb.Checked){[Console]::Out.Write('MIND-OK');exit 0}else{exit 1}",
])


def powershell():
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def _windows(title, text, ok_label, timeout):
    exe = powershell()
    if not os.path.exists(exe):
        return _no_dialog(f"{exe} is missing")
    if "\x00" in text:
        return _no_dialog("the text cannot be shown (NUL byte)")
    env = dict(os.environ)
    env.update(MIND_DIALOG_TEXT=text, MIND_DIALOG_TITLE=title, MIND_DIALOG_OK=ok_label, MIND_DIALOG_TIMEOUT=str(int(timeout)))
    import base64
    encoded = base64.b64encode(WIN_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:  # the form's own timer cancels; the subprocess timeout is the backstop, and that is "not saved" too
        r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Sta", "-EncodedCommand",
                            encoded], capture_output=True, text=True, timeout=int(timeout) + 5, env=env,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")  # stderr is in the OEM code page
        if r.returncode not in (0, 1):  # 3 = the script failed before or while showing the box: nothing was shown
            return _no_dialog(f"the PowerShell dialog failed (exit {r.returncode}): {_tail(r.stderr)}")
        return r.returncode == 0 and r.stdout.strip() == "MIND-OK"
    except Exception:
        return False


# ------------------------------------------------------------------ terminal confirmation (no GUI)

WORDS = ("acorn amber anchor apple arrow aspen autumn badge bamboo banner barley basin beacon bell berry birch "
         "biscuit blossom bonnet border bramble breeze brick bridge brook bucket buckle butter cabin cactus camel "
         "candle canoe canyon carpet carrot castle cedar cello chalk cherry chimney cider circle citrus clover "
         "cobalt comet copper coral cotton cradle crater cricket crystal cumin dagger daisy delta desert diamond "
         "dolphin dragon drum dune eagle ember engine falcon feather fern fiddle figure flame flint forest fossil "
         "fountain fox galaxy garden garlic glacier globe granite grape gravel harbor hazel helmet heron hollow "
         "honey horizon island ivory jacket jasmine jigsaw juniper kettle kiwi ladder lagoon lantern lemon lily "
         "linen lizard lobster maple marble meadow melon mirror mitten molar monsoon mosaic mountain mulberry "
         "napkin nectar needle nutmeg oasis olive onion orbit orchid otter oyster paddle palace panda paper "
         "parrot pebble pepper piano pillow pine planet plum pocket pony potato prism pumpkin puzzle quarry quill "
         "rabbit radish raven reef ribbon river robin rocket saddle saffron salmon sandal saturn scarf shadow "
         "shell silver sketch sparrow spider spruce squash staple statue stone straw summit sunset swan tablet "
         "teapot temple thistle thunder tiger timber tomato topaz tractor trumpet tulip tunnel turnip umbrella "
         "valley velvet violet volcano waffle walnut walrus willow window winter wizard wombat yarrow zebra "
         "zephyr acrobat almond antler apron atlas avocado badger barrel beetle bison blanket bobcat bonfire bottle "
         "boulder bracelet buffalo cabbage camera canvas caramel cargo cashew cavern chapel cheetah chess cinnamon "
         "cobra compass cookie cosmos coyote crane crayon crocus cupcake cypress dahlia dinner donkey eclipse elbow "
         "elk emerald fable ferry flannel flute fork gazelle gecko ginger goblet gopher").split()


def code_words(n=4):
    return " ".join(secrets.choice(WORDS) for _ in range(n))


def _norm_code(s):
    return " ".join((s or "").lower().split())


class _PosixTerm:
    """The controlling terminal (/dev/tty): a reader and a separate writer on the same device (a tty is not
    seekable, so one read+write text file cannot be used)."""
    def __init__(self, fd):
        self.fin = os.fdopen(fd, "r", encoding="utf-8", errors="replace")
        self.fout = open(os.dup(fd), "w", encoding="utf-8", errors="replace", newline=None)  # a terminal: line breaks as it wants them

    def write(self, s):
        self.fout.write(s); self.fout.flush()

    def readline(self, timeout):
        import select
        ready, _, _ = select.select([self.fin], [], [], max(0.0, timeout))
        return self.fin.readline() if ready else None

    def close(self):
        self.fin.close(); self.fout.close()


class _WinConsole:
    """The console window itself: CONOUT$ for output, msvcrt key polling (kbhit/getwch) against a deadline for
    input, so a timeout really cancels and releases every lock. A tripwire, not proof of a human: any process on
    the same console (or behind ConPTY) can read what is written here and type keys (see tty_confirm)."""
    def __init__(self):
        import msvcrt
        self.msvcrt = msvcrt
        self.fout = open("CONOUT$", "w", encoding="utf-8", newline=None)  # the console: "\r\n"

    def write(self, s):
        self.fout.write(s); self.fout.flush()

    def readline(self, timeout):
        deadline, line = time.monotonic() + timeout, []
        while time.monotonic() < deadline:
            if not self.msvcrt.kbhit():
                time.sleep(0.05); continue
            ch = self.msvcrt.getwch()
            if ch in "\r\n":
                self.write("\n"); return "".join(line)
            if ch == "\x03":
                return None
            if ch == "\x08":
                if line:
                    line.pop(); self.write("\b \b")
                continue
            line.append(ch); self.write(ch)
        return None

    def close(self):
        self.fout.close()


def _win_console_visible():
    """A console window the person can see: GetConsoleWindow() != 0 and IsWindowVisible."""
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        return bool(hwnd) and bool(ctypes.windll.user32.IsWindowVisible(hwnd))
    except Exception:
        return False


@contextlib.contextmanager
def _terminal(platform=None):
    """The controlling terminal itself (never stdin/stdout): an object with write(s) and readline(timeout) -> str
    or None (timeout); None when there is no terminal (a tool process, a hidden or absent console)."""
    if system(platform) == "win32":
        if not _win_console_visible():
            yield None; return
        try:
            t = _WinConsole()
        except (OSError, ImportError):
            yield None; return
    else:
        try:
            fd = os.open("/dev/tty", os.O_RDWR | getattr(os, "O_NOCTTY", 0))
        except OSError:
            yield None; return
        t = _PosixTerm(fd)
    try:
        yield t
    finally:
        t.close()


def tty_confirm(text, ok_label, timeout=180, code=None, terminal=None):
    """The no-GUI path (`mind decide <id>`): print the full text and a random 4-word code to the CONTROLLING
    TERMINAL (/dev/tty, or the visible console window on Windows), never to stdout, and require the code typed back
    within `timeout` seconds.

    Why this is human-only, and its limits: a model running `mind decide` through a tool gets the command's stdout,
    not the terminal, so it never sees the code; Claude Code's tool processes have no controlling terminal, so the
    command refuses there. It is weaker than the dialog: an agent that deliberately builds its own pseudo-terminal
    (`script`, a pty) reads the code from that terminal and can type it back. That is the same class of attack as
    an agent that edits memory files directly, which no local check stops (see the honest guarantee).

    Windows: weaker still, a tripwire only. The visible-console check (GetConsoleWindow + IsWindowVisible) is a
    heuristic: a pseudo-console (ConPTY, as terminals and some agent hosts use) may hide or replace the console
    window, and any process attached to the same console can read its output and type into it."""
    global _last_reason
    _last_reason = ""
    code = code or code_words()
    if _refusal(text):
        return _no_dialog(_refusal(text))  # never drawn, not even partly
    try:
        with (terminal() if terminal else _terminal()) as t:
            if not t:
                return _no_dialog("no controlling terminal: run `mind decide` yourself in a terminal window")
            t.write(f"{text}\n\nTo {ok_label}, type this code exactly: {code}\n(anything else cancels; "
                    f"{int(timeout)} s)\n> ")
            line = t.readline(timeout)
            ok = line is not None and hmac.compare_digest(_norm_code(line), _norm_code(code))
            t.write("confirmed\n" if ok else ("\ntimed out: nothing saved\n" if line is None else "cancelled: nothing saved\n"))
            return ok
    except Exception as e:
        return _no_dialog(f"terminal confirmation failed: {type(e).__name__}")


# ------------------------------------------------------------------ file locks

def acquire(fh, blocking=True):
    """Exclusive lock on an open file; False only when non-blocking and another process holds it."""
    if os.name == "nt":
        import msvcrt
        fh.seek(0)
        while True:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                if not blocking:
                    return False
                time.sleep(0.05)
    import fcntl
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return True
    except BlockingIOError:
        return False


def release(fh):
    if os.name == "nt":
        import msvcrt
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    # POSIX: flock is released when the file is closed


def regular_source(path, flags):
    """B19: what to hand to open() for `path` only when it is a regular file. POSIX: a descriptor from os.open(path,
    flags | O_NONBLOCK | O_NOCTTY) that fstat says is a regular file, else it is closed and OSError is raised (a FIFO
    put in place of a state file, a lock file or a note would otherwise block the open until its other end appears;
    a device or a folder is refused too). Windows: the path itself, for a plain open (its file system has no FIFOs).
    The caller passes the descriptor straight to open() with a constant mode and encoding; open() then owns it (it is
    never closed twice)."""
    if os.name == "nt":
        return str(path)
    import stat
    fd = os.open(str(path), flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0), 0o666)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            import errno
            raise OSError(errno.EINVAL, "not a regular file", str(path))
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextlib.contextmanager
def lock(path, blocking=True, timeout=None):
    """Lock a sidecar file: yields True when held; False when non-blocking (or still held after `timeout`
    seconds). Blocking with no timeout waits as long as it takes. The lock file must be a regular file (or not exist
    yet): anything else, such as a FIFO, raises OSError at once (B19)."""
    fh = open(regular_source(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w", encoding="utf-8", newline="")
    try:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if acquire(fh, blocking and deadline is None):
                break
            if deadline is None or time.monotonic() >= deadline:
                yield False; return
            time.sleep(0.05)
        try:
            yield True
        finally:
            release(fh)
    finally:
        fh.close()


# ------------------------------------------------------------------ detached background jobs

DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP = 0x00000008, 0x00000200


def spawn_detached(argv, env=None):
    """Start a background job that outlives this hook and never holds its terminal or pipes."""
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if env is not None:
        kw["env"] = env
    if os.name == "nt":
        kw["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(argv, **kw)  # io: binary (no pipes: every stream is DEVNULL)


# ------------------------------------------------------------------ browser, tools, symlinks, secrets

def open_url(url):
    import webbrowser
    try:
        return webbrowser.open(url)
    except Exception:
        return False


def find_tool(name, posix_dirs=("/usr/bin", "/opt/homebrew/bin", "/usr/local/bin"), platform=None):
    """A tool from the usual system places on POSIX (not a PATH a project could shadow); on Windows from PATH
    through path_tool (absolute entries only, never the current folder). None when missing: never the bare name."""
    if system(platform) == "win32":
        return path_tool(name, platform)
    return shutil.which(name, path=":".join(posix_dirs))


def path_tool(name, platform=None):
    """Resolve a tool on PATH the safe way: only absolute PATH entries, never the current folder or a folder inside it
    (Windows searches the current folder first for a bare name, and an activated .venv/bin or node_modules/.bin is
    the project's), except that a session in home keeps ~/.local/bin and the like; PATHEXT on Windows.
    Returns an absolute path or None; callers never fall back to the bare name."""
    win = system(platform) == "win32"
    exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e] if win else [""]
    try:
        here = os.path.normcase(os.path.realpath(os.getcwd()))  # normcase: Windows paths ignore case
    except OSError:
        here = None
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    # inside the current folder (.venv/bin, node_modules/.bin, direnv) is the project's, not the system's; but when
    # the session runs in home (or above it), only the folder itself is skipped, or ~/.local/bin would be lost
    wide = here is not None and (home == here or home.startswith(here.rstrip(os.sep) + os.sep))
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d):
            continue
        real = os.path.normcase(os.path.realpath(d))
        if here and (real == here or (not wide and real.startswith(here.rstrip(os.sep) + os.sep))):
            continue
        for ext in exts:
            for cand in ((name + ext, name + ext.lower()) if win else (name,)):
                p = os.path.join(d, cand)
                if os.path.isfile(p) and (win or os.access(p, os.X_OK)):
                    return p
    return None


def harden_env(platform=None):
    """Windows: child processes started with a bare name must not look in the current folder first."""
    if system(platform) == "win32":
        os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")


harden_env()


_symlinks = {}


def symlinks_supported(folder, platform=None):
    """POSIX: always. Windows: only with Developer Mode or admin rights; probed once per folder by making a link."""
    if system(platform) != "win32":
        return True
    key = str(folder)
    if key not in _symlinks:
        import tempfile
        try:
            os.makedirs(folder, exist_ok=True)
            d = tempfile.mkdtemp(prefix=".mind-link-", dir=folder)
            try:
                os.symlink(d, os.path.join(d, "probe"), target_is_directory=True)
                _symlinks[key] = True
            finally:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            _symlinks[key] = False
    return _symlinks[key]


SYMLINK_HELP = ("Windows did not allow creating symbolic links, so the vault's links are skipped (memory, recall "
                "and capture still work). Turn on Developer Mode (Settings > System > For developers) or run once "
                "as administrator, then `mind sync`.")


def secret_store(platform=None):
    """Where secrets belong on this OS, for doctor and capture messages."""
    s = system(platform)
    if s == "darwin":
        return "the Keychain"
    if s == "win32":
        return "Windows Credential Manager (`cmdkey /generic:claude-mind/<name> /user:<you> /pass`, or PowerShell SecretManagement `Set-Secret`)"
    return "the system keyring (libsecret: `secret-tool store --label claude-mind/<name> service claude-mind name <name>`)"
