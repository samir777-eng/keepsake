---
name: orbit-rate-limit
description: Rate limiting is a token bucket per API key: 100 requests per minute, burst 20
metadata:
  type: project
  source: user
  created: 2026-04-16
---

Implemented in internal/ratelimit with Redis; 429 responses carry Retry-After.

## History
- 2026-10-20: now: Rate limiting is a token bucket per API key: 200 requests per minute, burst 40 (Tamsin: "doubled the orbit rate limit for the new dashboard")
