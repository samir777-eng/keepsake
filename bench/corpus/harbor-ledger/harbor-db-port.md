---
name: harbor-db-port
description: harbor-ledger local Postgres runs in Docker on port 5433 so it does not clash with the system Postgres
metadata:
  type: project
  source: user
  created: 2026-05-07
---

docker compose up db; DATABASE_URL in .env.example points at localhost:5433.
