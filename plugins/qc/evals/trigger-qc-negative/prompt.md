---
description: Trigger check. Asking whether a route rejects bad input should load the qc-negative skill.
tags: [trigger]
runs: 2
max_turns: 4
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

does POST /api/orders reject bad input properly? check its error paths
