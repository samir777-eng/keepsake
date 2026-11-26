---
name: orbit-healthcheck
description: Health endpoint is /healthz (liveness) and /readyz checks Redis and the identity service
metadata:
  type: project
  source: user
  created: 2026-03-08
---

readyz returns 503 while the JWKS cache is empty.
