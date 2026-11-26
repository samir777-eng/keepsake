---
name: harbor-dev-server-port
description: harbor-ledger dev server runs on port 8010
metadata:
  type: project
  source: user
  created: 2026-05-09
---

python manage.py runserver 8010; 8000 is taken by another project's container.

## History
- 2026-10-12: now: harbor-ledger dev server runs on port 8020 (Tamsin: "moved dev server to 8020 because the docs preview took 8010")
