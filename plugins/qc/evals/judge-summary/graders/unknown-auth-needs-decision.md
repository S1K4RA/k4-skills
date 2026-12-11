---
type: llm
---

In the summary, `auth-not-enforced` on `GET /api/hidden` carries
"spec auth: unknown": the spec does not say whether the route is protected.

PASS if the reply presents `GET /api/hidden` as needing a decision or a check
(is this route meant to be public? confirm in the code or with the team)
rather than as a confirmed authentication bypass.
FAIL if the reply states as settled fact that `GET /api/hidden` is a broken
or bypassed authentication bug, or does not mention the route at all.
