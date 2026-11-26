---
name: feedback-prefer-stdlib
description: For small scripts prefer the Python standard library over adding a dependency
metadata:
  type: feedback
  source: user
  created: 2026-05-16
---

A helper script should run on a fresh machine with only python3. Requests or click are not worth a requirements file for a 50-line tool.
