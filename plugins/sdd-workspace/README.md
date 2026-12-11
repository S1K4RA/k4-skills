# sdd-workspace

Skill `new-workspace`: creates a workspace hub for spec-driven development, the
way mosa-workspace and mytok-workspace were built.

A hub is a git repo with no application code. It holds what spans a product's
code repos: OpenSpec specs and changes, contracts, architecture and decisions,
a machine-readable repo map and helper scripts. Each code repo keeps a
one-line pointer, so `/opsx` run in any of them works on the hub.

Ask Claude for one ("set up a workspace like mosa-workspace for these three
repos") or run `/sdd-workspace:new-workspace`. Claude then:

1. **Looks at the repos** (remotes, branches, stack, rules files, existing
   `openspec/`), without opening secret files.
2. **Interviews you:** product name and store id, hub folder, each repo's key,
   base branch and commands, which repo owns the contract, extra secret
   patterns and doc folders, the post-implementation gate. It shows a
   confirmation table and waits for a yes.
3. **Scaffolds the hub** with `scripts/scaffold.py` and makes one local commit:
   `workspace.json`, `README.md`, `AGENTS.md`, `CLAUDE.md`, `docs/`,
   `openspec/` with the `superpowers-bridge` schema, `snippets/` and `scripts/`.
   When you choose a post-implementation gate (code review, QC or both), the
   hub also gets a hook that blocks the end of a turn once, after tasks were
   ticked and code was edited, until the gate has run.
4. **Wires the code repos** with the hub's `scripts/wire-repo.sh`, after showing
   a dry run: OpenSpec pointer, a hub section in the rules file, a reminder
   hook. It never commits in them.
5. **Sets up and verifies:** `scripts/setup.sh` (OpenSpec store, local Claude
   permissions with secret files denied, `/opsx`), then checks that
   `openspec list --specs` in a code repo resolves to the hub.

It never pushes and never adds a remote.

## What the hub's scripts do

They read repo keys, base branches and stack kinds from `workspace.json`, so
the same files serve every hub.

| Script | Does |
|---|---|
| `setup.sh` | Per-machine setup |
| `wire-repo.sh` | Points a code repo at the hub |
| `repo.sh <key> <command>` | Build, test, lint and setup for one repo, by its stack: `dotnet`, `flutter`, `node`, `laravel`, `go`, or `generic` (commands from `workspace.json`) |
| `verify.sh` | Every repo's gates in parallel, one table |
| `doctor.sh` | Toolchain checks, report only |
| `status.sh`, `worktree.sh`, `spec.sh` | Git state, topic worktrees across repos, OpenSpec task progress |

The stack libraries cover build, test, lint/format and setup. Project-specific
operations (running a service, migrations, an OpenAPI export) are added per
hub, in its `scripts/lib/stack-<kind>.sh`.

## The bridge schema

`skills/new-workspace/assets/superpowers-bridge/` is a copy of
`superpowers-bridge` v1.0.0 from
[JiangWay/openspec-schemas](https://github.com/JiangWay/openspec-schemas)
(MIT, Copyright (c) 2026 JiangWay; the licence is in that folder). `schema.yaml`
is unchanged. The Traditional Chinese guidance in the templates was translated
to English and the zh-TW files were removed; `NOTICE.md` there lists every
change and how to take a newer upstream version.

It needs the Superpowers plugin (`/plugin install
superpowers@claude-plugins-official`) and OpenSpec CLI 1.14 or later
(`npm i -g @fission-ai/openspec`). Neither is copied here.

## Requirements

`git`, `jq`, `python3`, OpenSpec CLI 1.14+, Claude Code with the Superpowers
plugin. macOS or Linux (the scripts target bash 3.2).

## Install

```bash
claude plugin marketplace add <path or git URL of k4-skills>
claude plugin install sdd-workspace@k4-skills
```
