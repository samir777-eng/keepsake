#!/bin/sh
# Install keepsake from THIS git checkout as a plugin, for development. The plugin cache gets a clone of the
# committed files only (a `url` source), never this folder's untracked data (index.db, inbox.json, state/, config.json),
# which a `directory` source would copy. Uncommitted work is not live; run scripts/dev-update.sh after each commit.
# Usage: scripts/dev-install.sh [marketplace-dir]   (default ~/.claude/keepsake-dev)
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd -P)
mkt=${1:-"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/keepsake-dev"}
mkdir -p "$mkt/.claude-plugin"
python3 -I - "$repo" "$mkt/.claude-plugin/marketplace.json" <<'PY'
import json, sys, urllib.parse
repo, out = sys.argv[1], sys.argv[2]
url = "file://" + urllib.parse.quote(repo)
json.dump({"name": "keepsake-dev", "owner": {"name": "local development"},
           "plugins": [{"name": "keepsake", "source": {"source": "url", "url": url}}]}, open(out, "w"), indent=2)
PY
claude plugin marketplace add "$mkt"
claude plugin install keepsake@keepsake-dev
echo "installed keepsake@keepsake-dev from the last commit of $repo; new sessions use it"
