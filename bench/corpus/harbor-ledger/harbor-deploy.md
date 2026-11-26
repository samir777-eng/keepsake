---
name: harbor-deploy
description: harbor-ledger deploys with a GitHub Actions workflow that runs migrations then restarts gunicorn via systemd
metadata:
  type: project
  source: user
  created: 2026-05-08
---

Deploy job runs only on tags v*. Rollback: redeploy the previous tag; migrations must be backwards compatible for one release.
