#!/bin/sh
# Refresh the development plugin (scripts/dev-install.sh) to this checkout's last commit; new sessions pick it up.
set -eu
claude plugin marketplace update keepsake-dev
claude plugin update keepsake@keepsake-dev
