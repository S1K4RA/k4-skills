# Interview

Ask with AskUserQuestion, one round per call, at most four questions a round.
Offer what you found in the repos as the first option of each question. Skip a
question whose answer is already known. Free-text answers ("Other") are normal
for names and paths.

## Round 1: the product and the hub

- **Product name and store id.** The display title ("MOSA") and the short
  lowercase id (`mosa`). The id becomes the OpenSpec store name, so it must be
  unique on the user's machines: check `openspec store list` and refuse an id
  that is already registered for another folder.
- **Where the hub goes.** Default: a sibling of the code repos named
  `<id>-workspace`. It must not exist yet, or must be empty.
- **One-line description** of the product, for the README and the OpenSpec
  context. Take it from an existing README when there is one and confirm it.

## Round 2: the code repos

Show a table of what you found (folder, remote, current branch, detected kind,
rules files) and ask the user to confirm or correct it. Then, per repo, only
what is still open:

- **Key.** Lowercase letters and digits; it becomes the task tag (`[be]`).
  Suggest the conventional one: `be`, `app`, `cms`, `web`, `jobs`, `ui`.
- **Base branch.** The branch topics are cut from and diffs are made against.
  This is often not the default branch (`development`, `dev`, a release line).
  If a different branch ships to production, record it as `release_branch`.
- **Build and test commands**, when the kind's defaults are not right: a
  solution file or test project (.NET), build arguments such as a flavor or a
  `--dart-define-from-file` (Flutter), an npm script name (Node). For a
  `generic` repo these commands are required: they are its gates.
- **Optional?** A repo that not every teammate has cloned.
- **What it owns** (`api`, `db-schema`, `mobile-ui`, `scheduled-jobs`, ...) and
  which of its docs an agent should know about (`repo_docs`).

Then one question across the repos:

- **Which repo owns the contract the others consume?** Usually the backend.
  Its tasks are ordered first. "None" is a valid answer for independent repos.

## Round 3: working rules

- **Secret and local-config files.** Show the built-in deny list (`.env*`,
  `appsettings*.json`, keystores, keys, service-account JSON) and the file
  names you noticed that it does not cover. Ask which to add. These become
  `secret_globs`.
- **Extra doc folders.** `architecture`, `contracts` and `decisions` always
  exist. Offer `runbooks`, `urd`, `specprog`, `test-scenarios`, `findings`
  (multi-select).
- **Post-implementation gate.** After the last task of a change and before
  verify: a code review, a `/qc:qc` run, both, or neither. Offer `/qc:qc` only
  when `qc:qc` is in your list of available skills. Say what choosing a gate
  adds: a hook in the hub that, once a task is ticked and code was edited,
  blocks the end of the turn one time and lists the gate's steps. "Neither"
  installs no hook.
- **Project rules for agents.** Anything an agent must always do or never do
  in these repos that is not in the repos' own rules files. Optional.

## Round 4: what happens now

Multi-select, all on by default:

- wire the code repos (pointer, hub section in the rules file, reminder hook);
- run `scripts/setup.sh` on this machine (registers the OpenSpec store, writes
  the hub's local Claude permissions, installs `/opsx`);
- `git init` the hub with a first commit.

If a repo already has `openspec/specs` or `openspec/changes` with content, ask
now whether to move them into the hub as part of this run.

## Confirmation

Print one table and wait for a yes before scaffolding:

| | |
|---|---|
| Product / store id | MOSA / `mosa` |
| Hub folder | `/path/mosa-workspace` (new) |
| Repos | `be` mosa-revamp-be (dotnet, base `development`), `app` ..., `jobs` ... (optional) |
| Contract owner | `be` |
| Extra docs | runbooks, urd |
| Extra secret patterns | `**/config.pentest.json` |
| Gate | code review + qc |
| Now | scaffold + git init, wire 3 repos, run setup |
| Not done by this skill | pushing, creating the remote, committing in the code repos |
