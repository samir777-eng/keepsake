"""Tests for the platform layer (Phase B2): dialogs per OS (subprocess mocked: no real dialog is ever shown),
terminal confirmation, file locks, detached jobs, browser, symlinks, secret advice."""
import atexit, io, os, re, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
os.environ["MIND_STATE_DIR"] = tempfile.mkdtemp(); atexit.register(shutil.rmtree, os.environ["MIND_STATE_DIR"], True)  # never the real state
sys.path.insert(0, str(Path(__file__).parent))
from test_mind import tmpdir  # noqa: E402
import mplatform

HOSTILE = ("He said \"don't\" — it's `rm -rf /` $(whoami) ${HOME} %PATH% %% \\n \\\\ back\\slash\n"
           "line 2 <b>bold</b> &amp; & <script>x</script> ' \" ; | && -- -e\n\tتاب عربي ✓ 🙂 é\u200d")


def done(rc=0, out=""):
    return subprocess.CompletedProcess([], rc, out, "")


class Run:
    """Records every subprocess.run call and answers with `result` (or raises it)."""
    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class Base(unittest.TestCase):
    def patch(self, target, value):
        p = mock.patch(target, value); p.start(); self.addCleanup(p.stop)

    def env(self, **kv):
        p = mock.patch.dict(os.environ, kv); p.start(); self.addCleanup(p.stop)

    def unset(self, *keys):
        for k in keys:
            if k in os.environ:
                self.env()  # snapshot first so cleanup restores it
                os.environ.pop(k)

    def run_with(self, result):
        r = Run(result)
        self.patch("mplatform.subprocess.run", r)
        return r


class TestMac(Base):
    def setUp(self):
        self.patch("mplatform.os.path.exists", lambda p: p == "/usr/bin/osascript")

    def test_exact_argv_and_env_unchanged_from_phase_a(self):
        r = self.run_with(done(0, "button returned:Save, gave up:false"))
        self.assertTrue(mplatform.confirm("Claude memory", HOSTILE, "Save", platform="darwin"))
        argv, kw = r.calls[0]
        self.assertEqual(argv, ["/usr/bin/osascript", "-e", "on run argv", "-e",
                                'display dialog (item 1 of argv) with title "Claude memory" buttons {"Cancel", "Save"} '
                                'default button "Cancel" cancel button "Cancel" giving up after 40', "-e", "end run",
                                "--", HOSTILE])
        self.assertEqual(kw["env"], {"PATH": "/usr/bin:/bin"})
        self.assertEqual(kw["timeout"], 45)
        self.assertNotIn("shell", kw)
        self.assertEqual(mplatform.last_reason(), "")

    def test_cancel_timeout_giveup_error_are_false(self):
        for res in (done(1, ""), done(0, "button returned:Save, gave up:true"), done(0, "button returned:Cancel"),
                    subprocess.TimeoutExpired("x", 45), OSError("boom"), RuntimeError("x")):
            self.run_with(res)
            self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="darwin"), res)

    def test_osascript_error_other_than_cancel_is_no_dialog(self):
        self.run_with(subprocess.CompletedProcess([], 1, "", "execution error: User canceled. (-128)"))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="darwin"))
        self.assertEqual(mplatform.last_reason(), "")
        self.run_with(subprocess.CompletedProcess([], 1, "", "execution error: No user interaction allowed. (-1713)"))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="darwin"))
        self.assertIn("-1713", mplatform.last_reason())

    def test_missing_osascript(self):
        self.patch("mplatform.os.path.exists", lambda p: False)
        r = self.run_with(done(0, "button returned:Save"))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="darwin"))
        self.assertEqual(r.calls, [])
        self.assertIn("osascript", mplatform.last_reason())

    def test_title_and_label_cannot_carry_script(self):
        r = self.run_with(done(0, 'button returned:Save" & x'))
        for title, label in (('x" & do shell script "id', "Save"), ("Claude memory", 'Save"}'), ("", "Save"),
                             ("Claude memory", "Sa\nve")):
            self.assertFalse(mplatform.confirm(title, "t", label, platform="darwin"))
        self.assertEqual(r.calls, [])


class TestLinux(Base):
    def setUp(self):
        self.env(DISPLAY=":0", HOME="/home/u", XAUTHORITY="/home/u/.Xauthority", SECRET_TOKEN="nope")
        self.unset("WAYLAND_DISPLAY", "LANG", "LC_ALL", "LC_MESSAGES", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                   "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE")

    def tools(self, *have):
        self.patch("mplatform.shutil.which", lambda n, **k: f"/usr/bin/{n}" if n in have else None)

    def test_zenity_argv_text_literal_no_shell(self):
        self.tools("zenity")
        r = self.run_with(done(0))
        self.assertTrue(mplatform.confirm("Claude memory", HOSTILE, "Save", platform="linux"))
        argv, kw = r.calls[0]
        self.assertEqual(argv, ["/usr/bin/zenity", "--text-info", "--title=Claude memory",
                                "--checkbox=I have read all of this and want to save", "--ok-label=Save",
                                "--cancel-label=Cancel", "--timeout=40", "--width=720", "--height=520"])
        self.assertEqual(kw["input"], HOSTILE)  # the text goes in on stdin: never an argument, no markup, no --html
        self.assertNotIn("stdin", kw)
        self.assertFalse(any("--html" in a or "--editable" in a or HOSTILE in a for a in argv))
        self.assertEqual(kw["env"], {"DISPLAY": ":0", "HOME": "/home/u", "XAUTHORITY": "/home/u/.Xauthority",
                                     "PATH": "/usr/local/bin:/usr/bin:/bin"})
        self.assertEqual(kw["timeout"], 45)
        self.assertNotIn("shell", kw)

    def test_zenity_cancel_and_timeout_codes(self):
        self.tools("zenity")
        for rc in (1, 5):  # Cancel / closed, timeout: a dialog was shown, the answer was no
            self.run_with(done(rc))
            self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
            self.assertEqual(mplatform.last_reason(), "")
        for rc in (-9, 255, 2):  # anything else: no dialog was shown (display gone, crash): say why
            r = self.run_with(subprocess.CompletedProcess([], rc, "", "cannot open display \x1b[31m"))
            self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
            self.assertIn("zenity", mplatform.last_reason()); self.assertNotIn("\x1b", mplatform.last_reason())

    def test_kdialog_is_never_used(self):  # its --yesno defaults to Yes (= Save) and cannot be changed
        self.tools("kdialog")
        self.patch("mplatform.tk_available", lambda: False)
        r = self.run_with(done(0))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
        self.assertEqual(r.calls, [])
        self.assertIn("zenity", mplatform.last_reason())
        self.assertNotIn("kdialog", Path(mplatform.__file__).read_text(encoding="utf-8").split("def _linux")[1].split("def ")[0])

    def tk(self):
        self.tools()
        self.patch("mplatform.tk_available", lambda: True)

    def test_tk_fallback_argv_env_and_answers(self):
        self.tk()
        r = self.run_with(done(0, "MIND-OK"))
        ltr = HOSTILE.replace("تاب عربي ", "")  # Tk refuses right-to-left text (own test)
        self.assertTrue(mplatform.confirm("Claude memory", ltr, "Delete", platform="linux"))
        argv, kw = r.calls[0]
        self.assertEqual(argv, [sys.executable, "-I", "-c", mplatform.TK_SCRIPT])
        self.assertEqual(kw["env"]["MIND_DIALOG_TEXT"], ltr)  # text via the environment, never the script
        self.assertEqual((kw["env"]["MIND_DIALOG_TITLE"], kw["env"]["MIND_DIALOG_OK"], kw["env"]["MIND_DIALOG_TIMEOUT"]),
                         ("Claude memory", "Delete", "40"))
        self.assertNotIn("SECRET_TOKEN", kw["env"])
        self.assertEqual(kw["timeout"], 45); self.assertNotIn("shell", kw)
        for res in (done(1, ""), done(0, ""), done(0, "OK"), subprocess.TimeoutExpired("tk", 45)):
            self.run_with(res)
            self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
            self.assertEqual(mplatform.last_reason(), "")
        self.run_with(subprocess.CompletedProcess([], 3, "", "TclError"))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
        self.assertIn("Tk", mplatform.last_reason())

    def test_tk_script_shows_everything_before_save(self):
        src = mplatform.TK_SCRIPT
        self.assertIn('"displaylines"', src)  # height from wrapped lines at the real width
        self.assertIn("tk.Scrollbar", src); self.assertIn("yscrollcommand=on_scroll", src)
        self.assertIn('state="disabled", command=lambda: close(True)', src)  # Save starts disabled
        self.assertIn('if float(last) >= 1.0', src)  # … until the end of the text has been on screen

    def test_tk_fits_the_screen_with_buttons_first(self):
        src = mplatform.TK_SCRIPT
        self.assertIn("winfo_screenheight()", src); self.assertIn('metrics("linespace")', src)
        self.assertLess(src.index('bar.pack(side="bottom"'), src.index("frame.pack("))  # buttons can't be squeezed out
        self.assertIn("root.geometry(", src)  # placed on screen

    def test_tk_refuses_right_to_left_text(self):
        self.tools(); self.patch("mplatform.tk_available", lambda: True)
        r = self.run_with(done(0, "MIND-OK"))
        for rtl in ("تاب عربي", "שלום"):
            self.assertFalse(mplatform.confirm("Claude memory", "claim " + rtl, "Save", platform="linux"))
            self.assertIn("right-to-left", mplatform.last_reason()); self.assertIn("mind decide", mplatform.last_reason())
        self.assertEqual(r.calls, [])
        self.tools("zenity")  # zenity (GTK) lays out right-to-left text: it is used
        self.assertTrue(mplatform.confirm("Claude memory", "claim تاب", "Save", platform="linux"))

    def test_text_over_the_dialog_cap_is_refused(self):
        self.tools("zenity")
        r = self.run_with(done(0))
        for plat in ("darwin", "linux", "win32"):
            self.assertFalse(mplatform.confirm("Claude memory", "x" * (mplatform.MAX_TEXT + 1), "Save", platform=plat))
            self.assertIn("too long", mplatform.last_reason())
            self.assertFalse(mplatform.confirm("Claude memory", "x\n" * (mplatform.MAX_LINES + 1), "Save", platform=plat))
        self.assertFalse(mplatform.tty_confirm("x" * (mplatform.MAX_TEXT + 1), "Save", code="a b c d",
                                               terminal=FakeTerm("a b c d\n")))
        self.assertEqual(r.calls, [])
        import mcapture
        self.assertGreaterEqual(mplatform.MAX_TEXT, mcapture.DIALOG_MAX + 100)  # mind's own cap always fits

    def test_tk_script_defaults_to_cancel(self):
        src = mplatform.TK_SCRIPT
        self.assertIn('default="active"', src.split("Cancel")[1].split("\n")[0])
        self.assertIn("cancel.focus_set()", src)
        self.assertIn("after(", src); self.assertIn("<Escape>", src); self.assertIn("WM_DELETE_WINDOW", src)
        self.assertIn('state="disabled"', src)
        compile(src, "tk", "exec")

    def test_wayland_only_is_enough(self):
        self.unset("DISPLAY"); self.env(WAYLAND_DISPLAY="wayland-0")
        self.tools("zenity")
        r = self.run_with(done(0))
        self.assertTrue(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
        self.assertEqual(r.calls[0][1]["env"]["WAYLAND_DISPLAY"], "wayland-0")

    def test_no_display_no_tool_nul_are_false_with_reason(self):
        self.tools("zenity")
        r = self.run_with(done(0))
        self.assertFalse(mplatform.confirm("Claude memory", "a\x00b", "Save", platform="linux"))
        self.assertEqual(mplatform.last_reason(), mplatform.CONTROL_REASON)
        self.tools(); self.patch("mplatform.tk_available", lambda: False)
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
        self.assertIn("zenity", mplatform.last_reason())
        self.tools("zenity"); self.unset("DISPLAY")
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="linux"))
        self.assertIn("graphical", mplatform.last_reason())
        self.assertEqual(r.calls, [])

    def test_other_posix_is_linux(self):
        self.assertEqual(mplatform.system("freebsd14"), "linux")


class TestWindowsScriptParses(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell not installed")
    def test_windows_script_parses(self):  # parse only, nothing runs (the form itself needs Windows)
        d = tmpdir(self); (d / "s.ps1").write_bytes(mplatform.WIN_SCRIPT.encode())
        (d / "check.ps1").write_bytes(("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile"
                                     "($args[0],[ref]$t,[ref]$e);$e.Count;$e | ForEach-Object { $_.Message }").encode())
        (d / "tmp").mkdir()  # pwsh's .NET runtime may keep a .dotnet folder in its temp dir: give it this test's own
        r = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File", str(d / "check.ps1"), str(d / "s.ps1")],
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, TMPDIR=str(d / "tmp")), encoding="utf-8")
        self.assertEqual(r.stdout.strip(), "0", r.stdout + r.stderr)


class TestWindows(Base):
    def setUp(self):
        self.env(SystemRoot=r"C:\Windows")
        self.exe = mplatform.powershell()
        self.patch("mplatform.os.path.exists", lambda p: p == self.exe)

    def test_constant_script_text_via_env(self):
        import base64
        r = self.run_with(done(0, "MIND-OK"))
        self.assertTrue(mplatform.confirm("Claude memory", HOSTILE, "Save", platform="win32"))
        argv, kw = r.calls[0]
        encoded = base64.b64encode(mplatform.WIN_SCRIPT.encode("utf-16-le")).decode("ascii")
        self.assertEqual(argv, [self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Sta",
                                "-EncodedCommand", encoded])  # the constant script, no command-line quoting at all
        self.assertTrue(self.exe.endswith(os.path.join("System32", "WindowsPowerShell", "v1.0", "powershell.exe")))
        self.assertNotIn("whoami", " ".join(argv))
        self.assertEqual(kw["env"]["MIND_DIALOG_TEXT"], HOSTILE)  # exactly the text: the OK button is labelled now
        self.assertEqual((kw["env"]["MIND_DIALOG_TITLE"], kw["env"]["MIND_DIALOG_OK"], kw["env"]["MIND_DIALOG_TIMEOUT"]),
                         ("Claude memory", "Save", "40"))
        self.assertEqual(kw["timeout"], 45)
        self.assertNotIn("shell", kw)

    def test_windows_form_script(self):
        src = mplatform.WIN_SCRIPT
        for part in ("System.Windows.Forms.TextBox", "$tb.Multiline=$true", "$tb.ReadOnly=$true",
                     "$tb.ScrollBars='Vertical'", "$tb.Text=($env:MIND_DIALOG_TEXT -replace",  # text only as data
                     "[System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea",
                     "System.Windows.Forms.CheckBox", "'I have read all of this and want to '+$env:MIND_DIALOG_OK.ToLower()",
                     "$ok.Enabled=$false", "$cb.Add_CheckedChanged({$ok.Enabled=$cb.Checked})",
                     "$f.AcceptButton=$cancel", "$f.CancelButton=$cancel", "System.Windows.Forms.Timer",
                     "[int]$env:MIND_DIALOG_TIMEOUT", "[Console]::Out.Write('MIND-OK');exit 0", "}catch{exit 3}",
                     "-and $cb.Checked"):
            self.assertIn(part, src, part)
        self.assertNotIn("Invoke-Expression", src); self.assertNotIn("iex", src.lower().split())
        self.assertNotIn("MessageBox", src)

    def test_failures_are_false(self):
        for res in (done(1, ""), done(0, ""), done(0, "OK"), subprocess.TimeoutExpired("ps", 45), OSError("x")):
            self.run_with(res)
            self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="win32"), res)

    def test_windows_script_error_is_no_dialog(self):
        self.run_with(done(1, ""))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="win32"))
        self.assertEqual(mplatform.last_reason(), "")
        self.run_with(subprocess.CompletedProcess([], 3, "", "Add-Type failed"))
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="win32"))
        self.assertIn("PowerShell", mplatform.last_reason())

    def test_missing_powershell_and_nul(self):
        r = self.run_with(done(0, "MIND-OK"))
        self.assertFalse(mplatform.confirm("Claude memory", "a\x00", "Save", platform="win32"))
        self.patch("mplatform.os.path.exists", lambda p: False)
        self.assertFalse(mplatform.confirm("Claude memory", "t", "Save", platform="win32"))
        self.assertIn("powershell", mplatform.last_reason().lower())
        self.assertEqual(r.calls, [])


CONTROLS = ("\x1b[2K\rSaved: nothing", "\x1b]0;x\x07", "a\rb", "a\x08b", "\x00", "\x7f", "\x9b2J", "\x0b", "\x0c", "\x85")


class TestControlCharacters(Base):
    """Terminal/VT control codes can make a terminal (or a VT console) show another sentence than the one saved."""
    def test_confirm_refuses_text_with_controls_on_every_os(self):
        r = self.run_with(done(0, "button returned:Save MIND-OK"))
        self.patch("mplatform.os.path.exists", lambda p: True)
        self.env(DISPLAY=":0")
        self.patch("mplatform.shutil.which", lambda n, **k: "/usr/bin/" + n)
        for plat in ("darwin", "linux", "win32"):
            for bad in CONTROLS:
                self.assertFalse(mplatform.confirm("Claude memory", "claim " + bad, "Save", platform=plat), (plat, bad))
                self.assertIn("control", mplatform.last_reason())
        self.assertEqual(r.calls, [])
        self.assertTrue(mplatform.confirm("Claude memory", "tab\tand\nnewline are fine", "Save", platform="darwin"))

    def test_format_characters_refused_too(self):  # defence in depth: capture already refuses them
        r = self.run_with(done(0, "button returned:Save"))
        self.patch("mplatform.os.path.exists", lambda p: True)
        for ch in ("\u202e", "\u2066", "\u200b", "\ufeff", "\u2060", "\u061c"):
            self.assertFalse(mplatform.confirm("Claude memory", "port " + ch + "4100", "Save", platform="darwin"), repr(ch))
            self.assertEqual(mplatform.last_reason(), mplatform.CONTROL_REASON)
            t = FakeTerm("a b c d\n")
            self.assertFalse(mplatform.tty_confirm("port " + ch + "4100", "Save", code="a b c d", terminal=t))
            self.assertEqual(t.out.getvalue(), "")
        self.assertEqual(r.calls, [])
        self.run_with(done(0, "button returned:Save"))
        self.assertTrue(mplatform.confirm("Claude memory", "Nadia\u200cs \u200d note", "Save", platform="darwin"))

    def test_unicode_line_separators_refused(self):
        r = self.run_with(done(0, "button returned:Save"))
        self.patch("mplatform.os.path.exists", lambda p: True)
        for ch in ("\u2028", "\u2029"):
            self.assertFalse(mplatform.confirm("Claude memory", "a" + ch + "b", "Save", platform="darwin"), repr(ch))
            self.assertEqual(mplatform.last_reason(), mplatform.CONTROL_REASON)
            t = FakeTerm("a b c d\n")
            self.assertFalse(mplatform.tty_confirm("a" + ch + "b", "Save", code="a b c d", terminal=t))
            self.assertEqual(t.out.getvalue(), "")
        self.assertEqual(r.calls, [])
        self.assertEqual(mplatform.line_count("a\u2028b\u2029c\nd"), 4)  # every kind of break counts for the cap

    def test_terminal_refuses_text_with_controls(self):
        for bad in CONTROLS:
            t = FakeTerm("a b c d\n")
            self.assertFalse(mplatform.tty_confirm("claim " + bad, "Save", code="a b c d", terminal=t))
            self.assertEqual(t.out.getvalue(), "")  # nothing drawn at all

    def test_capture_paths_reject_controls(self):
        import mcapture
        msg = "we decided the staging server moved to port 4100 and this is final"
        for ch in ("\x1b", "\x07", "\r", "\x08", "\x7f", "\x9b", "\x00"):
            c = {"op": "ADD", "type": "project", "scope": "global", "source": "user",
                 "claim": f"The staging server moved to port {ch}4100",
                 "evidence": {"line": 1, "quote": "the staging server moved to port 4100"}}
            self.assertFalse(mcapture.validate(c, [(1, "user", msg)])[0], repr(ch))
            qmsg = f"we decided the staging server moved to port {ch}4100 and this is final"
            c = {"op": "ADD", "type": "project", "scope": "global", "source": "user",
                 "claim": "The staging server moved to port 4100",
                 "evidence": {"line": 1, "quote": f"the staging server moved to port {ch}4100"}}
            self.assertFalse(mcapture.validate(c, [(1, "user", qmsg)])[0], repr(ch))
            self.assertTrue(mcapture._paragraph_problem("The staging server moved to port 4100", qmsg), repr(ch))
            if ch != "\r":  # an edited claim is made one line first, so a CR is just a line break there
                with self.assertRaises(ValueError):
                    mcapture.clean_claim(f"Staging moved to port {ch}4100")
        self.assertEqual(mcapture.format_controls("tab\tok\nnewline ok"), [])


class TestNoShellAnywhere(unittest.TestCase):
    def test_sources_never_use_a_shell(self):
        here = Path(__file__).parent
        for f in ("mplatform.py", "mind.py", "mindex.py", "mcapture.py", "mserve.py", "mstate.py", "mconfig.py", "guard.py"):
            p = here / f
            if p.exists():
                src = p.read_text(encoding="utf-8")
                self.assertFalse(re.search(r"shell\s*=\s*True|os\.system\(|os\.popen\(", src), f)


class TestPortableSources(unittest.TestCase):
    SOURCES = ("mind.py", "mindex.py", "mcapture.py", "mserve.py", "mstate.py", "mconfig.py")

    def src(self, f):
        return (Path(__file__).parent / f).read_text(encoding="utf-8")

    def test_no_direct_fcntl(self):
        for f in self.SOURCES:
            self.assertNotIn("fcntl", self.src(f), f)

    def test_no_posix_only_spawn(self):
        for f in self.SOURCES:
            self.assertNotIn("start_new_session", self.src(f), f)
            self.assertNotIn("subprocess.Popen", self.src(f), f)  # background jobs: mplatform.spawn_detached

    def test_no_hardcoded_mac_tools(self):
        for f in self.SOURCES:
            self.assertNotIn('"/usr/bin/open"', self.src(f), f)
            self.assertNotIn("/usr/bin/osascript", self.src(f), f)  # only mplatform knows the dialog tools
            self.assertNotIn('path="/usr/bin:', self.src(f), f)

    def test_text_io_names_utf8_and_writes_lf(self):
        """Windows below Python 3.15 reads and writes text in the ANSI code page and turns "\\n" into "\\r\\n" when
        writing: every text read names its encoding, every text write also passes newline (or writes bytes), and every
        subprocess text pipe names its encoding and errors. A mode the scan cannot read (not a constant), or a subprocess
        call that passes **kwargs, fails unless its line carries `# io: binary` (bytes, or not a file at all); os.popen,
        subprocess.getoutput and getstatusoutput are never used. Aliases count: `import subprocess as sp`,
        `from subprocess import run as r`, `from os import popen` are read as the module's own names."""
        here = Path(__file__).parent
        files = (sorted(p for p in here.glob("*.py") if not p.name.startswith("test_")) + [here / "scripts" / "make_public.py"]
                 + sorted((here / "bench").glob("*.py")))
        bad = self.text_io_findings([(str(f.relative_to(here)), f.read_text(encoding="utf-8")) for f in files])
        self.assertEqual(bad, [], "\n".join(bad))

    def test_the_text_io_check_sees_through_aliases(self):
        src = "\n".join(["import subprocess as sp", "from subprocess import run as r, getoutput, check_call",
                         "from os import popen", "import io as stdio", "",
                         'sp.run(["x"], text=True)', 'r(["x"], universal_newlines=True)', 'getoutput("x")',
                         'check_call(["x"], encoding="utf-8")', 'popen("x")', "stdio.TextIOWrapper(b)",
                         'sp.run(["x"], text=True, encoding="utf-8", errors="replace")', 'r(["x"])'])
        got = [line.split(": ", 1)[0] for line in self.text_io_findings([("x.py", src)])]
        self.assertEqual(sorted(got, key=lambda x: int(x.split(":")[1])), [f"x.py:{n}" for n in range(6, 12)])

    def text_io_findings(self, sources):
        """The text-I/O findings ("path:line: why") for [(path, source)]; see test_text_io_names_utf8_and_writes_lf."""
        import ast
        bad = []
        for rel, src in sources:
            lines = src.split("\n")
            tree = ast.parse(src)
            modules, names = {}, {}  # local alias -> module; local name -> (module, its own name)
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    for a in n.names:
                        modules[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
                elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                    for a in n.names:
                        names[a.asname or a.name] = (n.module, a.name)
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                fn, kws = n.func, {k.arg for k in n.keywords}
                name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
                base = getattr(getattr(fn, "value", None), "id", None)
                if isinstance(fn, ast.Attribute) and base in modules:
                    base = modules[base]
                elif isinstance(fn, ast.Name) and name in names:
                    base, name = names[name]
                marked = "# io: binary" in lines[n.lineno - 1]

                def mode_of(i, default):
                    m = [k.value for k in n.keywords if k.arg == "mode"] or n.args[i:i + 1]
                    return m[0].value if m and isinstance(m[0], ast.Constant) else default if not m else None

                def text_mode(mode, what):
                    if mode is None:
                        return None if marked else f"{what} with a mode the scan cannot read (mark `# io: binary`)"
                    if "b" in mode:
                        return None
                    if "encoding" not in kws:
                        return f"{what}({mode!r}) without encoding"
                    if set(mode) & set("wax+") and "newline" not in kws:
                        return f"{what}({mode!r}) without newline"
                    return None
                why = None
                if name == "read_text" and isinstance(fn, ast.Attribute) and "encoding" not in kws:
                    why = "read_text without encoding"
                elif name == "write_text" and isinstance(fn, ast.Attribute):
                    why = "write_text (no newline argument before 3.10: write bytes or open(..., newline=''))"
                elif name == "popen" and base == "os":
                    why = "os.popen (a shell, and a text pipe in the ANSI code page)"
                elif name in ("NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"):
                    why = text_mode(mode_of(1 if name == "SpooledTemporaryFile" else 0, "w+b"), name)
                elif name == "TextIOWrapper" and "encoding" not in kws:
                    why = "TextIOWrapper without encoding"
                elif name in ("open", "fdopen") and base not in ("os", "webbrowser", "tarfile", "mplatform") or \
                        (name == "fdopen" and base == "os"):
                    why = text_mode(mode_of(0 if isinstance(fn, ast.Attribute) and base not in ("io", "os") else 1, "r"),
                                    "open")
                elif name in ("getoutput", "getstatusoutput") and base == "subprocess":
                    why = f"subprocess.{name} (a shell, and text in the ANSI code page)"
                elif name in ("run", "check_output", "Popen", "call", "check_call") and \
                        (base == "subprocess" or name in ("check_output", "Popen")):
                    if None in kws and not ({"encoding", "errors"} <= kws or marked):  # **kw: text=True may be in it
                        why = f"{name}(**...) without encoding and errors (or `# io: binary` when it is never text)"
                    elif kws & {"text", "universal_newlines", "encoding"} and not {"encoding", "errors"} <= kws:
                        why = f"{name}(text=True) without encoding and errors"
                if why:
                    bad.append(f"{rel}:{n.lineno}: {why}")
        return bad

    def test_serve_opens_the_browser_portably(self):
        import mserve
        opened = []
        class Srv:
            def url(self): return "http://127.0.0.1:9/#t=x"
            def serve_forever(self): raise KeyboardInterrupt
            def server_close(self): opened.append("closed")
        with mock.patch("mserve.make_server", lambda cfg, port, **kw: Srv()), \
                mock.patch("mserve.server_lang", lambda lang=None: lang), \
                mock.patch("mplatform.open_url", lambda u: opened.append(u)), mock.patch("sys.stdout", io.StringIO()):
            mserve.main(None, 9, open_browser=True)
            mserve.main(None, 9, open_browser=False)
        self.assertEqual(opened, ["http://127.0.0.1:9/#t=x", "closed", "closed"])


class FakeTerm:
    """A terminal object as mplatform._terminal yields it: write(s) and readline(timeout) -> str or None."""
    def __init__(self, typed, timed_out=False):
        self.typed, self.timed_out, self.out = io.StringIO(typed), timed_out, io.StringIO()

    def write(self, s):
        self.out.write(s)

    def readline(self, timeout):
        return None if self.timed_out else self.typed.readline()

    def __call__(self):
        import contextlib
        @contextlib.contextmanager
        def cm():
            yield self
        return cm()


PTY_CHILD = """
import os, sys
sys.path.insert(0, %r)
import mplatform
ok = mplatform.tty_confirm("Save this to Claude's memory?\\n\\nCLAIM", "Save", timeout=%s)
os.write(1, ("\\nRESULT=%%s|%%s\\n" %% (ok, mplatform.last_reason())).encode())
"""


def pty_session(answer, timeout=10):
    """Run tty_confirm in a child whose controlling terminal is a real pty (the real /dev/tty path, no fake), read
    the code it prints, then type `answer(code)` (None = type nothing). Returns (child output, code)."""
    import pty, re, select
    pid, fd = pty.fork()
    if pid == 0:  # child: exec a clean interpreter so nothing of the test runner leaks in
        os.execv(sys.executable, [sys.executable, "-I", "-c", PTY_CHILD % (str(Path(__file__).parent), timeout)])
    buf, end = b"", time.time() + 20
    def pump(until):
        nonlocal buf
        while time.time() < end and not until(buf):
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                try:
                    d = os.read(fd, 4096)
                except OSError:
                    break
                if not d:
                    break
                buf += d
    pump(lambda b: b"> " in b)
    m = re.search(rb"type this code exactly: ([a-z ]+)\r?\n", buf)
    code = m.group(1).decode() if m else ""
    typed = answer(code)
    if typed is not None:
        os.write(fd, typed.encode() + b"\n")
    pump(lambda b: re.search(rb"RESULT=[^\r\n]*\r?\n", b) is not None)
    os.waitpid(pid, 0); os.close(fd)
    return buf.decode(errors="replace"), code


@unittest.skipIf(os.name == "nt", "pty is POSIX only")
class TestRealPty(unittest.TestCase):
    def test_right_code_saves(self):
        out, code = pty_session(lambda c: c.upper().replace(" ", "  "))
        self.assertEqual(len(code.split()), 4, out)
        self.assertIn("CLAIM", out); self.assertIn("RESULT=True|", out)

    def test_wrong_code_cancels(self):
        out, code = pty_session(lambda c: "cobalt river zebra wizard" if c != "cobalt river zebra wizard" else "x")
        self.assertIn("RESULT=False|", out); self.assertIn("cancelled: nothing saved", out)

    def test_timeout_cancels(self):
        out, _ = pty_session(lambda c: None, timeout=1)
        self.assertIn("RESULT=False|", out); self.assertIn("timed out", out)


class TestTty(Base):
    def test_code_shown_on_terminal_not_stdout(self):
        t = FakeTerm("Cobalt  river ZEBRA wizard\n")
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            ok = mplatform.tty_confirm(HOSTILE, "Save", code="cobalt river zebra wizard", terminal=t)
        self.assertTrue(ok)
        self.assertIn(HOSTILE, t.out.getvalue())
        self.assertIn("cobalt river zebra wizard", t.out.getvalue())
        self.assertEqual(buf.getvalue(), "")

    def test_wrong_empty_or_eof_cancels(self):
        for typed in ("cobalt river zebra\n", "\n", "", "yes\n"):
            self.assertFalse(mplatform.tty_confirm("t", "Save", code="cobalt river zebra wizard", terminal=FakeTerm(typed)))

    def test_timeout_cancels(self):
        self.assertFalse(mplatform.tty_confirm("t", "Save", code="a b c d", terminal=FakeTerm("a b c d\n", timed_out=True)))

    def test_no_terminal(self):
        import contextlib
        @contextlib.contextmanager
        def none():
            yield None
        self.assertFalse(mplatform.tty_confirm("t", "Save", terminal=none))
        self.assertIn("terminal", mplatform.last_reason())

    def test_windows_hidden_or_absent_console_refuses(self):
        with mock.patch("mplatform._win_console_visible", lambda: False):
            with mplatform._terminal("win32") as t:
                self.assertIsNone(t)

    def test_windows_console_reads_keys_until_enter_or_deadline(self):
        keys = list("ab\x08c\r")
        fake = mock.MagicMock()
        fake.kbhit = lambda: bool(keys)
        fake.getwch = lambda: keys.pop(0)
        con = mplatform._WinConsole.__new__(mplatform._WinConsole)
        con.msvcrt, con.fout = fake, io.StringIO()
        self.assertEqual(con.readline(5), "ac")
        t0 = time.monotonic()
        self.assertIsNone(con.readline(0.3))  # nothing typed: the deadline cancels
        self.assertGreaterEqual(time.monotonic() - t0, 0.3)
        keys[:] = list("ab\x03")
        self.assertIsNone(con.readline(5))  # Ctrl+C cancels

    def test_real_dev_tty_absent_in_a_new_session(self):
        if os.name == "nt":
            self.skipTest("POSIX only")
        code = ("import sys; sys.path.insert(0, %r); import mplatform; "
                "print(mplatform.tty_confirm('t', 'Save', timeout=1), mplatform.last_reason())" % str(Path(__file__).parent))
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=20,
                           start_new_session=True, stdin=subprocess.DEVNULL, encoding="utf-8")  # like a tool process: no terminal
        self.assertTrue(r.stdout.startswith("False no controlling terminal"), r.stdout + r.stderr)

    def test_codes_are_random_four_words(self):
        codes = {mplatform.code_words() for _ in range(50)}
        self.assertGreater(len(codes), 45)
        self.assertTrue(all(len(c.split()) == 4 for c in codes))
        self.assertGreaterEqual(len(set(mplatform.WORDS)), 256)


class TestLock(unittest.TestCase):
    def setUp(self):
        self.p = tmpdir(self) / "x.lock"

    def test_nonblocking_and_deadline(self):
        with mplatform.lock(self.p) as held:
            self.assertTrue(held)
            r = subprocess.run([sys.executable, "-I", "-c",
                                "import sys,time; sys.path.insert(0,%r); import mplatform\n"
                                "with mplatform.lock(%r, blocking=False) as a: print(a)\n"
                                "t=time.monotonic()\n"
                                "with mplatform.lock(%r, timeout=0.3) as b: print(b, round(time.monotonic()-t,1)>=0.3)"
                                % (str(Path(__file__).parent), str(self.p), str(self.p))],
                               capture_output=True, text=True, timeout=20, encoding="utf-8")
            self.assertEqual(r.stdout.split(), ["False", "False", "True"], r.stderr)
        with mplatform.lock(self.p, blocking=False) as again:
            self.assertTrue(again)

    def test_blocking_waits_for_release(self):
        with mplatform.lock(self.p):
            pr = subprocess.Popen([sys.executable, "-I", "-c",
                                   "import sys; sys.path.insert(0,%r); import mplatform\n"
                                   "with mplatform.lock(%r) as ok: print(ok)" % (str(Path(__file__).parent), str(self.p))],
                                  stdout=subprocess.PIPE, text=True, encoding="utf-8")
            time.sleep(0.3)
            self.assertIsNone(pr.poll())
        self.assertEqual(pr.communicate(timeout=20)[0].strip(), "True")

    def test_windows_branch_uses_msvcrt(self):
        calls = []
        fake = mock.MagicMock(LK_NBLCK=2, LK_UNLCK=0)
        state = {"n": 0}
        def locking(fd, mode, n):
            calls.append((mode, n))
            if mode == 2 and state["n"] < 2:
                state["n"] += 1
                raise OSError("held")
        fake.locking = locking
        with mock.patch.dict(sys.modules, {"msvcrt": fake}), mock.patch("mplatform.os.name", "nt"):
            with mplatform.lock(self.p, blocking=False) as a:
                self.assertFalse(a)
            with mplatform.lock(self.p) as b:  # blocking: retries until free
                self.assertTrue(b)
        self.assertEqual(calls, [(2, 1), (2, 1), (2, 1), (0, 1)])


class TestSpawn(Base):
    def test_posix_new_session(self):
        seen = []
        self.patch("mplatform.subprocess.Popen", lambda argv, **kw: seen.append((argv, kw)))
        with mock.patch("mplatform.os.name", "posix"):
            mplatform.spawn_detached(["py", "x"])
            mplatform.spawn_detached(["py", "y"], env={"A": "1"})
        self.assertEqual(seen[0], (["py", "x"], dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                      stderr=subprocess.DEVNULL, start_new_session=True)))
        self.assertEqual(seen[1][1]["env"], {"A": "1"})

    def test_windows_detached_flags(self):
        seen = []
        self.patch("mplatform.subprocess.Popen", lambda argv, **kw: seen.append(kw))
        with mock.patch("mplatform.os.name", "nt"):
            mplatform.spawn_detached(["py"])
        self.assertEqual(seen[0]["creationflags"], 0x8 | 0x200)
        self.assertNotIn("start_new_session", seen[0])


class TestMisc(Base):
    def test_open_url_uses_webbrowser(self):
        import webbrowser
        seen = []
        with mock.patch.object(webbrowser, "open", lambda u: seen.append(u) or True):
            self.assertTrue(mplatform.open_url("http://127.0.0.1:1/#t=x"))
        self.assertEqual(seen, ["http://127.0.0.1:1/#t=x"])
        with mock.patch.object(webbrowser, "open", mock.Mock(side_effect=RuntimeError)):
            self.assertFalse(mplatform.open_url("http://x"))

    def test_secret_store_per_os(self):
        self.assertEqual(mplatform.secret_store("darwin"), "the Keychain")
        self.assertIn("secret-tool", mplatform.secret_store("linux"))
        self.assertIn("cmdkey", mplatform.secret_store("win32"))
        self.assertIn("SecretManagement", mplatform.secret_store("win32"))

    def test_symlinks_probe(self):
        d = str(tmpdir(self))
        self.assertTrue(mplatform.symlinks_supported(d, platform="darwin"))
        mplatform._symlinks.clear()
        with mock.patch("mplatform.os.symlink", mock.Mock(side_effect=OSError(1314, "privilege not held"))):
            self.assertFalse(mplatform.symlinks_supported(d, platform="win32"))
        self.assertEqual(os.listdir(d), [])  # the probe leaves nothing behind
        mplatform._symlinks.clear()
        if os.name != "nt":
            self.assertTrue(mplatform.symlinks_supported(d, platform="win32"))
        mplatform._symlinks.clear()

    def test_path_tool_skips_relative_entries_and_the_current_folder(self):  # the POSIX rules (no PATHEXT), on any OS
        root = tmpdir(self)
        for d in ("repo", "repo/bin", "sys"):
            (root / d).mkdir(parents=True, exist_ok=True)
        for f in ("repo/claude", "repo/bin/claude", "sys/claude"):
            (root / f).write_bytes("#!/bin/sh\n".encode()); (root / f).chmod(0o755)
        old = os.getcwd()
        os.chdir(root / "repo"); self.addCleanup(os.chdir, old)
        path = os.pathsep.join(["", ".", "bin", str(root / "repo"), str(root / "sys")])
        with mock.patch.dict(os.environ, {"PATH": path}):
            self.assertEqual(mplatform.path_tool("claude", platform="linux"), str(root / "sys" / "claude"))
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["bin", str(root / "repo")])}):
            self.assertIsNone(mplatform.path_tool("claude", platform="linux"))  # never the bare name, never the current folder

    def test_path_tool_skips_folders_inside_the_current_folder(self):
        root = tmpdir(self).resolve()
        for d in ("repo/.venv/bin", "repo/node_modules/.bin", "sys"):
            (root / d).mkdir(parents=True)
            (root / d / "claude").write_bytes("#!/bin/sh\n".encode()); (root / d / "claude").chmod(0o755)
        old = os.getcwd(); os.chdir(root / "repo"); self.addCleanup(os.chdir, old)
        path = os.pathsep.join([str(root / "repo/.venv/bin"), str(root / "repo/node_modules/.bin"), str(root / "sys")])
        with mock.patch.dict(os.environ, {"PATH": path}):
            self.assertEqual(mplatform.path_tool("claude", platform="linux"), str(root / "sys" / "claude"))

    def test_path_tool_from_home_or_root_still_finds_user_tools(self):
        home = tmpdir(self).resolve()
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/claude").write_bytes("#!/bin/sh\n".encode()); (home / ".local/bin/claude").chmod(0o755)
        old = os.getcwd(); self.addCleanup(os.chdir, old)
        with mock.patch.dict(os.environ, {"PATH": str(home / ".local/bin"), "HOME": str(home), "USERPROFILE": str(home)}):
            for cwd in (home, Path("/")):  # a session in ~ (or /) must not lose ~/.local/bin, but never cwd itself
                os.chdir(cwd)
                self.assertEqual(mplatform.path_tool("claude", platform="linux"), str(home / ".local/bin/claude"), cwd)

    def test_windows_path_tool_uses_pathext_and_no_current_folder(self):
        root = tmpdir(self); (root / "git").mkdir(); (root / "cwd").mkdir()
        (root / "git" / "git.EXE").write_bytes("x".encode()); (root / "cwd" / "git.bat").write_bytes("x".encode())
        old = os.getcwd(); os.chdir(root / "cwd"); self.addCleanup(os.chdir, old)
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([str(root / "cwd"), str(root / "git")]),
                                          "PATHEXT": ".COM;.EXE;.BAT;.CMD"}):
            self.assertEqual(mplatform.path_tool("git", platform="win32"), str(root / "git" / "git.EXE"))
            self.assertEqual(mplatform.find_tool("git", platform="win32"), str(root / "git" / "git.EXE"))

    def test_windows_children_never_search_the_current_folder(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NoDefaultCurrentDirectoryInExePath", None)
            mplatform.harden_env(platform="darwin")
            self.assertNotIn("NoDefaultCurrentDirectoryInExePath", os.environ)
            mplatform.harden_env(platform="win32")
            self.assertEqual(os.environ["NoDefaultCurrentDirectoryInExePath"], "1")

    def test_missing_git_skips_with_a_reason(self):
        import mind
        with mock.patch("mind.GIT", None):
            self.assertEqual(mind.commits(mind.Config(vault=None, projects=Path("/nope"), repos=Path("/nope"),
                                                      remember=Path("/nope"), home_slug="x"), "alpha"), [])
            cfg = mind.Config(vault=None, projects=tmpdir(self), repos=Path("/nope"),
                              remember=Path("/nope"), home_slug="x", backup=tmpdir(self) / "b")
            with self.assertRaises(RuntimeError) as e:
                mind.commit_backup(cfg, [])
            self.assertIn("git", str(e.exception))
            self.assertFalse((cfg.backup / ".git").exists())

    def test_capture_llm_needs_a_resolved_claude(self):
        import mcapture
        with mock.patch("mplatform.path_tool", lambda n, platform=None: None), \
                mock.patch("mcapture.subprocess.run", mock.Mock(side_effect=AssertionError("must not run"))):
            with self.assertRaises(RuntimeError) as e:
                mcapture.claude_llm("p", "x")
        self.assertIn("claude", str(e.exception))

    def test_find_tool(self):
        with mock.patch("mplatform.shutil.which", lambda n, path=None: path):
            self.assertEqual(mplatform.find_tool("git", platform="linux"), "/usr/bin:/opt/homebrew/bin:/usr/local/bin")

    def test_dialog_name(self):
        self.assertEqual(mplatform.dialog_name("darwin"), "Mac dialog")
        self.assertEqual(mplatform.dialog_name("linux"), "dialog")


class TestSlug(unittest.TestCase):
    """Claude Code's project folder name: every non-alphanumeric character becomes '-', on every OS."""
    def test_slugs(self):
        import mconfig, mind
        from pathlib import PurePosixPath, PureWindowsPath
        self.assertEqual(mconfig.slug(PurePosixPath("/Users/lina/Work/Projects")), "-Users-lina-Work-Projects")
        self.assertEqual(mconfig.slug(PurePosixPath("/home/lina/my.repo_x")), "-home-lina-my-repo-x")
        self.assertEqual(mconfig.slug(PureWindowsPath(r"C:\Users\Lina\code")), "C--Users-Lina-code")
        self.assertEqual(mconfig.slug("/Users/s/Nadia's Vault"), "-Users-s-Nadia-s-Vault")
        self.assertEqual(mconfig.slug("/x/مشروع"), "-x------")  # like Claude Code: non-ASCII letters too
        home = mconfig.slug(PureWindowsPath(r"C:\Users\Lina"))
        roots = [PureWindowsPath(r"C:\Users\Lina\code")]
        self.assertEqual(mind.project_name("C--Users-Lina-code-keepsake", home, roots), "keepsake")
        self.assertEqual(mind.project_name("C--Users-Lina-Documents-notes", home, roots), "Documents-notes")


from test_mind import Base as VaultBase  # noqa: E402


class TestVaultWithoutSymlinks(VaultBase):
    """Windows without Developer Mode: no symlinks. Sync skips the links cleanly; doctor explains."""
    def test_sync_skips_links_and_logs_nothing(self):
        import mind
        made = []
        with mock.patch("mplatform.symlinks_supported", lambda folder, platform=None: False), \
                mock.patch("pathlib.Path.symlink_to", lambda *a, **k: made.append(a)), mock.patch("sys.stderr", io.StringIO()) as err, mock.patch("sys.stdout", io.StringIO()):
            mind.sync(self.cfg)
            mind.sync(self.cfg, quiet=True)
            issues = mind.doctor(self.cfg, health=False)
        self.assertEqual(made, [])
        self.assertEqual(err.getvalue(), "")
        self.assertFalse((self.cfg.vault / mind.LOG).exists())
        self.assertFalse(os.path.lexists(self.cfg.vault / "02 - Memory/Global"))
        self.assertTrue((self.cfg.vault / "04 - Work/Status Board.md").exists())  # the rest of sync still runs
        self.assertIn(("warn", "vault: " + mplatform.SYMLINK_HELP), issues)

    def test_with_symlinks_nothing_changes(self):
        import mind
        mind.sync(self.cfg, quiet=True)
        self.assertTrue((self.cfg.vault / "02 - Memory/Global").is_symlink())
        self.assertFalse(any("Developer Mode" in m for _, m in mind.doctor(self.cfg, health=False)))


# ------------------------------------------------------------------ wiring: every dialog caller goes through mplatform

from test_phase_a import InboxBase, cand  # noqa: E402
import mcapture  # noqa: E402


LINUX = mock.patch("mplatform.sys.platform", "linux")


class TestWiring(InboxBase):
    def test_decide_refuses_on_macos(self):
        cid = self.inbox.add(cand())
        shown = []
        with mock.patch.dict(os.environ, {"CLAUDECODE": ""}), mock.patch("mplatform.sys.platform", "darwin"), \
                mock.patch("mplatform.tty_confirm", lambda *a, **k: shown.append(a) or True):
            with self.assertRaises(mcapture.NeedsUser) as e:
                mcapture.decide_in_terminal(self.cfg, self.inbox, cid)
        self.assertEqual(shown, []); self.assertIn("memory accept", str(e.exception))
        self.assertEqual(self.inbox.get(cid)["status"], "pending")

    def test_decide_applies_the_dialog_size_cap(self):
        cid = self.inbox.add(cand())
        shown = []
        with mock.patch.dict(os.environ, {"CLAUDECODE": ""}), LINUX, mock.patch("mcapture._too_long", lambda t: True), \
                mock.patch("mplatform.tty_confirm", lambda *a, **k: shown.append(a) or True):
            with self.assertRaises(mcapture.DialogTooLong):
                mcapture.decide_in_terminal(self.cfg, self.inbox, cid)
        self.assertEqual(shown, []); self.assertEqual(self.inbox.get(cid)["status"], "pending")

    def test_mac_confirm_is_a_thin_wrapper(self):
        seen = []
        with mock.patch("mplatform.confirm", lambda *a, **k: seen.append((a, k)) or True):
            self.assertTrue(mcapture.mac_confirm(None, HOSTILE, "Delete"))
            self.assertTrue(mcapture.mac_confirm_batch([cand()], "save"))
        self.assertEqual(seen[0], (("Claude memory", HOSTILE, "Delete"), {"timeout": 40}))
        self.assertEqual(seen[1][0][2], "Save")
        with self.assertRaises(ValueError):
            mcapture.mac_confirm(None, "t", "Pwn")

    def test_cancelled_dialog_message_unchanged_on_mac(self):
        cid = self.inbox.add(cand())
        cancel = subprocess.CompletedProcess([], 1, "", "execution error: User canceled. (-128)")
        with mock.patch("mplatform.subprocess.run", lambda *a, **k: cancel), \
                mock.patch("mplatform.os.path.exists", lambda p: True), mock.patch("mplatform.sys.platform", "darwin"):
            out = mcapture.prompt_decision(self.cfg, self.inbox, f"memory accept {cid}")
        self.assertEqual(out, f"mind inbox: #{cid} not confirmed in the Mac dialog, nothing saved")
        self.assertEqual(self.inbox.get(cid)["status"], "pending")

    def test_no_gui_says_why_and_offers_the_terminal(self):
        cid = self.inbox.add(cand())
        run = Run(done(0))
        with mock.patch("mplatform.subprocess.run", run), mock.patch("mplatform.sys.platform", "linux"), \
                mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            out = mcapture.prompt_decision(self.cfg, self.inbox, f"memory accept {cid}")
            with self.assertRaises(mcapture.NeedsUser) as e:
                mcapture.accept(self.cfg, self.inbox, cid)
        self.assertEqual(run.calls, [])
        self.assertIn("no graphical session", out); self.assertIn(f"mind decide {cid}", out)
        self.assertIn(f"mind decide {cid}", str(e.exception))
        self.assertEqual(self.inbox.get(cid)["status"], "pending")

    def test_decide_in_terminal_saves_only_with_the_code(self):
        cid = self.inbox.add(cand())
        seen = []
        def tty(text, label, **kw):
            seen.append((text, label)); return False
        with mock.patch.dict(os.environ, {"CLAUDECODE": ""}), mock.patch("mplatform.tty_confirm", tty), LINUX:
            with self.assertRaises(mcapture.NeedsUser):
                mcapture.decide_in_terminal(self.cfg, self.inbox, cid)
        self.assertEqual(self.inbox.get(cid)["status"], "pending")
        self.assertTrue(seen[0][0].startswith("Save this to Claude's memory?")); self.assertEqual(seen[0][1], "Save")
        self.assertIn("Staging server is on port 4100", seen[0][0])
        with mock.patch.dict(os.environ, {"CLAUDECODE": ""}), mock.patch("mplatform.tty_confirm", lambda *a, **k: True), LINUX:
            path = mcapture.decide_in_terminal(self.cfg, self.inbox, cid)
        self.assertTrue(Path(path).exists()); self.assertEqual(self.inbox.get(cid)["status"], "accepted")

    def test_decide_refuses_inside_claude_code(self):
        cid = self.inbox.add(cand())
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), mock.patch("mplatform.tty_confirm", lambda *a, **k: True), LINUX:
            with self.assertRaises(mcapture.NeedsUser) as e:
                mcapture.decide_in_terminal(self.cfg, self.inbox, cid)
        self.assertIn("own terminal", str(e.exception))
        self.assertEqual(self.inbox.get(cid)["status"], "pending")

    def test_decide_cli_without_terminal_saves_nothing(self):
        cid = self.inbox.add(cand())
        code = ("import sys, os; sys.path.insert(0, %r); os.environ.pop('CLAUDECODE', None); import mind, mcapture, mplatform; mplatform.sys.platform = 'linux'; "
                "mcapture.inbox_for = lambda cfg: mcapture.Inbox(%r); mind.main(['decide', %r])"
                % (str(Path(__file__).parent), str(self.inbox.path), str(cid)))
        env = {**os.environ, "MIND_STATE_DIR": str(self.state)}
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30,
                           start_new_session=True, stdin=subprocess.DEVNULL, env=env, encoding="utf-8")
        self.assertIn("no controlling terminal", r.stdout + r.stderr)
        self.assertEqual(mcapture.Inbox(self.inbox.path).get(cid)["status"], "pending")

    def help_text(self, platform, *argv):  # B19: CLI help, whitespace-normalised (argparse wraps it)
        import mind
        out = io.StringIO()
        with mock.patch("mplatform.sys.platform", platform), mock.patch("sys.stdout", out), \
                mock.patch.dict(os.environ, {"COLUMNS": "200"}):
            with self.assertRaises(SystemExit):
                mind.main(list(argv) + ["--help"])
        return " ".join(out.getvalue().split())

    MAC_HELP = ("approve every current note again (your own terminal, after a Mac dialog)",
                "approve waiting note N (`mind waiting`) after a Mac dialog",
                "delete a memory note (Mac dialog; undo for 30 days)")

    def test_cli_help_says_dialog_off_macos_and_is_unchanged_on_macos(self):  # B19 item 4
        mac, linux, win = (self.help_text(p) for p in ("darwin", "linux", "win32"))
        for h in self.MAC_HELP:
            self.assertIn(h, mac)
        for off in (linux, win):
            self.assertNotIn("Mac", off)
            self.assertIn("approve every current note again (your own terminal, after a dialog)", off)
            self.assertIn("approve waiting note N (`mind waiting`) after a dialog", off)
            self.assertIn("delete a memory note (dialog; undo for 30 days)", off)
        self.assertIn("approve a tool after a Mac dialog that shows its exact text (your own terminal)",
                      self.help_text("darwin", "tools"))
        self.assertIn("approve a tool after a dialog that shows its exact text (your own terminal)",
                      self.help_text("linux", "tools"))

    def test_serve_says_this_computer_off_macos(self):  # B19 item 4
        import mserve
        class Srv:
            def url(self): return "http://127.0.0.1:9/#t=x"
            def serve_forever(self): raise KeyboardInterrupt
            def server_close(self): pass
        said = {}
        for platform in ("darwin", "linux", "win32"):
            out = io.StringIO()
            with mock.patch("mserve.make_server", lambda cfg, port, **kw: Srv()), \
                    mock.patch("mserve.server_lang", lambda lang=None: lang), mock.patch("mplatform.sys.platform", platform), \
                    mock.patch("sys.stdout", out):
                mserve.main(None, 9, open_browser=False)
            said[platform] = out.getvalue()
        self.assertIn("\n(only this Mac can open it; the link works until you stop the server with Ctrl+C)", said["darwin"])
        for p in ("linux", "win32"):
            self.assertIn("\n(only this computer can open it; the link works until you stop the server with Ctrl+C)",
                          said[p])

    def test_edit_cancel_names_the_dialog_by_platform(self):  # B19 item 4
        note = self.g / "b19-edit.md"
        old = "---\nname: b19-edit\ndescription: a note to edit\nmetadata:\n  type: project\n---\n\nbody\n"
        note.write_bytes(old.encode())
        msgs = {}
        for platform in ("darwin", "linux"):
            with mock.patch("mplatform.sys.platform", platform), self.assertRaises(mcapture.NeedsUser) as e:
                mcapture.edit_note(self.cfg, note, old + "more\n", mcapture.sha(old), confirm=lambda info: False,
                                   state_dir=self.state)
            msgs[platform] = str(e.exception)
        self.assertTrue(msgs["darwin"].endswith("did not click Save in the Mac dialog"), msgs["darwin"])
        self.assertTrue(msgs["linux"].endswith("did not click Save in the dialog"), msgs["linux"])
        self.assertNotIn("Mac", msgs["linux"])
        self.assertEqual(note.read_text(encoding="utf-8"), old)

    def test_secret_advice_names_the_os_store(self):
        import mind
        secret = "token: ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
        note = self.cfg.global_memory / "leaky.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        text = "---\nname: leaky\ndescription: x\nmetadata:\n  type: project\n---\n\n" + secret + "\n"
        note.write_bytes(text.encode())
        for plat, want in (("darwin", "move it to the Keychain and keep a pointer"), ("linux", "secret-tool store"),
                           ("win32", "cmdkey /generic:")):
            with mock.patch("mplatform.sys.platform", plat):
                msgs = " ".join(m for _, m in mind.doctor(self.cfg, health=False) if "secret-looking" in m)
                self.assertIn(want, msgs, plat)
                with self.assertRaises(ValueError) as e:
                    mcapture.edit_note(self.cfg, note, text, text, confirm=lambda *a: True)
                self.assertIn(want.split(" and ")[0].replace("move it to ", ""), str(e.exception), plat)

    def test_forget_dialog_draws_hidden_characters_instead_of_refusing(self):
        g = self.cfg.global_memory; g.mkdir(parents=True, exist_ok=True)
        note = g / "odd.md"
        note.write_bytes("---\nname: odd\ndescription: port \u202e4100 \x1b[2K done\nmetadata:\n  type: project\n---\n\nx\n".encode())
        (g / "MEMORY.md").write_bytes("# Memory\n- [Odd](odd.md) — odd\n".encode())
        seen = []
        with mock.patch("mcapture.mac_confirm", lambda info, text=None, button="Save": seen.append(text) or False):
            with self.assertRaises(mcapture.NeedsUser):
                mcapture.forget(self.cfg, "odd", state_dir=self.state)
        self.assertEqual(mplatform._refusal(seen[0]), "")
        self.assertIn("<U+202E>", seen[0]); self.assertIn("<U+001B>", seen[0])

    def test_forget_without_gui_names_the_reason(self):
        with mock.patch("mplatform.sys.platform", "linux"), mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.assertFalse(mcapture.mac_confirm(None, "t", "Delete"))
            self.assertEqual(mcapture._why(), " (no dialog could be shown: no graphical session (DISPLAY / WAYLAND_DISPLAY not set))")
            self.assertEqual(mcapture._dialog(), "dialog")


# ------------------------------------------------------------------ B24: the scrolling approval dialog (scroll=True)

GROUP_TEXT = ("Approve 2 memory notes written outside keepsake?\n\n#1 of 2 · waiting #1 · plain · project global · new note, "
              "whole text\n| first line\n| تاب عربي ✓\n\n#2 of 2 · waiting #3 · other · project global · changed since you "
              "approved it\n@ line 2\n- old 12-hour\n+ new 24-hour\n\nEnd of the 2 notes.")


def bdone(rc=0, out=b"", err=b""):
    return subprocess.CompletedProcess([], rc, out, err)


class TestScrollMac(Base):
    def setUp(self):
        self.patch("mplatform.os.path.exists", lambda p: p == "/usr/bin/osascript")

    def ok(self, text):
        return bdone(0, ("MIND-OK\n" + text + "\n").encode("utf-8"))

    def test_scroll_mac_argv_and_env(self):  # 27
        r = self.run_with(self.ok(HOSTILE))
        self.assertTrue(mplatform.confirm("Approve 3 notes", HOSTILE, "Approve", timeout=600, platform="darwin", scroll=True))
        argv, kw = r.calls[0]
        self.assertEqual(argv, ["/usr/bin/osascript", "-l", "JavaScript", "-e", mplatform.MAC_SCROLL_SCRIPT])
        self.assertEqual(kw["env"], {"PATH": "/usr/bin:/bin", "MIND_DIALOG_TEXT": HOSTILE, "MIND_DIALOG_TITLE": "Approve 3 notes",
                                     "MIND_DIALOG_OK": "Approve", "MIND_DIALOG_TIMEOUT": "600"})
        for a in argv:
            self.assertNotIn(HOSTILE, a); self.assertNotIn("Approve 3 notes", a)
        self.assertNotIn('"Approve"', mplatform.MAC_SCROLL_SCRIPT)  # the label comes from the environment
        self.assertEqual(kw["timeout"], 605)
        self.assertNotIn("shell", kw)
        self.assertEqual(mplatform.last_reason(), "")

    def test_scroll_mac_answers(self):  # 28
        t = GROUP_TEXT
        self.run_with(self.ok(t))
        self.assertTrue(mplatform.confirm("Approve 2 notes", t, "Approve", platform="darwin", scroll=True))
        for other in (t + "x", t[:-1], "MIND-OK\n" + t, t.replace("24-hour", "12-hour")):
            self.run_with(self.ok(other))
            self.assertFalse(mplatform.confirm("Approve 2 notes", t, "Approve", platform="darwin", scroll=True), other[-20:])
            self.assertIn("different text", mplatform.last_reason())
        self.run_with(bdone(0, ("MIND-OK\n" + t).encode("utf-8")))  # no final newline: not the exact echo
        self.assertFalse(mplatform.confirm("Approve 2 notes", t, "Approve", platform="darwin", scroll=True))
        self.run_with(bdone(0, b"MIND-NO\n"))
        self.assertFalse(mplatform.confirm("Approve 2 notes", t, "Approve", platform="darwin", scroll=True))
        self.assertEqual(mplatform.last_reason(), "")
        self.run_with(bdone(1, b"", b"execution error: Error: boom (-2700)"))
        self.assertFalse(mplatform.confirm("Approve 2 notes", t, "Approve", platform="darwin", scroll=True))
        self.assertIn("osascript failed", mplatform.last_reason())
        for res in (subprocess.TimeoutExpired("osascript", 45), OSError("x"), bdone(0, b"\xff\xfe"), bdone(0, b"")):
            self.run_with(res)
            self.assertFalse(mplatform.confirm("Approve 2 notes", t, "Approve", platform="darwin", scroll=True), res)

    def test_scroll_mac_view_never_rewraps_and_is_left_to_right(self):  # B24 R1 I1
        src = mplatform.MAC_SCROLL_SCRIPT
        for part in ("view.textContainer.widthTracksTextView = false;", "scroll.hasHorizontalScroller = true;",
                     "view.horizontallyResizable = true;", "$.NSWritingDirectionLeftToRight",
                     "view.baseWritingDirection = $.NSWritingDirectionLeftToRight;"):
            self.assertIn(part, src, part)
        self.assertNotIn("widthTracksTextView = true", src)

    def test_scroll_mac_script_gates_approve(self):  # 29 (static: the window itself is checked by hand, task 10)
        src = mplatform.MAC_SCROLL_SCRIPT
        self.assertIn("approve.enabled = false;", src)
        self.assertEqual(src.count("enabled = true"), 1)
        gate = src[src.index("function check()"):]
        gate = gate[:gate.index("\n  }\n") + 4]
        self.assertIn("enabled = true", gate); self.assertIn("state.seen = true", gate)
        end = src[src.index("function atEnd()"):]
        end = end[:end.index("\n  }\n")]
        self.assertIn("clip.bounds", end); self.assertIn("b.origin.y + b.size.height >= ui.view.frame.size.height - 1", end)
        lay = src.index("ensureLayoutForTextContainer")
        self.assertLess(lay, src.index("check();", lay))  # the fit case: checked once right after layout
        self.assertIn("$.NSViewBoundsDidChangeNotification", src); self.assertIn("postsBoundsChangedNotifications = true", src)
        self.assertIn("cancel.keyEquivalent = '\\r';", src)
        self.assertIn("approve.keyEquivalent = '';", src)
        self.assertIn("$.NSModalPanelRunLoopMode", src)
        self.assertIn("view.editable = false;", src); self.assertIn("view.richText = false;", src)
        self.assertIn("view.importsGraphics = false;", src); self.assertIn("monospacedSystemFontOfSizeWeight", src)
        self.assertIn("automaticLinkDetectionEnabled = false", src)
        self.assertIn("if (state.code === 'approve' && state.seen) { return 'MIND-OK\\n' + view.string.js; }", src)
        self.assertEqual(src.count("MIND-OK"), 1)
        self.assertIn("finish(state.seen ? 'approve' : 'cancel')", src)  # a click on a disabled Approve is never "approve"
        for key in ("k === 36", "k === 76", "k === 53"):  # Return, Enter, Escape cancel whatever has the focus
            self.assertIn(key, src)
        for env in ("MIND_DIALOG_TEXT", "MIND_DIALOG_TITLE", "MIND_DIALOG_OK", "MIND_DIALOG_TIMEOUT"):
            self.assertIn(f"envStr('{env}')", src)
        for bad in ("${", "eval", "doShellScript", "Function("):
            self.assertNotIn(bad, src)

    @unittest.skipUnless(sys.platform == "darwin" and os.path.exists("/usr/bin/osacompile"), "macOS only")
    def test_scroll_mac_script_compiles(self):  # 30: compiles only, shows nothing
        d = tmpdir(self)
        (d / "s.js").write_bytes(mplatform.MAC_SCROLL_SCRIPT.encode("utf-8"))
        r = subprocess.run(["/usr/bin/osacompile", "-l", "JavaScript", "-o", str(d / "s.scpt"), str(d / "s.js")],
                           capture_output=True, text=True, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_caps_and_refusals_in_scroll_mode(self):  # 34
        self.assertEqual((mplatform.SCROLL_MAX_TEXT, mplatform.SCROLL_MAX_LINES), (16000, 600))
        self.run_with(self.ok("x" * mplatform.SCROLL_MAX_TEXT))
        self.assertTrue(mplatform.confirm("Approve 10 notes", "x" * mplatform.SCROLL_MAX_TEXT, "Approve", platform="darwin", scroll=True))
        lines = "\n".join(["x"] * mplatform.SCROLL_MAX_LINES)
        self.run_with(self.ok(lines))
        self.assertTrue(mplatform.confirm("Approve 10 notes", lines, "Approve", platform="darwin", scroll=True))
        r = self.run_with(self.ok("x"))
        for too in ("x" * (mplatform.SCROLL_MAX_TEXT + 1), lines + "\nx"):
            for plat in ("darwin", "linux", "win32"):
                self.assertFalse(mplatform.confirm("Approve 10 notes", too, "Approve", platform=plat, scroll=True))
                self.assertIn("too long", mplatform.last_reason())
        for bad in ("a\x1b[2Kb", "a\u202eb", "a\u2028b", "a\rb"):
            self.assertFalse(mplatform.confirm("Approve 2 notes", bad, "Approve", platform="darwin", scroll=True))
            self.assertEqual(mplatform.last_reason(), mplatform.CONTROL_REASON)
        self.assertEqual(r.calls, [])
        self.assertLessEqual(mplatform.SCROLL_MAX_TEXT * 2, 32767)  # whole text in one Windows environment variable
        import mcapture
        self.assertGreaterEqual(mplatform.SCROLL_MAX_TEXT, mcapture.GROUP_MAX)
        self.assertGreaterEqual(mplatform.SCROLL_MAX_LINES, mcapture.GROUP_LINES)
        self.assertEqual((mplatform.MAX_TEXT, mplatform.MAX_LINES), (3000, 80))  # the ordinary dialogs keep their ceiling
        self.assertFalse(mplatform.confirm("Claude memory", "x" * 3001, "Save", platform="darwin"))

    def test_group_title_and_arabic_text_pass(self):  # 36
        self.assertTrue(mplatform._TITLE.fullmatch("Approve 10 notes"))
        self.run_with(self.ok(GROUP_TEXT))
        self.assertTrue(mplatform.confirm("Approve 10 notes", GROUP_TEXT, "Approve", platform="darwin", scroll=True))
        self.assertFalse(mplatform.confirm('Approve "10" notes', GROUP_TEXT, "Approve", platform="darwin", scroll=True))


class TestScrollLinux(Base):
    def setUp(self):
        self.env(DISPLAY=":0", HOME="/home/u", SECRET_TOKEN="nope")
        self.unset("WAYLAND_DISPLAY", "XAUTHORITY", "LANG", "LC_ALL", "LC_MESSAGES", "XDG_RUNTIME_DIR",
                   "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE")

    def tools(self, *have, tk=True):
        self.patch("mplatform.shutil.which", lambda n, **k: f"/usr/bin/{n}" if n in have else None)
        self.patch("mplatform.tk_available", lambda: tk)

    def test_scroll_linux_uses_the_no_wrap_tk_view_only(self):  # 31, B24 review round 2 I1
        self.tools("zenity", "kdialog")
        for text in (GROUP_TEXT.replace("| تاب عربي ✓\n", ""), GROUP_TEXT):  # right-to-left text too (no zenity)
            r = self.run_with(done(0, "MIND-OK"))
            self.assertTrue(mplatform.confirm("Approve 2 notes", text, "Approve", timeout=600, platform="linux", scroll=True))
            argv, kw = r.calls[0]
            self.assertEqual(argv, [sys.executable, "-I", "-c", mplatform.TK_SCROLL_SCRIPT])
            self.assertEqual((kw["env"]["MIND_DIALOG_TEXT"], kw["env"]["MIND_DIALOG_TITLE"], kw["env"]["MIND_DIALOG_OK"],
                              kw["env"]["MIND_DIALOG_TIMEOUT"]), (text, "Approve 2 notes", "Approve", "600"))
            self.assertNotIn("SECRET_TOKEN", kw["env"]); self.assertEqual(kw["timeout"], 605)
        for res in (done(1, ""), done(0, ""), subprocess.TimeoutExpired("tk", 605)):
            self.run_with(res)
            self.assertFalse(mplatform.confirm("Approve 2 notes", GROUP_TEXT, "Approve", platform="linux", scroll=True))
        for have in (("zenity",), ("kdialog",), ()):  # no Tk: zenity and kdialog wrap lines, so no group dialog at all
            self.tools(*have, tk=False)
            r = self.run_with(done(0))
            self.assertFalse(mplatform.confirm("Approve 2 notes", GROUP_TEXT, "Approve", platform="linux", scroll=True))
            self.assertIn("python3-tk", mplatform.last_reason()); self.assertIn("one at a time", mplatform.last_reason())
            self.assertEqual(r.calls, [])
        self.tools("zenity")
        self.unset("DISPLAY")
        self.assertFalse(mplatform.confirm("Approve 2 notes", GROUP_TEXT, "Approve", platform="linux", scroll=True))
        self.assertIn("graphical", mplatform.last_reason())

    def test_scroll_tk_view_never_wraps(self):  # B24 review round 2 I1 (static; TK_SCRIPT itself stays pinned)
        src = mplatform.TK_SCROLL_SCRIPT
        self.assertIn('wrap="none"', src); self.assertNotIn('wrap="word"', src)
        self.assertIn('orient="horizontal"', src); self.assertIn("xscrollcommand=xbar.set", src)
        self.assertIn("xbar.configure(command=box.xview)", src)
        self.assertIn('wrap="word"', mplatform.TK_SCRIPT)


class TestScrollWindows(Base):
    def setUp(self):
        self.env(SystemRoot=r"C:\Windows")
        self.exe = mplatform.powershell()
        self.patch("mplatform.os.path.exists", lambda p: p == self.exe)

    def test_scroll_windows_argv_env_and_echo(self):
        import base64
        r = self.run_with(bdone(0, ("MIND-OK\n" + HOSTILE).encode("utf-8")))
        self.assertTrue(mplatform.confirm("Approve 3 notes", HOSTILE, "Approve", timeout=600, platform="win32", scroll=True))
        argv, kw = r.calls[0]
        encoded = base64.b64encode(mplatform.WIN_SCROLL_SCRIPT.encode("utf-16-le")).decode("ascii")
        self.assertEqual(argv, [self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Sta",
                                "-EncodedCommand", encoded])
        self.assertEqual((kw["env"]["MIND_DIALOG_TEXT"], kw["env"]["MIND_DIALOG_TITLE"], kw["env"]["MIND_DIALOG_OK"],
                          kw["env"]["MIND_DIALOG_TIMEOUT"]), (HOSTILE, "Approve 3 notes", "Approve", "600"))
        self.assertEqual(kw["timeout"], 605); self.assertNotIn("shell", kw)
        for res in (bdone(0, b"MIND-OK\nother"), bdone(0, b"MIND-OK"), bdone(1, b""), bdone(0, b""),
                    subprocess.TimeoutExpired("ps", 605)):
            self.run_with(res)
            self.assertFalse(mplatform.confirm("Approve 3 notes", HOSTILE, "Approve", platform="win32", scroll=True), res)
        self.run_with(bdone(0, b"MIND-OK\nother"))
        mplatform.confirm("Approve 3 notes", HOSTILE, "Approve", platform="win32", scroll=True)
        self.assertIn("different text", mplatform.last_reason())
        self.run_with(bdone(3, b"", b"Add-Type failed"))
        self.assertFalse(mplatform.confirm("Approve 3 notes", "t", "Approve", platform="win32", scroll=True))
        self.assertIn("PowerShell", mplatform.last_reason())

    def test_scroll_windows_script_gates_approve(self):  # 33 (static)
        src = mplatform.WIN_SCROLL_SCRIPT
        for part in ("System.Windows.Forms.RichTextBox", "$rb.ReadOnly=$true", "$rb.DetectUrls=$false",
                     "$rb.ScrollBars='Both'", "$rb.WordWrap=$false", "$rb.RightToLeft='No'", "$rb.Text=$env:MIND_DIALOG_TEXT",
                     "$rb.Add_VScroll($chk)", "$rb.Add_Resize($chk)", "GetPositionFromCharIndex",
                     "$ok.Enabled=$false", "$ok.Enabled=($script:seen -and $cb.Checked)", "$cb.Add_CheckedChanged($chk)",
                     "$f.AcceptButton=$cancel", "$f.CancelButton=$cancel", "System.Windows.Forms.Timer",
                     "[int]$env:MIND_DIALOG_TIMEOUT", "}catch{exit 3}", "Consolas",
                     "-and $script:seen -and $cb.Checked", "UTF8Encoding $false"):
            self.assertIn(part, src, part)
        shown = src[src.index("$f.Add_Shown("):]
        self.assertIn("& $chk", shown[:shown.index("})")])  # the fit case: checked once when the window shows
        self.assertNotIn(".Rtf", src); self.assertNotIn("Invoke-Expression", src); self.assertNotIn("MessageBox", src)
        self.assertEqual(src.count("$ok.Enabled="), 2)  # starts disabled; only the gate sets it
        self.assertIn("'MIND-OK'+\"`n\"+($rb.Text -replace \"`r`n\",\"`n\")", src)


class TestScrollWindowsScriptParses(unittest.TestCase):  # no os.path.exists patch here: shutil.which must work
    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell not installed")
    def test_scroll_windows_script_parses(self):  # 32
        d = tmpdir(self); (d / "s.ps1").write_bytes(mplatform.WIN_SCROLL_SCRIPT.encode())
        (d / "check.ps1").write_bytes(("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile"
                                     "($args[0],[ref]$t,[ref]$e);$e.Count;$e | ForEach-Object { $_.Message }").encode())
        (d / "tmp").mkdir()
        r = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File", str(d / "check.ps1"), str(d / "s.ps1")],
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, TMPDIR=str(d / "tmp")), encoding="utf-8")
        self.assertEqual(r.stdout.strip(), "0", r.stdout + r.stderr)


class TestScrollLayoutCheck(Base):  # B24 security review round 3, Important layer 2: every view refuses a too-wide line
    """Each scroll view measures the laid-out text and answers MIND-WIDE (never showing Approve) when a line is wider
    than the view; confirm() then says why (WIDE_REASON) and returns False."""

    def test_reason_text(self):
        self.assertEqual(mplatform.WIDE_REASON, "a line is wider than the dialog")

    def test_mac_refuses_before_the_panel_is_shown(self):
        src = mplatform.MAC_SCROLL_SCRIPT
        self.assertIn("usedRectForTextContainer", src)
        self.assertIn("return 'MIND-WIDE'", src)
        self.assertLess(src.index("return 'MIND-WIDE'"), src.index("makeKeyAndOrderFront"))
        self.assertIn("if (!(used <= room)) { return 'MIND-WIDE'; }", src)  # round 4: NaN fails closed
        self.patch("mplatform.os.path.exists", lambda p: p == "/usr/bin/osascript")
        self.run_with(bdone(0, b"MIND-WIDE\n"))
        self.assertFalse(mplatform.confirm("Approve 2 notes", GROUP_TEXT, "Approve", platform="darwin", scroll=True))
        self.assertEqual(mplatform.last_reason(), mplatform.WIDE_REASON)

    def test_tk_refuses_a_line_wider_than_the_box(self):
        src = mplatform.TK_SCROLL_SCRIPT
        self.assertIn(".measure(", src); self.assertIn("box.winfo_reqwidth()", src)
        # round 4: measured while withdrawn (no window flashes), shown only after the check passed
        self.assertLess(src.index("root.withdraw()"), src.index(".measure("))
        self.assertLess(src.index(".measure("), src.index("root.deiconify()"))
        self.assertNotIn("withdraw", mplatform.TK_SCRIPT)
        self.assertIn('sys.stdout.write("MIND-WIDE")', src)
        self.assertNotIn("MIND-WIDE", mplatform.TK_SCRIPT)
        self.patch("mplatform.shutil.which", lambda n, **k: None)
        self.patch("mplatform.tk_available", lambda: True)
        self.env(DISPLAY=":0")
        self.run_with(done(4, "MIND-WIDE"))
        self.assertFalse(mplatform.confirm("Approve 2 notes", GROUP_TEXT, "Approve", platform="linux", scroll=True))
        self.assertEqual(mplatform.last_reason(), mplatform.WIDE_REASON)

    def test_windows_refuses_a_line_wider_than_the_box(self):
        src = mplatform.WIN_SCROLL_SCRIPT
        self.assertIn("MeasureText", src); self.assertIn("'MIND-WIDE'", src)
        # round 4: measured before the window is shown (Load), with NoPrefix, failing closed
        self.assertIn("$script:wide=$true", src)  # fail closed: cleared only inside the Load check when it passes
        self.assertEqual(src.count("$script:wide=$false"), 1)
        load = src[src.index("$f.Add_Load("):]
        self.assertIn("$script:wide=$false", load[:load.index("})")])
        self.assertLess(src.index("$script:wide=$true"), src.index("$f.Add_Load("))
        self.assertIn("$f.Add_Load(", src); self.assertIn("NoPrefix", src)
        self.assertNotIn("MeasureText", src[src.index("$f.Add_Shown("):])
        self.assertNotIn("MIND-WIDE", mplatform.WIN_SCRIPT)
        self.env(SystemRoot=r"C:\\Windows")
        exe = mplatform.powershell()
        self.patch("mplatform.os.path.exists", lambda p: p == exe)
        self.run_with(bdone(4, b"MIND-WIDE"))
        self.assertFalse(mplatform.confirm("Approve 2 notes", GROUP_TEXT, "Approve", platform="win32", scroll=True))
        self.assertEqual(mplatform.last_reason(), mplatform.WIDE_REASON)


class TestExistingDialogsUnchanged(Base):  # 35: pinned before the scrolling mode was added
    def test_existing_scripts_pinned_and_mac_argv_unchanged(self):
        import hashlib
        self.assertEqual(hashlib.sha256(mplatform.WIN_SCRIPT.encode()).hexdigest(),
                         "904b4b229bb50ecd7e865fa1b2e422542bd907ea971f583fce1e4a614b3901b6")
        self.assertEqual(hashlib.sha256(mplatform.TK_SCRIPT.encode()).hexdigest(),
                         "c77d5838f5bf2a4418d246f862d4643647cfce2c653d725d099d1abd2b0f7360")
        self.patch("mplatform.os.path.exists", lambda p: p == "/usr/bin/osascript")
        r = self.run_with(done(0, "button returned:Approve, gave up:false"))
        self.assertTrue(mplatform.confirm("Approve x", "t", "Approve", platform="darwin"))
        self.assertEqual(r.calls[0][0][:5], ["/usr/bin/osascript", "-e", "on run argv", "-e",
                                             'display dialog (item 1 of argv) with title "Approve x" buttons {"Cancel", '
                                             '"Approve"} default button "Cancel" cancel button "Cancel" giving up after 40'])


if __name__ == "__main__":
    unittest.main()
