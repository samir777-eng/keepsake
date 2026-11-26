#!/bin/sh
# Build the public keepsake tree locally (B7b): allowlist export of HEAD, fail-closed scans, the export's own
# check.sh, `claude plugin validate`, then `git init` + one commit by a neutral identity. No remote, no push.
# Usage: scripts/make-public.sh OUT_DIR [--report FILE] [--keep-on-failure]   (see scripts/make_public.py)
exec python3 -I "$(dirname "$0")/make_public.py" "$@"
