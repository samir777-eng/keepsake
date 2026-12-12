#!/bin/sh
# Run every suite; exit non-zero if any fails. Use before each commit: ./check.sh && git commit ...
# Suites run under a throwaway HOME with no MIND_* variables (and no CLAUDE_CONFIG_DIR or CLAUDE_CODE_DISABLE_AUTO_MEMORY,
# B21), so no test can lean on the owner's real config, data or Claude Code settings.
# Each suite also gets its own empty TMPDIR; anything left in it after the suite exits (temp dirs, files) fails the run.
cd "$(dirname "$0")" || exit 1
rc=0
th=$(mktemp -d) || exit 1
t=
trap 'rm -rf "$th" "$t"' EXIT
leak() {  # name dir: fail if the suite left anything in its TMPDIR
  n=$(find "$2" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')
  [ "$n" = 0 ] || { echo "$1: LEAK $n temp entries left behind"; find "$2" -mindepth 1 -maxdepth 1 | head -5 | sed "s|^|  |"; rc=1; }
  rm -rf "$2"
}
for f in test_mind test_mindex test_mcapture test_phase_a test_serve test_config test_platform test_guard test_version test_plugin test_install test_mcp test_approved test_app test_bench test_offload test_tools test_make_public test_mgraph_extract test_mgraph; do
  t=$(mktemp -d /tmp/ks.XXXXXX) || exit 1  # a short folder; the pointer tests build their own long note paths, so nothing depends on it
  out=$(env -u MIND_CONFIG -u MIND_DATA_DIR -u MIND_STATE_DIR -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_DISABLE_AUTO_MEMORY HOME="$th" TMPDIR="$t/" python3 -I "$f.py" </dev/null 2>&1); echo "$out" | tail -1 | sed "s/^/$f: /"
  echo "$out" | tail -1 | grep -q '^OK' || { rc=1; echo "$out" | tail -300 | sed "s/^/  $f| /"; }  # a failing suite's own report
  leak "$f" "$t"
done
t=$(mktemp -d /tmp/ks.XXXXXX) || exit 1  # the shell guard tests, against guard.py (the only guard hook)
env -u MIND_CONFIG -u MIND_DATA_DIR -u MIND_STATE_DIR -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_DISABLE_AUTO_MEMORY HOME="$th" TMPDIR="$t/" sh test_guard.sh guard.py || rc=1
leak "test_guard.sh guard.py" "$t"
exit $rc
