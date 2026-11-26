#!/bin/sh
# PreToolUse(Bash) tripwire for memory decisions. NOT a security boundary: the real gate is the Mac dialog that
# mcapture.accept() shows itself (/usr/bin/osascript). This only stops a forged decision being *invoked* the obvious
# ways: `mind inbox accept|reject …`, `mind forget|decide|approve|rebaseline …`, `mind tools approve …` (B13) and piping a prompt into `mind.py recall --hook`. Mentions in text, greps,
# commit messages and docs are allowed. Whitespace is collapsed before matching; odd JSON fails open.
cmd=$(/usr/bin/python3 -I -c 'import sys,json,re
try: print(re.sub(r"[ \t]+"," ",re.sub(r"[\r\n]+"," ; ",json.load(sys.stdin).get("tool_input",{}).get("command",""))))
except Exception: pass' 2>/dev/null)
if printf '%s' "$cmd" | /usr/bin/grep -Eq "(^|[;&|(] ?)([^ ;&|]*/)?(mind|mind\.py|python3? (-[A-Za-z]+ )*[^ ;&|]*mind\.py) (inbox ['\"]?(accept|reject)|tools ['\"]?approve|['\"]?(forget|decide|approve|rebaseline))\b|\| ?(python3? (-[A-Za-z]+ )*)?[^ ;&|]*mind(\.py)? recall --hook|mind(\.py)? recall --hook ?<"; then
  # the reason names the configured user (mconfig refuses quotes, backslashes and control characters: JSON-safe)
  why=$(/usr/bin/python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import mconfig; print(mconfig.guard_reason())' "$(dirname "$0")" 2>/dev/null)
  [ -n "$why" ] || why="Memory decisions are made only by the user (they type the decision in the chat and click Save)."
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"%s"}}\n' "$why"
fi
exit 0
