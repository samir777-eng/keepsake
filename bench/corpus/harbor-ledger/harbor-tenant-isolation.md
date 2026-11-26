---
name: harbor-tenant-isolation
description: Every harbor-ledger query must filter by agency_id; the TenantManager adds it, raw SQL must add it by hand
metadata:
  type: project
  source: user
  created: 2026-05-23
---

A missing filter once showed one agency's invoices to another in staging. Tests in tests/test_tenancy.py cover each view.
