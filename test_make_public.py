"""Tests for scripts/make_public.py (B7b): the public tree is built from a temp git repository, never this one, and
`claude` is a fake script. Planted secrets, names and home paths are assembled at run time, so this file itself holds
none of them."""
import json, os, re, shutil, subprocess, sys, unittest
from pathlib import Path
from unittest import mock
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "scripts"))
sys.path.insert(0, str(HERE))
from test_mind import tmpdir  # noqa: E402
import make_public  # noqa: E402

GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
PLANTED = "zeta-" + "privateterm"  # a private term the temp repo's denylist names
EXCLUDED = ("README.md", "PLAN.md", "HANDOFF.md", "eval/gold.json", "b1-gate.html", "docs/plans/x.md",
            "bench/B9-SPIKE.md", "bench/.denylist")
FILES = {
    "mind.py": "print('code')\n",
    "test_mind.py": "print('a test')\n",
    # what a test run leaves behind: bytecode, a stray file, an edited source (it runs on a throwaway copy)
    "check.sh": "#!/bin/sh\necho \"KR=$KEEPSAKE_REQUIRE_DENYLIST\" > \"$CHECK_MARK\"\n"
                "mkdir -p __pycache__ && touch __pycache__/m.pyc leaked.txt && echo changed >> mind.py\nexit 0\n",
    "LICENSE": "Apache License 2.0\n",
    "VERSION": "9.9.9\n",
    ".gitignore": "bench/.denylist\nstate/\n__pycache__/\n",
    ".claude-plugin/plugin.json": "{\"name\": \"keepsake\"}\n",
    "docs/README-user.md": "# keepsake\n\nthe public guide\n",
    "README.md": f"# dev README\n\nthe owner's own setup, {PLANTED}\n",
    "PLAN.md": f"plan with {PLANTED}\n",
    "HANDOFF.md": "handoff\n",
    "eval/gold.json": "{}\n",
    "b1-gate.html": "<p>decision</p>\n",
    "serve.html": "<p>review page</p>\n",
    "docs/plans/x.md": "plan\n",
    "bench/benchlib.py": "x = 1\n",
    "bench/corpus/a/MEMORY.md": "- note\n",
    "bench/B9-SPIKE.md": "spike on live notes\n",
}


def sh(*args, cwd, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    r = subprocess.run(list(args), cwd=str(cwd), capture_output=True, text=True, env={**env, **GIT_ENV}, encoding="utf-8")
    if check and r.returncode:
        raise AssertionError(f"{args}: {r.stderr}")
    return r.stdout


@unittest.skipIf(os.name == "nt", "make-public is a maintainer tool for POSIX systems (sh, executable bits)")
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tmpdir(self)
        self.repo = self.tmp / "repo"
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.out = self.tmp / "public"
        self.mark = self.tmp / "check-ran.txt"
        self.make_repo(FILES)
        fake = self.tmp / "bin" / "claude"
        fake.parent.mkdir()
        fake.write_bytes("#!/bin/sh\necho \"$@\" >> \"$(dirname \"$0\")/calls.txt\"\nexit ${FAKE_RC:-0}\n".encode())
        fake.chmod(0o755)
        self.calls = fake.parent / "calls.txt"
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home), "KEEPSAKE_CLAUDE": str(fake),
               "CHECK_MARK": str(self.mark)}
        p = mock.patch.dict(os.environ, env)
        p.start(); self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def make_repo(self, files, denylist=f"# private\n{PLANTED}\n"):
        self.repo.mkdir()
        sh("git", "init", "-q", "-b", "main", cwd=self.repo)
        sh("git", "config", "user.name", "Owner Person", cwd=self.repo)
        sh("git", "config", "user.email", "owner" + "@example.org", cwd=self.repo)
        self.write(files)
        if denylist is not None:
            self.write({"bench/.denylist": denylist}, manifest=False)
        self.commit()

    def write(self, files, commit=False, manifest=True):
        """Write files; new ones that are not excluded go into scripts/public-manifest.txt (unless manifest=False)."""
        mf = self.repo / "scripts/public-manifest.txt"
        listed = [l for l in mf.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")] if mf.exists() else []
        for rel, text in files.items():
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(text) if isinstance(text, bytes) else p.write_bytes(text.encode())
            if rel.endswith(".sh"):
                p.chmod(0o755)
            if manifest and rel not in EXCLUDED and rel not in listed:
                listed.append(rel)
        if manifest:
            mf.parent.mkdir(parents=True, exist_ok=True)
            mf.write_bytes(("# the public files\n" + "\n".join(sorted(set(listed) | {"scripts/public-manifest.txt"})) + "\n").encode())
        if commit:
            self.commit()

    def commit(self):
        sh("git", "add", "-A", cwd=self.repo)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "c", "--allow-empty", cwd=self.repo)

    def run_it(self, *extra, out=None, report=None):
        report = report or self.tmp / "report.json"
        if report.exists():
            report.unlink()
        with mock.patch("sys.stdout"):
            rc = make_public.main([str(out or self.out), "--repo", str(self.repo), "--report", str(report), *extra])
        return rc, (json.loads(report.read_text(encoding="utf-8")) if report.exists() else None)

    def note(self, name, text, project="-proj"):
        d = self.home / ".claude/projects" / project / "memory"
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(text.encode())

    def exported(self):
        return {p.relative_to(self.out).as_posix() for p in self.out.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(self.out).parts}


class TestExport(Base):
    def test_manifest_export_and_one_neutral_commit_without_remote(self):
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.assertEqual(self.exported(), {"mind.py", "test_mind.py", "check.sh", "LICENSE", "VERSION", ".gitignore",
                                           ".claude-plugin/plugin.json", "docs/README-user.md", "README.md",
                                           "serve.html", "bench/benchlib.py", "bench/corpus/a/MEMORY.md",
                                           "scripts/public-manifest.txt"})
        self.assertEqual((self.out / "README.md").read_text(encoding="utf-8"), FILES["docs/README-user.md"])  # never the dev README
        for gone in ("PLAN.md", "HANDOFF.md", "eval/gold.json", "b1-gate.html", "docs/plans/x.md",
                     "bench/B9-SPIKE.md", "README.md"):  # bench/.denylist is untracked: never even a candidate
            self.assertIn(gone, rep["excluded"])
        self.assertTrue(os.access(self.out / "check.sh", os.X_OK))
        # check.sh and validate ran on a throwaway copy (I2): nothing they wrote is in OUT_DIR
        self.assertEqual(list(self.out.rglob("__pycache__")), [])
        self.assertFalse((self.out / "leaked.txt").exists())
        self.assertEqual((self.out / "mind.py").read_text(encoding="utf-8"), FILES["mind.py"])
        log = sh("git", "log", "--format=%an <%ae>|%cn <%ce>|%s", cwd=self.out).strip().splitlines()
        self.assertEqual(log, ["keepsake contributors <noreply@keepsake.invalid>|"
                               "keepsake contributors <noreply@keepsake.invalid>|keepsake 9.9.9: first public release"])
        self.assertEqual(sh("git", "remote", cwd=self.out).strip(), "")
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.out).strip(), "")
        self.assertEqual(self.mark.read_text(encoding="utf-8").strip(), "KR=1")  # check.sh ran with the list required
        self.assertIn("plugin validate ", self.calls.read_text(encoding="utf-8"))
        self.assertNotIn(str(self.out), self.calls.read_text(encoding="utf-8"))
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["files"], 13)

    def test_files_are_written_as_a_checkout_would_write_them(self):  # .gitattributes eol=crlf for bin/mind.cmd
        self.write({".gitattributes": "*.cmd text eol=crlf\n", "bin/mind.cmd": "@echo off\nrem x\n"}, commit=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.assertEqual((self.out / "bin/mind.cmd").read_bytes(), b"@echo off\r\nrem x\r\n")
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.out).strip(), "")  # committed clean

    def test_head_only_never_the_working_tree(self):
        (self.repo / "mind.py").write_bytes(f"uncommitted {PLANTED}\n".encode())
        (self.repo / "new.py").write_bytes("untracked\n".encode())
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.assertEqual((self.out / "mind.py").read_text(encoding="utf-8"), FILES["mind.py"])
        self.assertNotIn("new.py", self.exported())

    def test_an_unclassified_tracked_file_stops_the_run(self):  # I3: a new .py too, there is no catch-all
        self.write({"notes/secret-plan.txt": "x\n", "newmod.py": "x = 1\n"}, commit=True, manifest=False)
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("notes/secret-plan.txt", rep["steps"][-1])
        self.assertIn("newmod.py", rep["steps"][-1])
        self.assertFalse(self.out.exists())

    def test_manifest_stale_excluded_or_missing(self):  # I3
        mf = self.repo / "scripts/public-manifest.txt"
        full = mf.read_text(encoding="utf-8")
        mf.write_bytes((full + "not-tracked.py\n").encode())
        self.commit()
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("not tracked at HEAD", rep["steps"][-1])
        mf.write_bytes((full + "PLAN.md\n").encode())
        self.commit()
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("also matches an exclusion", rep["steps"][-1])
        mf.unlink()
        self.commit()
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("no scripts/public-manifest.txt", rep["steps"][-1])

    def test_a_tracked_symlink_stops_the_run(self):
        os.symlink("mind.py", self.repo / "link.py")
        mf = self.repo / "scripts/public-manifest.txt"
        mf.write_bytes((mf.read_text(encoding="utf-8") + "link.py\n").encode())
        self.commit()
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("link.py", rep["steps"][-1])

    def test_a_tracked_but_ignored_file_is_left_out(self):
        self.write({"extra.py": "x = 1\n"}, commit=True, manifest=False)
        (self.repo / ".gitignore").write_bytes((FILES[".gitignore"] + "extra.py\n").encode())
        self.commit()
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.assertEqual(rep["excluded"]["extra.py"], "git-ignored")

    def test_an_exported_file_the_export_would_ignore_stops_the_commit(self):  # I2: `git add -A` would drop it
        self.write({"keep.log": "x\n"}, commit=True)
        self.write({".gitignore": FILES[".gitignore"] + "*.log\n"}, commit=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 1, rep["steps"])
        self.assertIn("git would not commit exactly the scanned files", rep["steps"][-1])
        self.assertFalse(self.out.exists())

    def test_a_change_in_out_dir_after_the_scans_stops_the_commit(self):  # I2
        real = make_public.checks_on_a_copy

        def tamper(out, *a):
            real(out, *a)
            (out / "mind.py").write_bytes("swapped after the scan\n".encode())
        with mock.patch.object(make_public, "checks_on_a_copy", tamper):
            rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("not what was scanned", rep["steps"][-1])
        self.assertFalse(self.out.exists())

    def test_git_environment_variables_are_ignored(self):  # M2
        other = self.tmp / "other"
        other.mkdir()
        sh("git", "init", "-q", cwd=other)
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other),
                                          "GIT_INDEX_FILE": str(self.tmp / "idx")}):
            rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.assertIn("mind.py", self.exported())

    def test_an_unexpected_error_removes_the_partial_export(self):  # M7
        with mock.patch.object(make_public, "scan", side_effect=RuntimeError("boom")):
            rc, rep = self.run_it("--keep-on-failure")
        self.assertEqual(rc, 1)
        self.assertIn("RuntimeError", rep["steps"][-1])
        self.assertFalse(self.out.exists())


class TestRefusals(Base):
    def assertRefused(self, rc, rep, words):
        self.assertEqual(rc, 1)
        self.assertIn(words, rep["steps"][-1])

    def test_a_git_identity_that_is_not_utf8_refuses(self):  # fail closed: a mangled name would never match the files
        cfg = self.repo / ".git" / "config"
        cfg.write_bytes(cfg.read_bytes() + b"[user]\n\tname = Ren\xe9 Owner\n")
        self.assertRefused(*self.run_it(), "git config user.name is not UTF-8; fix it before exporting")
        self.assertFalse(self.out.exists())

    def test_existing_non_empty_folder(self):
        self.out.mkdir(); (self.out / "keep.txt").write_bytes("mine".encode())
        self.assertRefused(*self.run_it(), "not an empty folder")
        self.assertEqual(os.listdir(self.out), ["keep.txt"])  # never touched

    def test_inside_the_repo(self):
        self.assertRefused(*self.run_it(out=self.repo / "public"), "inside the repository")
        self.assertFalse((self.repo / "public").exists())

    def test_inside_the_repo_by_another_spelling(self):  # M1: a link, or another case on a case-insensitive disk
        alias = self.tmp / "alias"
        os.symlink(self.repo, alias)
        self.assertRefused(*self.run_it(out=alias / "public"), "inside the repository")
        upper = Path(str(self.repo).upper())
        if upper.exists():
            self.assertRefused(*self.run_it(out=upper / "public"), "inside the repository")
        self.assertFalse((self.repo / "public").exists())

    def test_report_inside_out_dir(self):  # M6
        rc, rep = self.run_it(report=self.out / "r.json")
        self.assertEqual(rc, 1)
        self.assertIsNone(rep)
        self.assertFalse(self.out.exists())

    def test_under_claude_folder(self):
        self.assertRefused(*self.run_it(out=self.home / ".claude" / "pub"), "never export into Claude Code's folder")
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "cfgdir")}):
            self.assertRefused(*self.run_it(out=self.tmp / "cfgdir" / "pub"), "never export into Claude Code's folder")

    def test_no_denylist_or_an_empty_one(self):
        (self.repo / "bench/.denylist").unlink()
        self.assertRefused(*self.run_it(), "no private-term list")
        (self.repo / "bench/.denylist").write_bytes("# only a comment\n\n".encode())
        self.assertRefused(*self.run_it(), "holds no terms")
        self.assertFalse(self.out.exists())

    def test_an_empty_existing_folder_is_fine(self):
        self.out.mkdir()
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])

    def test_a_failed_run_in_an_empty_existing_folder_leaves_it_empty(self):  # round 3 I-2
        self.out.mkdir()
        self.write({"mind.py": f"# {PLANTED}\n"}, commit=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertTrue(self.out.is_dir())  # the user's folder stays
        self.assertEqual(list(self.out.iterdir()), [])  # but nothing this run wrote
        rc, rep = self.run_it("--keep-on-failure")
        self.assertEqual(rc, 1)
        self.assertIn("mind.py", self.exported())  # kept only when asked
        self.assertFalse((self.out / ".git").exists())


class TestFailClosedScans(Base):
    def planted(self, files, kind, keep=False):
        self.write(files, commit=True)
        if self.mark.exists():
            self.mark.unlink()
        if self.out.exists():
            shutil.rmtree(self.out)
        rc, rep = self.run_it(*(["--keep-on-failure"] if keep else []))
        self.assertEqual(rc, 1, rep["steps"])
        self.assertTrue(rep["findings"][kind], rep["findings"])
        self.assertTrue(any("scans found something" in s for s in rep["steps"][-2:]), rep["steps"])
        self.assertNotIn("check_sh", rep)  # nothing after a failed scan runs
        self.assertFalse(self.mark.exists())
        self.assertFalse((self.out / ".git").exists())
        return rep

    def test_private_term_in_content_any_case(self):
        rep = self.planted({"mind.py": f"# thanks to {PLANTED.upper()}\n"}, "private")
        self.assertFalse(self.out.exists())  # deleted on failure
        self.assertNotIn(PLANTED, json.dumps(rep["findings"]))  # the report never repeats the term

    def test_separator_and_encoding_variants_of_a_term(self):  # C1
        a, b = PLANTED.split("-")
        full_width = "".join(chr(ord(c) + 0xFEE0) for c in a)
        for v in (f"{a} {b}", f"{a}_{b}", f"{a}  {b}", f"{a}\u00a0{b}", f"{a}\u200b{b}", f"{a}{b}", f"{a}-\n# {b}",
                  f"{a}%2D{b}", f"{a}%20{b}", f"{a}\\u002d{b}", f"{a}&#45;{b}", f"{a}&nbsp;{b}", f"{full_width}-{b}",
                  f"{a.upper()}.{b.title()}"):
            with self.subTest(v=v):
                rep = self.planted({"mind.py": f"# {v}\n"}, "private")
                self.assertNotIn(b, json.dumps(rep["findings"]))

    def test_more_variants_marks_and_repeated_encodings(self):  # round 2 minor 4
        a, b = PLANTED.split("-")
        accented = a[:-1] + a[-1] + "\u0301"  # a combining accent on the last letter
        for v in (f"{accented}-{b}", f"{a}\ufe0f-{b}", "z\u00e9ta-" + b if a == "zeta" else a + b,
                  f"{a}\\x2d{b}", f"{a}%252D{b}", f"{a}&amp;#45;{b}"):
            with self.subTest(v=v):
                self.planted({"mind.py": f"# {v}\n"}, "private")

    def test_round3_encodings_fillers_lookalikes_and_split_words(self):  # round 3 minor 4
        a, b = PLANTED.split("-")
        cyr = a.replace("e", "\u0435").replace("a", "\u0430")  # Cyrillic e and a
        for v in (f"{a}\\u{{2d}}{b}", f"{a}\\U0000002d{b}", f"{a}\\055{b}", f"{a}%u002d{b}", f"{a}\u3164-{b}",
                  f"{a}\uffa0{b}", f"{cyr}-{b}", f"{a}-{b[:4]}-\n# {b[4:]}"):
            with self.subTest(v=v):
                self.planted({"mind.py": f"# {v}\n"}, "private")

    def test_term_in_a_file_name_with_underscores(self):  # C1
        a, b = PLANTED.split("-")
        self.planted({f"bench/corpus/{a}_{b}_notes.md": "x\n"}, "private")

    def test_private_term_in_a_path(self):
        self.planted({f"bench/corpus/{PLANTED}/note.md": "x\n"}, "private")

    def test_git_identity_of_the_private_repo(self):
        self.planted({"mind.py": "# mail " + "owner" + "@example.org\n"}, "private")
        self.planted({"test_mind.py": "# by Owner Person\n"}, "private")

    def test_runner_login_is_a_private_term(self):  # M4
        with mock.patch.object(make_public, "logins", return_value={"zeta" + "login"}):
            self.planted({"mind.py": "# built by " + "zeta" + "login\n"}, "private")

    def test_punctuation_term_needs_a_boundary(self):
        (self.repo / "bench/.denylist").write_bytes(f"{PLANTED}\n.secretdir\n".encode())
        self.write({"mind.py": "cfg.secretdir = None\n"}, commit=True)  # an attribute, not the folder
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.planted({"mind.py": "journal = '~/.secretdir'\n"}, "private")
        self.planted({"mind.py": "journal = '~/. secretdir'\n"}, "private")

    def test_owner_notes_names_and_word_runs(self):  # I1, round 2: five words
        self.note("lighthouse-ledger-audit.md",
                  "---\nname: x\n---\nviolet otters audit the lighthouse ledger every thursday before noon.\n")
        self.note("MEMORY.md", "- [x](x.md)\n")
        rep = self.planted({"mind.py": "# Violet otters audit the\n# lighthouse, they say\n"}, "notes")  # 5 words
        dumped = json.dumps(rep)
        for w in ("otters", "lighthouse", "thursday"):
            self.assertNotIn(w, dumped)  # only a hashed id, never the note's text
        self.write({"mind.py": "# violet otters audit the moon\n"}, commit=True)  # four words: fine
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        for name in ("f = 'Lighthouse_Ledger_Audit.md'", "slug = 'lighthouse_ledger_audit'",
                     "slug = 'lighthouse-ledger-audit'"):  # the note's file name, or its bare slug (- or _)
            with self.subTest(name=name):
                rep = self.planted({"test_mind.py": name + "\n"}, "notes")
                self.assertNotIn("ledger", json.dumps(rep).lower())
        shutil.rmtree(self.out, ignore_errors=True)
        self.write({"test_mind.py": "f = 'MEMORY.md'; g = 'ledger_audit_lighthouse'\n"}, commit=True)
        rc, rep = self.run_it()  # every memory folder has a MEMORY.md; another order is another name
        self.assertEqual(rc, 0, rep["steps"])

    def test_every_frontmatter_value_is_compared_but_not_the_format(self):  # round 2 minor 5
        fm = ("---\nname: quartz-kiln\ndescription: glaze firing\naliases:\n  - the quartz kiln firing schedule\n"
              "tags: [studio]\nmetadata:\n  type: project\n  source: user\ncreated: 2026-01-02\n---\nbody text\n")
        self.note("a.md", fm)
        self.note("e.md", "port http 127 0 0 1 8080 on the box\n")  # mostly numbers: an address
        self.write({"bench/corpus/a/x.md": "---\nname: x\ndescription: y\nmetadata:\n  type: project\n"
                                           "  source: user\ncreated: 2026-01-02\n---\nport http 127 0 0 1 8080\n"},
                   commit=True)
        rc, rep = self.run_it()  # format keys and an address are not content
        self.assertEqual(rc, 0, rep["steps"])
        self.planted({"mind.py": "# see the quartz kiln firing schedule\n"}, "notes")  # an alias value

    def test_runs_found_in_several_notes_still_count(self):  # round 2 I-A: no "stock phrasing" exemption
        for n in ("b.md", "c.md", "d.md"):
            self.note(n, "always ask the night porter before moving crates\n")
        self.planted({"mind.py": "# always ask the night porter first\n"}, "notes")

    def entries(self, rep, path="mind.py"):
        """(line key, kind) pairs of every word-run finding in a report."""
        out = []
        for f in rep["findings"]["notes"]:
            keys, kind = f.rsplit("key ", 1)[1].split(" ")
            out += [(k, kind) for k in keys.split(",")]
        return out

    def test_a_reviewed_word_run_needs_every_line_and_its_own_run(self):  # round 2 minors 1-2, round 3 minor 1
        self.note("a.md", "the quartz kiln fires on mondays only\n")
        rep = self.planted({"mind.py": "x = 1  # the quartz kiln\n# fires on mondays\n"}, "notes")
        pairs = self.entries(rep)
        self.assertTrue(all(kind.startswith("notes:") for _, kind in pairs))
        one_line = {k for k, _ in pairs}.pop()
        self.write({"scripts/public-scan-allow.txt": "".join(f"{k} mind.py {kind}  # one line only\n"
                                                             for k, kind in pairs if k == one_line)}, commit=True)
        self.planted({}, "notes")  # the other line is not reviewed
        allow = "".join(f"{k} mind.py {kind}  # keepsake's own wording a note quotes\n" for k, kind in pairs)
        self.write({"scripts/public-scan-allow.txt": allow}, commit=True)
        shutil.rmtree(self.out, ignore_errors=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        for bad in ("secret", "notes", "notes:00000000"):  # another kind, the bare kind, another run
            with self.subTest(bad=bad):
                self.write({"scripts/public-scan-allow.txt": "".join(f"{k} mind.py {bad}  # wrong\n" for k, _ in pairs)},
                           commit=True)
                self.planted({}, "notes")
        # a reviewed line stops excusing once a different run of the note lands on it
        self.write({"scripts/public-scan-allow.txt": allow, "mind.py": "x = 1  # the quartz kiln\n# fires on mondays only\n"},
                   commit=True)
        self.planted({}, "notes")

    def test_identifiers_from_a_note_are_never_excusable(self):  # round 3 I-1
        sid = "0a1b2c3d-" + "4e5f-4a6b-8c7d-0e1f2a3b4c5d"
        token = "zq" + "7Kx2" * 6
        self.note("a.md", f"---\nname: a\nmetadata:\n  originSessionId: {sid}\n---\nkey ref {token} kept\n")
        for line in (f"sid = '{sid}'", f"sid = '{sid.upper()}'", f"ref = '{token}'"):
            with self.subTest(line=line[:8]):
                k = make_public.line_key("mind.py", line)
                allow = "".join(f"{k} mind.py {x}  # tries\n" for x in ("secret", "entropy", "notes:00000000"))
                rep = self.planted({"mind.py": line + "\n", "scripts/public-scan-allow.txt": allow}, "notes")
                self.assertTrue(any("an identifier from note-" in f for f in rep["findings"]["notes"]))
                self.assertNotIn(sid, json.dumps(rep))
        self.write({"mind.py": "sid = '00000000-0000-4000-8000-000000000001'\n",
                    "scripts/public-scan-allow.txt": ""}, commit=True)
        shutil.rmtree(self.out, ignore_errors=True)
        rc, rep = self.run_it()  # an invented id is fine
        self.assertEqual(rc, 0, rep["steps"])

    def test_identifiers_without_their_separators_or_with_a_prefix(self):  # round 4 M2
        sid = "0a1b2c3d-" + "4e5f-4a6b-8c7d-0e1f2a3b4c5d"
        self.note("a.md", f"---\nname: a\nmetadata:\n  originSessionId: {sid}\n---\nbody\n")
        bare = sid.replace("-", "")
        for v in (bare, sid.replace("-", "_"), "sess-" + bare, "run_" + sid.upper().replace("-", "_") + "_x"):
            with self.subTest(v=v[:10]):
                rep = self.planted({"mind.py": f"x = '{v}'\n"}, "notes")
                self.assertTrue(any("an identifier from note-" in f for f in rep["findings"]["notes"]))
                self.assertNotIn(bare, json.dumps(rep).lower())

    def test_a_nested_key_after_a_nested_format_key_is_compared(self):  # round 4 M3
        self.note("a.md", "---\nname: a\nmetadata:\n  type: project\n  topic: the quartz kiln fires on mondays\n"
                          "  source: user\n---\nbody\n")
        self.planted({"mind.py": "# the quartz kiln fires on mondays\n"}, "notes")

    def test_camel_case_slug_in_a_file_path(self):  # round 4 M5
        self.note("lighthouse-ledger-audit.md", "x\n")
        rep = self.planted({"bench/corpus/LighthouseLedgerAudit/x.md": "x\n"}, "notes")
        self.assertIn("bench/corpus/LighthouseLedgerAudit/x.md: path has the file name of", " ".join(rep["findings"]["notes"]))

    def test_more_look_alikes(self):  # round 4 hardening: Cyrillic te, shha, palochka; Latin script g
        for word in ("ze\u0442a-privateterm", "zeta-privateterm".replace("t", "\u0442", 1)):
            with self.subTest(word=word):
                self.planted({"mind.py": f"# {word}\n"}, "private")
        (self.repo / "bench/.denylist").write_bytes(f"{PLANTED}\nghost-ledger\n".encode())
        for word in ("\u0261host-ledger", "g\u04bbost-ledger", "ghost-\u04cfedger"):
            with self.subTest(word=word):
                self.planted({"mind.py": f"# {word}\n"}, "private")

    def test_frontmatter_continuation_lines_join_their_key(self):  # round 3 minor 2
        self.note("a.md", "---\nname: a\ndescription: >\n  the quartz kiln\n  fires on mondays\nmetadata:\n"
                          "  type: project\n---\nbody\n")
        self.planted({"mind.py": "# the quartz kiln fires on mondays\n"}, "notes")

    def test_slugs_across_any_separator_and_camel_case(self):  # round 3 minor 3
        self.note("lighthouse-ledger-audit.md", "x\n")
        for v in ("lighthouse ledger audit", "LighthouseLedgerAudit", "lighthouseLedgerAudit", "lighthouse.ledger/audit"):
            with self.subTest(v=v):
                self.planted({"mind.py": f"# {v}\n"}, "notes")
        self.write({"mind.py": "# LIGHTHOUSELEDGERAUDIT and lighthouseledgeraudit are other words\n"}, commit=True)
        shutil.rmtree(self.out, ignore_errors=True)
        rc, rep = self.run_it()  # no visible boundary at all, like the env variable USERPROFILE
        self.assertEqual(rc, 0, rep["steps"])

    def test_escaped_secrets_are_found(self):  # round 3 minor 5
        key = "gh" + "p\\x5f" + "q1W2" * 9  # ghp_ with the underscore written as \x5f; not hex, no keyword
        self.planted({"mind.py": f"x = '{key}'\n"}, "secret")

    def test_an_allow_entry_never_excuses_a_term_a_file_name_or_a_home_path(self):  # round 2 minor 6
        self.note("lighthouse-ledger-audit.md", "x\n")
        cases = ((f"# {PLANTED} here", "private"), ("f = 'lighthouse-ledger-audit.md'", "notes"),
                 ("p = '/Users/" + "jdoe/x'", "home"))
        for line, kind in cases:
            with self.subTest(kind=kind):
                k = make_public.line_key("mind.py", line)
                allow = "".join(f"{k} mind.py {x}  # tries everything\n" for x in ("secret", "entropy", "notes",
                                                                                   "private", "home"))
                self.write({"mind.py": line + "\n", "scripts/public-scan-allow.txt": allow}, commit=True)
                self.planted({}, kind)

    def test_nul_byte_is_unreadable(self):  # M3
        self.planted({"bench/benchlib.py": b"x = 1\x00\n"}, "unreadable")

    def test_home_paths(self):
        for path in ("/Users/" + "jdoe/notes", "/home/" + "jdoe/x", "C:\\" + "Users\\jdoe\\x", "c:/" + "Users/jdoe",
                     "/USERS/" + "JDoe/x"):
            with self.subTest(path=path):
                rep = self.planted({"mind.py": f"p = {path!r}\n"}, "home")
                self.assertNotIn("jdoe", json.dumps(rep).lower())  # round 4 M4: a hash of the name, never the name

    def test_placeholder_home_names_pass_but_never_the_runner_login(self):
        self.write({"test_mind.py": "p = '/Users/x/a'; q = '/home/u/b'\n"}, commit=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        shutil.rmtree(self.out)
        with mock.patch.object(make_public, "logins", return_value={"x"}):
            self.write({"test_mind.py": "p = '/Users/x/a' \n"}, commit=True)
            rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertTrue(rep["findings"]["home"])

    def test_secret(self):
        key = "gh" + "p_" + "a1B2" * 9
        rep = self.planted({"mind.py": f"token = {key!r}\n"}, "secret", keep=True)
        self.assertNotIn(key, json.dumps(rep))  # never quoted
        self.assertTrue((self.out / "mind.py").exists())  # kept for inspection, without .git
        self.assertIn("kept", rep["steps"][-1])

    def test_more_secret_shapes(self):  # M5
        import string  # alphabets from the standard library: this file holds no key-shaped string
        hexkey = "".join(string.hexdigits[:16][(i * 7) % 16] for i in range(40))
        low = "".join((string.ascii_lowercase + string.digits)[(i * 11) % 36] for i in range(32))
        hook = "https://hooks." + "slack.com/services/" + "T0AAAA/B0BBBB/" + "x" * 24
        for line in (f"pin = '{hexkey}'", f"key = '{low}'", f"url = '{hook}'", "//registry/:_auth" + "Token=" + "q" * 20):
            with self.subTest(line=line[:12]):
                self.planted({"mind.py": line + "\n"}, "secret")

    def test_high_entropy_token(self):
        self.planted({"bench/benchlib.py": "blob = '" + "Zq8xR3vN7mK2" + "pL9wT4yB6cJ1" + "hF5gD0sA" + "'\n"}, "entropy")

    def test_reviewed_line_passes_and_only_that_line(self):
        key = "gh" + "p_" + "a1B2" * 9
        line = f"FAKE = {key!r}  # a fake key for the detector test"
        self.write({"test_mind.py": line + "\n"}, commit=True)
        allow = f"{make_public.line_key('test_mind.py', line)} test_mind.py secret  # fake key, detector test\n"
        self.write({"scripts/public-scan-allow.txt": allow}, commit=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 0, rep["steps"])
        self.assertGreaterEqual(rep["scan"]["allowed"], 1)
        self.planted({"mind.py": line + "\n"}, "secret")  # the same line in another file is not reviewed

    def test_check_sh_failure_means_no_commit(self):
        self.write({"check.sh": "#!/bin/sh\necho broken\nexit 1\n"}, commit=True)
        rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertEqual(rep["check_sh"]["rc"], 1)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.calls.exists())  # validate never ran

    def test_validate_failure_or_missing_claude_means_no_commit(self):
        with mock.patch.dict(os.environ, {"FAKE_RC": "1"}):
            rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("plugin validate", rep["steps"][-1])
        with mock.patch.dict(os.environ, {"KEEPSAKE_CLAUDE": str(self.tmp / "none")}):
            rc, rep = self.run_it()
        self.assertEqual(rc, 1)
        self.assertIn("claude CLI was not found", rep["steps"][-1])
        self.assertFalse(self.out.exists())


class TestThisRepo(unittest.TestCase):
    """The real classification: every tracked file of this checkout is in the manifest or left out with a reason."""
    def tracked(self):
        r = subprocess.run(["git", "-C", str(HERE), "ls-files", "-z"], capture_output=True, text=True, encoding="utf-8")
        if r.returncode:
            self.skipTest("not a git checkout")
        return [p for p in r.stdout.split("\0") if p]

    def manifest(self):
        return [l.strip() for l in (HERE / "scripts/public-manifest.txt").read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.startswith("#")]

    def test_every_tracked_file_is_classified_and_the_manifest_is_exact(self):
        tracked, m = self.tracked(), self.manifest()
        self.assertEqual([p for p in tracked if make_public.classify(p, m)[0] == "unknown"], [])
        self.assertEqual(sorted(set(m) - set(tracked)), [])  # no stale entry
        self.assertEqual(len(m), len(set(m)))

    def test_private_files_are_left_out(self):
        m = self.manifest()
        for p in ("NEXT-SESSION-PROMPT.md", "PLAN.md", "HANDOFF.md", "README.md", "eval/gold.json", "eval/RESULTS.md",
                  "b11-verify.html", "b7-publish.html", "docs/plans/x.md", "bench/.denylist", "bench/B10-SPIKE.md",
                  "bench/b9_spike.py", "state/x.json", "AGENTS.md.bak-1"):
            self.assertEqual(make_public.classify(p, m)[0], "exclude", p)
        for p in ("mind.py", "serve.html", "installer/macos/welcome.html", "test_make_public.py", "check.sh",
                  "SECURITY.md", "THREAT-MODEL.md", "CONTRIBUTING.md", "docs/README-user.md",
                  "bench/corpus/global/MEMORY.md", ".github/workflows/ci.yml", "scripts/make-public.sh",
                  "scripts/public-scan-allow.txt", "scripts/public-manifest.txt"):
            self.assertEqual(make_public.classify(p, m)[0], "export", p)


class TestPublicDocs(unittest.TestCase):
    """The public files B7b adds: SECURITY.md, THREAT-MODEL.md, CONTRIBUTING.md, the CI workflow, the public README."""
    def read(self, rel):
        return (HERE / rel).read_text(encoding="utf-8")

    def test_ci_runs_every_suite_on_hosted_runners_only(self):
        t = self.read(".github/workflows/ci.yml")
        code = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("self-hosted", code)
        self.assertNotIn("RUNNER_LABELS", code)
        self.assertEqual(set(re.findall(r"runs-on: (.+)", code)), {"${{ matrix.os }}", "windows-latest"})
        self.assertNotIn("secrets.", t)
        self.assertIn("permissions:\n  contents: read", t)
        self.assertEqual(t.count("if: ${{ !github.event.repository.private }}"), 2)
        for s in ("ubuntu-latest", "macos-latest", "runs-on: windows-latest", '"3.9"', '"3.12"', "sh check.sh",
                  '{ os: ubuntu-24.04, python: "3.9" }'):  # an image setup-python has a 3.9 build for
            self.assertIn(s, t)
        uses = re.findall(r"uses: (\S+)(.*)", t)
        self.assertTrue(uses)
        for ref, rest in uses:
            self.assertRegex(ref, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", ref)
            self.assertRegex(rest, r"# v\d+\.\d+\.\d+", ref)
        suites = re.search(r"^for f in (.+); do$", self.read("check.sh"), re.M).group(1).split()
        windows = t[t.index("  windows:"):]
        for suite in suites:  # the Windows job runs every Python suite check.sh runs
            self.assertIn(f"'{suite}'", windows)

    def test_every_checkout_drops_its_credentials(self):  # M9: ci.yml and installers.yml
        for wf in (".github/workflows/ci.yml", ".github/workflows/installers.yml"):
            t = self.read(wf)
            n = t.count("uses: actions/checkout@")
            self.assertGreater(n, 0, wf)
            self.assertEqual(len(re.findall(r"uses: actions/checkout@\S+[^\n]*\n\s+with:\n\s+persist-credentials: false",
                                            t)), n, wf)

    def test_threat_model_states_the_non_guarantees(self):
        t = self.read("THREAT-MODEL.md")
        for s in ("not a security boundary", "fake confirm", "read-only", "`stat`", "MEMORY.md", "tripwire",
                  "best-effort", "not encrypted", "claude -p", "127.0.0.1", "SECURITY.md"):
            self.assertIn(s, t)

    def test_security_and_contributing(self):
        sec = self.read("SECURITY.md")
        for s in ("Report a vulnerability", "Supported versions", "Scope", "Out of scope", "THREAT-MODEL.md"):
            self.assertIn(s, sec)
        con = self.read("CONTRIBUTING.md")
        for s in ("./check.sh", "Standard library only", "Tests first", "No model calls in the hooks", "Apache",
                  "python -I test_mind.py", "scripts/public-scan-allow.txt", "scripts/public-manifest.txt"):
            self.assertIn(s, con)

    def test_public_readme_holds_what_the_suites_expect_of_README(self):
        """docs/README-user.md becomes the public README.md, where test_plugin, test_install and test_bench read it."""
        t = self.read("docs/README-user.md")
        for s in ("claude plugin marketplace add", "claude plugin install keepsake@keepsake", "mind init",
                  "mind init --adopt-plugin", "mind uninstall", "claude plugin uninstall keepsake@keepsake", "python3",
                  "py -3", "Install with the wizard", "More info", "Run anyway", "Open", "keepsake-setup-", ".pkg",
                  "uninstall.sh", "Add or remove programs", "io.github.keepsake.pkg", "\n## Benchmark"):
            self.assertIn(s, t)
        self.assertNotRegex(t, r"(?<![\w.])keepsake\.pkg\b")


if __name__ == "__main__":
    unittest.main()
