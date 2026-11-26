---
name: harbor-celery-queue
description: Celery runs two queues: default and pdf; PDF rendering is isolated because WeasyPrint is memory-hungry
metadata:
  type: project
  source: user
  created: 2026-05-04
---

The pdf worker runs with concurrency 2 and max-tasks-per-child 50.
