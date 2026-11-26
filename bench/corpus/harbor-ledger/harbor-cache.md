---
name: harbor-cache
description: harbor-ledger caches the dashboard totals in Redis for 5 minutes per agency
metadata:
  type: project
  source: user
  created: 2026-03-03
---

Cache key dash:{agency_id}; invalidated when an invoice is paid.

## History
- 2026-09-02: now: harbor-ledger caches the dashboard totals in Redis for 2 minutes per agency (Tamsin: "dashboard felt stale, cut the cache to 2 minutes")
