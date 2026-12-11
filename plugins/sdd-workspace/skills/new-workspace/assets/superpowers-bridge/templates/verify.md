# Verification Report

> The `openspec-verify-change` skill writes this file after apply is done, to
> confirm the implementation agrees with specs, design and tasks. For a failed
> check, go back to the artifact, fix it, and run verify again.

**Change**: `<change-name>`
**Verified at**: `YYYY-MM-DD HH:mm`
**Verifier**: `<who / which agent>`

---

## 1. Structural Validation (`openspec validate --all --json`)

- [ ] Every item has `"valid": true`

**Result**:

```text
<paste a summary of the openspec validate --all output>
```

If any item failed, list its id and issues:

| Item | Type | Issues |
|---|---|---|
| — | — | — |

---

## 2. Task Completion (`tasks.md`)

- [ ] Every `- [ ]` is now `- [x]`

**Unfinished tasks** (if any):

| Task | Why unfinished | Blocks archive? |
|---|---|---|
| — | — | — |

---

## 3. Delta Spec Sync State

For each capability folder under `openspec/changes/<name>/specs/`, compare with
`openspec/specs/<capability>/spec.md`:

| Capability | Sync state | Note |
|---|---|---|
| — | ✓ synced / ✗ to sync / N/A | — |

---

## 4. Design / Specs Coherence Spot Check

Sample the decisions in `design.md` and check that each shows up in the
Requirements and Scenarios of `specs/*.md`:

| Sample | design says | specs say | Gap |
|---|---|---|---|
| — | — | — | — |

**Drift warnings** (non-blocking):

- <list them, or write "none">

---

## 5. Implementation Signal

- [ ] The worktree has no unstaged files
- [ ] Every related commit is pushed

**Commit range** (if known): `<from-sha>..<to-sha>`

---

## 6. Front-Door Routing Leak Detector (warning, non-blocking)

Design output should not land in `docs/superpowers/specs/` (the brainstorm
artifact's output redirection sends it to
`openspec/changes/<name>/brainstorm.md`).

Check:

```bash
ls docs/superpowers/specs/*.md 2>/dev/null
```

- [ ] No files, or the files there are legitimate leftovers from before the schema was installed

**Leaks** (if any):

| File | Content already captured in the change? | Suggested action |
|---|---|---|
| — | — | — |

> This does not block archive. A leak produced by a cycle run with the schema
> installed should be moved into `openspec/changes/<name>/brainstorm.md` or
> `design.md`, then the original file deleted.

---

## 7. Deferred Manual Dogfood vs Automated Test Equivalence

For every manual dogfood or smoke task marked `[~]` (deferred) in plan.md, list
the automated test that covers the same ground. With no equivalent automated
test, the item is a **real gap**, not a reasonable deferral: record it under
Misses in the retrospective.

| Deferred dogfood (plan §) | Equivalent automated test | Coverage assessment | Real gap? |
|---|---|---|---|
| Example: §11.3 `compose up + curl /actuator/health` | `AppIntegrationApplicationTests` (Testcontainers, 24s) | Spring context boots + Flyway runs + main beans are injected | ❌ covered |
| — | — | — | — |

> **How to judge**:
> - "Equivalent" = the automated test's assertions are a superset of what the manual dogfood would assert
> - "Coverage assessment" = the layers really touched (context / DB schema / wiring / HTTP path / etc.)
> - With any row marked "Real gap = ✅", the Overall Decision may still be PASS, but the retrospective must carry a follow-up item

> **When this section may stay empty**: when plan.md has no row marked `[~]`
> (empty means PASS). As soon as plan.md has any `[~]`, list every one here;
> otherwise the Overall Decision drops to FAIL.

---

## Overall Decision

- [ ] ✅ PASS — go on to finishing-a-development-branch and archive
- [ ] ⚠️ PASS WITH WARNINGS — go on, but note: `<explain>`
- [ ] ❌ FAIL — go back to the failed artifact, fix it, run verify again

**Next step**:

<say what happens next>
