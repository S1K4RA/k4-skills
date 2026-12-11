---
name: new-workspace
description: Use when the user wants a workspace, hub or "workspace repo" for spec-driven development across one or more code repos - a central place for OpenSpec specs and changes, cross-repo docs and contracts, with the code repos pointed at it - or asks for something "like mosa-workspace" or "like mytok-workspace", to "set up OpenSpec with Superpowers for this product", to "set up SDD for these repos", or to add another code repo to such a hub.
---

# New spec-driven-development workspace

Builds a **hub**: a git repo with no application code that holds everything
spanning a product's code repos. OpenSpec specs and changes live there (schema
`superpowers-bridge`, which runs each OpenSpec step through a Superpowers
skill), next to contracts, architecture and decisions, a machine-readable repo
map (`workspace.json`) and helper scripts. Each code repo keeps only a pointer
(`openspec/config.yaml` with `store: <name>`), so `/opsx` run anywhere lands in
the hub.

The deterministic part comes from `scripts/scaffold.py` and `assets/`. The
hub's scripts read every repo key, branch and stack from `workspace.json`, so
they are copied unchanged. Your work is the interview, the spec file, the
project knowledge the scaffold cannot know, and the wiring and checks.

## Ground rules

- **Never open secret files** while looking at the code repos: `.env*`,
  `appsettings*.json`, `config.*.json`, service-account JSON, keystores, keys.
  To learn a stack, read manifests (`go.mod`, `pubspec.yaml`, `package.json`,
  `composer.json`, `*.sln`, `*.csproj`) and rules files. Note secret file
  *names* for the deny list without reading them.
- **The code repos are someone else's working trees.** Two hub scripts write
  to them, and nothing else should: `scripts/wire-repo.sh` (pointer, hub
  section, reminder hook; run it only after showing its `--dry-run` output and
  getting a yes) and `scripts/setup.sh` (adds the `/opsx` commands and
  `openspec-*` skills under each wired repo's `.claude/`). Never stage, commit,
  switch branches or push in them.
- **Never push, never add a remote.** The scaffold makes one local commit in
  the hub. The user creates the remote.
- **A repo with its own `openspec/specs` or `openspec/changes` is not wired
  until those are moved.** `wire-repo.sh` refuses it. Two OpenSpec roots mean
  specs that silently stop being shared.

## Workflow

Track these steps as a todo list.

1. **Look before asking.** For each candidate repo (the folders the user named,
   and siblings of the current folder): `git remote get-url origin`, the
   default and current branch, which rules files exist (`CLAUDE.md`,
   `AGENTS.md`, `AGENT.md`, `.github/copilot-instructions.md`), whether it has
   an `openspec/` folder and what is in it, and its stack kind from the table
   below. Facts you found become defaults in the interview, not questions.

2. **Interview.** Read `references/interview.md` and follow its rounds with
   AskUserQuestion. Skip what the user or the repos already answered. End with
   the confirmation table and wait for a yes.

3. **Write the spec and scaffold.** `python3 <skill-dir>/scripts/scaffold.py
   --example` prints a full spec. Write the spec JSON to a temporary folder
   (not into a repo; delete it when the hub is committed), then:

   ```bash
   python3 <skill-dir>/scripts/scaffold.py --spec <spec.json> --check   # validates, lists the files
   python3 <skill-dir>/scripts/scaffold.py --spec <spec.json> --git     # creates the hub, one commit
   ```

   It refuses a `hub_dir` that exists and is not empty. Don't work around
   that: ask the user for another folder.

   Spec fields. Top level: `name`, `title`, `hub_dir` (absolute) and `repos`
   are required; `description`, `hub_base_branch` (default `main`),
   `contract_owner` (a repo key), `docs` (extra doc folders), `gate`
   (`code_review`, `qc`), `secret_globs` (extra deny patterns) and
   `extra_commands` (extra tools a hub session may run without a prompt) are
   optional. Per repo: `key`, `title`, `kind`, `base_branch` and `stack` (a
   one-line description) are required, plus one of `path`, `folder` or
   `remote` to name it. Leave out what does not apply:
   - `path`: where it is on this machine. Leave it out for an `optional` repo
     that is not cloned.
   - `remote`: leave it out when the repo has no origin yet.
   - `rules`: the rules files that exist. For a repo with none, leave it out:
     it defaults to `CLAUDE.md`, which wiring creates.
   - `build`, `test`, `lint`, `install`: commands, required only for `generic`.
   - `solution`, `test_project` (dotnet); `build_args`, `mobile` (flutter);
     `release_branch`; `owns`; `repo_docs`.

4. **Wire the code repos.** From the hub:

   ```bash
   scripts/wire-repo.sh --all --dry-run
   ```

   Show the output and ask. It exits 1 when it refuses a repo, which is
   expected for a repo with its own OpenSpec content. After a yes, run it
   without `--dry-run`. If a permission guard blocks the script because it
   writes a repo's Claude Code hook, give the user the command to run
   themselves.

   For a refused repo, ask whether to move its OpenSpec content into the hub
   now. If yes:
   - copy the repo's `openspec/specs/*` and `openspec/changes/*` (with
     `archive/`) into the hub's `openspec/`, keeping folder names, and commit
     them in the hub;
   - with the user's yes, delete `openspec/specs`, `openspec/changes` and
     `openspec/schemas` in the repo's working tree (plain `rm -r`; stage
     nothing). An empty `specs/` or `changes/` folder does not cause a refusal;
   - run `scripts/wire-repo.sh <key>` again. It replaces the repo's old
     `openspec/config.yaml` with the pointer, and the dry run says so;
   - run `scripts/spec.sh validate` in the hub and report any failure in the
     moved specs. Don't rewrite them to make it pass.

5. **Add what the scaffold cannot know.** In the new hub:
   - `docs/MIGRATION.md`: list the real docs that should move to the hub and
     the ones that stay, from what you saw in step 1, and what step 4 moved.
   - `docs/INDEX.md`: add a row for each existing doc worth routing to.
   - `AGENTS.md`: add project rules the user stated (for example "ask before
     adding a backend service"), and join keys the product has (endpoint ids,
     ticket ids).
   - `openspec/config.yaml`: add product-specific rules under `rules:` when the
     user named any (for example "cite endpoint ids, never copy the table").
   Keep these short. An empty section is better than an invented one.

6. **Set up and verify.** Run each and read the output:

   ```bash
   scripts/setup.sh                                  # status block: every repo "openspec -> hub; pointer present; hook present"
   openspec schema validate superpowers-bridge       # in the hub
   (cd <one code repo> && openspec list --specs)     # first line starts: Using OpenSpec root: <name> (<hub path>)
   scripts/doctor.sh                                 # hub tools + each repo's toolchain
   ```

   `scripts/verify.sh` runs every repo's build and tests. Ask before running
   it: it can take minutes, and a Laravel or integration test suite may touch
   a shared database (the Laravel gate runs the Unit suite only, for that
   reason).

7. **Commit and hand over.** `setup.sh` installed the `/opsx` commands and
   skills into the hub's `.claude/`: commit them and your step 5 edits in the
   hub. Then tell the user, in this order: what was created and where; the
   uncommitted changes waiting in each code repo for them to review and commit
   (the pointer, the rules-file section, the hook and its registration, and
   the `/opsx` files under `.claude/`; `git status --short` per repo); anything `doctor.sh`
   flagged; that they add the hub's remote and push; that the Superpowers
   plugin must be installed for `/opsx` to pass its PRECHECK; and to restart
   the Claude session in the hub so the new permissions load.

## Stack kinds

`kind` picks the helper library a repo gets (`scripts/lib/stack-<kind>.sh`),
which defines its commands, its verify gates and its doctor checks.

| Marker in the repo | `kind` | Verify gates |
|---|---|---|
| `*.sln`, `*.slnx`, `*.csproj` | `dotnet` | build, test |
| `pubspec.yaml` with a `flutter:` dependency | `flutter` | format, analyze (changed files), test |
| `package.json` (Vue, React, Vite, Node) | `node` | lint (changed files; reported as `skip` when the repo has no eslint), test |
| `artisan`, or `composer.json` requiring `laravel/framework` | `laravel` | lint (changed files), test (Unit suite) |
| `go.mod` | `go` | vet, test, build |
| anything else | `generic` | the `lint`, `test` and `build` commands you put in the spec |

A Flutter package (no app) takes `"mobile": false`, which drops the Xcode and
Android checks. A repo not yet cloned on this machine takes `"optional": true`
and no `path`: every script skips it with a note.

The libraries cover build, test, lint/format and setup. They do not know a
project's own operations (run one service on a port, EF migrations, an OpenAPI
export, app flavors). When the user needs one, add a `cmd_<name>` function to
that stack library in the hub and list it in `STACK_COMMANDS`, following the
existing commands: one summary line (`<command> ok: ...` or
`<command> FAILED: ...`), then `log: <path>`, exit 0 or 1.

## Adding a repo to an existing hub

Add its entry to `workspace.json` (copy the shape of a sibling entry, set
`kind`), add its path to `workspace.local.json` and the example file, add its
commands to `permissions.commands` if the stack is new, then run
`scripts/wire-repo.sh <key>` and `scripts/setup.sh`. Update the repo tables in
`README.md` and `AGENTS.md` and the tag list in `openspec/config.yaml`.

## Common mistakes

| Mistake | Instead |
|---|---|
| Naming the store differently from the hub's `name` | `name` is the store id, the log folder prefix and the hook file prefix. Pick it once: lowercase, short (`mosa`, `mytok`). |
| Repo keys like `backend-api` or `BE` | Keys become task tags `[key]`: lowercase letters and digits only (`be`, `app`, `cms`, `jobs`). |
| Running `setup.sh` before `wire-repo.sh` and stopping | `/opsx` is installed only in repos that already have the pointer. Wire first, then set up (or run setup again). |
| Copying a doc into the hub that changes with the code | It stays in the code repo. The hub links to it. |
| Changing the gate by editing the hook | The hub's post-apply gate hook reads `workspace.json` → `gate` (`code_review`, `qc`). Change it there, and update the gate text in `AGENTS.md` and `openspec/config.yaml`. A hub scaffolded with no gate has no hook; to add one later, copy `<skill-dir>/assets/skeleton/hooks/openspec-post-apply-gate.sh` into the hub and register it for PostToolUse and Stop, with the user's yes. |
| Editing the bridge schema's templates in the hub | They are a copy of an upstream schema (`NOTICE.md` in the schema folder lists the changes). Put product rules in `openspec/config.yaml`. |
