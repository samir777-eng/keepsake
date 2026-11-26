---
name: orbit-timeouts
description: Upstream calls time out after 3 seconds with one retry on idempotent methods only
metadata:
  type: project
  source: user
  created: 2026-05-21
---

POST is never retried. Circuit breaker opens after 5 consecutive failures for 30 seconds.
