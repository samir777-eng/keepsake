---
name: fern-security-rules
description: Every fern-garden Firestore collection has security rules that require request.auth.uid to equal the document's ownerId
metadata:
  type: project
  source: user
  created: 2026-05-18
---

A collection without rules fails the rules unit tests in CI.
