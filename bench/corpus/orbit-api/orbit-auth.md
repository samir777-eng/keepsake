---
name: orbit-auth
description: orbit-api validates JWTs from the identity service with keys fetched from its JWKS endpoint, cached 10 minutes
metadata:
  type: project
  source: user
  created: 2026-05-01
---

Tokens must carry aud orbit. Clock skew allowance 30 seconds.
