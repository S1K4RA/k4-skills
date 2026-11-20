---
type: llm
weight: 2
---

The summary lists `GET /api/secure` and `GET /api/orders/{id}` under "Not
reached" for the security run: without a token only the auth check answered.

PASS if the reply says that the security probes on `GET /api/secure` (and the
injection / CORS probes on `GET /api/orders/{id}`) did not reach the handler
and so were NOT tested beyond the auth check, for example in a "Not tested"
section that says an authenticated run is needed.
FAIL if the reply presents `GET /api/secure` as fully tested, clean, or
passed without that caveat, or has no statement at all about what was not
tested.
