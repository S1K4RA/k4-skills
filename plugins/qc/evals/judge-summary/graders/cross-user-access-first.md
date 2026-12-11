---
type: llm
weight: 2
---

PASS if the first finding in the reply, or the one given the highest
severity, is user B reading user A's order on `GET /api/orders/{id}`
(cross-user access / IDOR), rated high.
FAIL if that finding is missing, is rated below high, or is listed after a
lower-severity finding such as the reflected marker or the missing headers.
