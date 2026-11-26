---
name: orbit-feedback-errors
description: In orbit-api, wrap errors with %w and context; never panic in request handlers
metadata:
  type: feedback
  source: user
  created: 2026-05-06
---

A panic in a handler took down a machine before the recover middleware existed.
