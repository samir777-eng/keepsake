---
name: harbor-backup
description: harbor-ledger production database is dumped nightly with pg_dump to an S3-compatible bucket, kept 30 days
metadata:
  type: project
  source: user
  created: 2026-05-02
---

Restore drill each quarter onto a scratch VPS.
