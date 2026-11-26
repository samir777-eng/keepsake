# Contributing to keepsake

Thank you for helping. keepsake holds people's private notes and decides what goes into their model's context, so the
bar is: small changes, tests first, and claims in the docs that are true.

## Ground rules

- **Standard library only.** Python 3.9 or newer, no third-party packages. Ollama is optional and reached over its
  local HTTP API.
- **No model calls in the hooks.** Recall, the guard, session start and the subagent rules are deterministic Python
  and must stay fast (the prompt hook has a budget of tens of milliseconds). The only model call is the capture step,
  which runs `claude -p` in a detached job after the session ends, and it only proposes.
- **Nothing is saved, approved or deleted without the user's dialog.** Do not add a path around `confirm()`. Never
  run a command that makes a memory decision while developing (`memory accept`, `mind approve`, `mind forget`, ...):
  test through the Python functions with a fake confirm, as the existing tests do.
- **Privacy.** Logs record note names and scores, never prompts or note text. Do not add telemetry or network calls.
- **Docs follow behaviour.** If a change alters what users see or what keepsake guarantees, update `README.md`
  (`docs/README-user.md`, which is the same text) and `THREAT-MODEL.md` in the same pull request.

## Tests first

1. Write the test that shows the bug or the missing behaviour, and watch it fail.
2. Make the smallest change that makes it pass.
3. Run every suite:

   ```sh
   ./check.sh
   ```

   Each suite runs under a throwaway `HOME` with no `MIND_*` variables, so a test never sees your real config or
   notes, and each gets its own empty `TMPDIR`: the run fails if a suite leaves anything behind. Use `tmpdir(self)`
   and `use_config(self, ...)` from `test_mind.py` for temp folders and settings.

   On Windows (no POSIX `sh`), run the suites one by one: `python -I test_mind.py`, `python -I test_mindex.py`, and so
   on for every `test_*.py` that `check.sh` lists; the shell guard tests (`test_guard.sh`) and the temp-leak check do
   not run there.

Test data must be made up: no real names, paths, hostnames, keys or text copied from anyone's memory notes. A test
that checks secret detection should build its fake key at run time (`"gh" + "p_" + ...`), so the file holds no
token-shaped string. When a literal is really needed (some older tests have them), the maintainers review that exact
line and list it in `scripts/public-scan-allow.txt` (a hash of the file name and the line, the kind of finding and the reason; the
same file holds reviewed public checksums and action commit pins); the release scan accepts only those lines, and an
edited line is flagged again. Private names and home paths are never accepted that way.

A new file ships only when it is listed in `scripts/public-manifest.txt`; add it there in the same pull request.

## Pull requests

- One logical change per pull request, with its tests and docs.
- Say what changed, why, and how you checked it (the `./check.sh` output, and anything you tried by hand).
- CI runs the suites on Ubuntu, macOS and Windows with Python 3.9 and 3.12 (`.github/workflows/ci.yml`), on
  GitHub-hosted runners.
- For a security problem, do not open a pull request or issue first: see `SECURITY.md`.

## License

keepsake is under the Apache License 2.0 (`LICENSE`). By contributing you agree that your contribution is licensed
under the same terms.
