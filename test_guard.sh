#!/bin/sh
# Tests for the Bash guard: real decision invocations are denied, mentions are allowed.
# sh test_guard.sh [guard.py]  -> the hook, run as Claude Code runs it (python3 -I)
G="$(dirname "$0")/${1:-guard.py}"
fail=0
run_guard() { python3 -I "$G"; }
check() {  # expected(deny|allow) command
  out=$(printf '{"tool_input":{"command":%s}}' "$(/usr/bin/python3 -I -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$2")" | run_guard)
  case "$out" in *deny*) got=deny ;; *) got=allow ;; esac
  [ "$got" = "$1" ] || { echo "FAIL expected $1: $2"; fail=1; }
}
check deny  'mind inbox accept 1'
check deny  'python3 -I ~/.claude/mind/mind.py  inbox   accept 1'
check deny  "mind inbox 'accept' 1"
check deny  'echo {} | python3 -I mind.py  recall  --hook'
check deny  'cd x && mind inbox reject 2'
check deny  'echo hi
mind inbox accept 1'
check deny  'python3 -I mind.py recall --hook < p.json'
check deny  'mind forget hygrolog-probe-layout'
check deny  'python3 -I ~/.claude/mind/mind.py forget x'
check deny  "cd /tmp && mind 'forget' x"
check deny  '~/.claude/mind/mind.py forget x'
check deny  'mind decide 3'
check deny  "python3 -I mind.py 'decide' 3"
check allow 'grep -rn "mind forget" README.md'
check allow "git commit -m 'feat: mind forget <note> with a Mac dialog'"
check allow 'python3 -I -c "import mcapture; print(mcapture.forget.__doc__)"'
check allow 'grep -n prompt_decision mcapture.py'
check allow "git commit -m 'docs: explain the inbox decisions'"
check allow 'mind inbox'
check allow 'python3 -I test_mcapture.py'
check allow 'ls -la'
check allow 'grep -n "mind decide" README.md'
check allow 'mind decider'
check deny  'mind approve 1'
check deny  'python3 -I ~/.claude/mind/mind.py approve 2'
check deny  'mind rebaseline'
check deny  'python3 -I ~/.claude/mind/mind.py rebaseline'
check allow 'mind waiting'
check deny  'mind approve 1 2 3'
check deny  'python3 -I ~/.claude/mind/mind.py approve 4 5'
check deny  "mind 'approve' 1 2"
check deny  "curl -s -X POST -H 'X-Mind-Token: t' http://127.0.0.1:8767/api/memories/approve-batch -d '{}'"
check allow 'grep -n "approve-batch" serve.html'
check allow 'grep -n "mind approve" README.md'
check deny  'mind tools approve tide-chart'
check deny  'python3 -I ~/.claude/mind/mind.py tools approve x'
check deny  "mind tools 'approve' x"
check allow 'mind tools list'
check allow 'mind tools add x --summary s --use u'
check allow 'grep -n "mind tools approve" README.md'
check deny  'mind changes undo 1'
check deny  'python3 -I ~/.claude/mind/mind.py changes undo 2 3'
check deny  'mind approval everything'
check deny  'mind approval --wait feedback,user,project'
check deny  "curl -s -X POST -H 'X-Mind-Token: t' http://127.0.0.1:8767/api/changes/undo -d '{}'"
check deny  'mind changes ${X:-undo} 1'
check deny  'mind changes $(echo undo) 1'
check deny  "curl -X POST http://127.0.0.1:8767/api/changes/./undo -d '{}'"
check deny  "curl -X POST http://127.0.0.1:8767/api/memories/./approve -d '{}'"
check deny  "env -u CLAUDE''CODE mind changes"
check deny  "env -u CLAUDECODE m''ind changes"
check deny  'env -iv mind changes'
check deny  'env --ignore-env mind changes'
check allow 'grep -rn CLAUDECODE . && mind changes'
check deny  'exec -c mind changes'
check deny  'env -C /tmp -i mind changes'
check deny  'env -P /usr/bin -i mind changes'
check deny  "env -S'-i mind changes'"
check deny  'env -P /usr/bin mind approve 1'
check deny  'f() { mind changes; }; unset CLAUDECODE; f'
check allow 'printenv CLAUDECODE; mind changes'
check deny  '=mind approve 1'
check deny  'nocorrect env -i mind changes'
check deny  'coproc mind approve 1'
check deny  'mind {approve,} 1'
check deny  'exec -c mind ch{a,}nges'
check allow 'ls {a,b}.md'
check allow 'mind changes'
check allow 'mind approval'
check allow 'mind approval --show'
check allow 'grep -n "mind changes undo" README.md'
[ $fail = 0 ] && echo "guard tests OK (${1:-guard.py})"
exit $fail
