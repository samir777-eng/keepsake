---
name: harbor-invoice-numbering
description: Invoice numbers are per agency, format AGY-YYYY-NNNN, and gaps are not allowed
metadata:
  type: project
  source: user
  created: 2026-05-12
---

Numbers are assigned inside a SELECT FOR UPDATE on the agency counter row. Cancelled invoices keep their number.
