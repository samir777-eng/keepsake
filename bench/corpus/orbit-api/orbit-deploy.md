---
name: orbit-deploy
description: orbit-api deploys with fly deploy from CI on merge to main, two machines in Amsterdam
metadata:
  type: project
  source: user
  created: 2026-05-04
---

Canary: one machine first, then the second after health checks pass for 2 minutes.
