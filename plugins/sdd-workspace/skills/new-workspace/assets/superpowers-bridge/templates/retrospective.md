# Retrospective: <change-name>

> Written: <YYYY-MM-DD> (after verify passed)
> Commit range: `<base-sha>..<head-sha>`
> Worktree: <path or "merged to main">

---

## 0. Evidence

> The numbers up front. The Wins and Misses bullets below cite them, so each
> line need not repeat [evidence: ...]. When the retro is written cold (some
> time after the cycle ended), `git log` + `tasks.md` + the commit messages
> should be enough to rebuild this section.

- **Commit range**: `<base-sha>..<head-sha>` (<n> commits)
- **Diff size**: <+X / -Y lines across N files>
- **Tasks done**: <x>/<y> (`grep -cE '^\s*- \[x\]' tasks.md` → x; the regex allows indented sub-tasks)
- **Active hours**: <estimate>
- **Subagent dispatches**: <count or "n/a">
- **New external dependencies**: <list, with license + version, or "none">
- **Bugs encountered post-merge**: <count, one-line each, or "none">
- **OpenSpec validate state at archive**: <pass / fail / not-run>
- **Test coverage signal**: <e.g. jacoco %, pytest count, vitest count, or "n/a">

Commit chain (in time order):

```
<base-sha> <one-line summary>
...
<head-sha> <archive commit one-line>
```

---

## 1. Wins

- [evidence: <commit/file/test>] <description>

## 2. Misses

- 🔴 [blocking | evidence: ...] <description>
- 🟡 [painful  | evidence: ...] <description>
- 📌 [nit      | evidence: ...] <description>

## 3. Plan deviations

| Plan task | What changed | Why |
|-----------|--------------|-----|
| 1.2       | ...          | ... |

## 4. Skill / workflow compliance

| Skill                                            | Used |
|--------------------------------------------------|------|
| superpowers:brainstorming                        |      |
| superpowers:writing-plans                        |      |
| superpowers:using-git-worktrees                  |      |
| superpowers:subagent-driven-development          |      |
| (transitive) superpowers:test-driven-development |      |
| (transitive) superpowers:requesting-code-review  |      |
| superpowers:finishing-a-development-branch       |      |

> **Default expectation**: all ✓. Every skill is part of the schema's design,
> so skipping one is the exception. Any ✗ must be explained, with a way to
> prevent it, in the `### Deliberately Skipped Skills` subsection below.

### Deliberately Skipped Skills

> Skipping a skill is an escape hatch in the design, not the normal path.
> Every ✗ must answer the three questions below. An empty section (all green)
> is the expected state.

- **`<skill name>`**
  - **What was skipped**: <the whole skill, or which sub-step>
  - **Why this cycle**: <the concrete condition in this cycle. Vague reasons such as "not needed", "too small", "no time", "blocked by an external dependency" or "the skill's output looked wrong" are not accepted: name the real trigger (a commit, a log line, an observed behaviour)>
  - **How to prevent recurrence**: how does the next cycle avoid skipping under the same conditions? Pick one:
    - `schema graph fix`: name the part of schema.yaml to change
    - `skill description tightening`: name the skill and the frontmatter or instruction to change
    - `CLAUDE.md trigger`: name the routing rule to add to the adopter CLAUDE.md.fragment
    - `scope-judgment rule`: say how the scope of such a cycle should be read
    - `one-off — schema boundary case, no prevention possible`: but say exactly why it is a boundary case (a vague reservation is not accepted)

> **Relation to §6 Promote candidates**: the same skill with the same
> `How to prevent` answer across several cycles → promote the pattern to §6 and
> open a schema or skill PR. Do not let it pile up into "the usual".

## 5. Surprises

- <assumption that turned out wrong>

## 6. Promote candidates → long-term learning

Write each candidate as a `- [ ]` checklist item:

- Title: severity emoji (🔴/🟡/📌) + the learning in one sentence
- `→ **Promote to** <destination>`(memory / CLAUDE.md / schema / skill / one-off)
- A two-line body (it matches the body schema of a superpowers feedback memory):
  - `> **Why**: <reason; often a past incident or strong preference>`
  - `> **How to apply**: <when/where this guidance kicks in>`

An unchecked `- [ ]` means the candidate is not promoted yet. Carry it to the
next cycle's retro for another look, or keep it as something to watch across
cycles.

> **Carry-forward**: when writing the next cycle's retro, run
> `grep -A 5 '^- \[ \]' openspec/changes/archive/*/retrospective.md` to pull
> out earlier unchecked candidates. For each one, decide: carry it forward to
> this cycle's §6, promote it now, or mark it stale and stop tracking it.

Examples:

- [ ] 🔴 **<short rule>** → **Promote to memory** (type: feedback)
  > **Why**: <past incident or strong preference that motivated this rule>
  > **How to apply**: <which file / cycle phase / decision moment this kicks in>

- [ ] 🟡 **<another candidate>** → **Promote to project CLAUDE.md** (section in `<path/to/CLAUDE.md>`)
  > **Why**: ...
  > **How to apply**: ...

- [ ] 📌 **<third candidate>** → **One-off** (recorded only, not promoted)
  > **Why**: <why it doesn't generalize>
