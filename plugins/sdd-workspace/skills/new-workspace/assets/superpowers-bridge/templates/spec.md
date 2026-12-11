<!--
Delta spec template for a change.

This template shows the 4 kinds of delta section. Use the ones you need:
- ADDED / MODIFIED / REMOVED / RENAMED
File name and place: openspec/changes/<change-name>/specs/<capability>/spec.md
(`<capability>` matches the folder name openspec/specs/<capability>/)

Hard format rules (OpenSpec validates them):
- A Requirement sentence MUST contain `SHALL` or `MUST`
- Every Requirement MUST have at least one `#### Scenario:`
- A Scenario MUST be level 4 (`####`). Level 3 or a bullet fails silently
-->

## ADDED Requirements

<!-- New behaviour. List the Requirements this change adds to the capability. -->

### Requirement: <!-- requirement name -->
<!-- requirement text: must contain SHALL or MUST -->

#### Scenario: <!-- scenario name -->
- **WHEN** <!-- condition -->
- **THEN** <!-- expected outcome -->

---

## MODIFIED Requirements

<!--
Changes to an existing Requirement. **MUST use exactly the same normalized
header as openspec/specs/<capability>/spec.md** (compared case-sensitively
after trimming). Otherwise the delta apply at archive time fails because it
cannot find the requirement.

**MUST give the full content after the change** (not only a diff), because
OpenSpec archive applies MODIFIED by replacing the whole text.
-->

### Requirement: <!-- the same header as in the existing spec -->
<!-- the full requirement text after the change: contains SHALL or MUST -->

#### Scenario: <!-- scenario name (may be new or changed) -->
- **WHEN** <!-- condition -->
- **THEN** <!-- expected outcome -->

---

## REMOVED Requirements

<!--
Removes an existing Requirement. MUST include a Reason and a Migration note, so
a reviewer understands why it goes and what existing callers should do.
-->

### Requirement: <!-- the header to remove, exactly as in the existing spec -->

**Reason**: <!-- why it is removed -->

**Migration**: <!-- how existing callers and dependants should adjust -->

---

## RENAMED Requirements

<!--
Renames a Requirement header. Fixed format: FROM / TO with the header in a code span.
If both the name and the content change, list the rename under RENAMED **and**
write the full content once more under MODIFIED with the **new** header.

Apply order at archive time: RENAMED → REMOVED → MODIFIED → ADDED
-->

- FROM: `### Requirement: <Old Name>`
- TO: `### Requirement: <New Name>`
