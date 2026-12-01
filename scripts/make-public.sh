#!/bin/sh
# Build the public keepsake tree locally (B7b): allowlist export of HEAD, fail-closed scans, the export's own
# check.sh, `claude plugin validate`, then `git init` + one commit by a neutral identity (no remote, no push).
# Usage: scripts/make-public.sh OUT_DIR [--report FILE] [--keep-on-failure]   (see scripts/make_public.py)
#        scripts/make-public.sh --update CLONE --message MSG [--push] [--report FILE]   (B15: lay a fresh READY export
#        over a clean checkout of the published repository, one neutral commit, then `git push origin HEAD:main` only with --push)
exec python3 -I "$(dirname "$0")/make_public.py" "$@"
