---
description: Trigger check. Asking for boundary cases should load the qc-edge skill.
tags: [trigger]
runs: 2
max_turns: 4
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

check the edge cases on the pagination params of /api/items: page 0, huge page sizes, that kind of thing
