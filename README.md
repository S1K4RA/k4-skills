# k4-skills

A Claude Code plugin marketplace with Baskara's skills.

| Plugin | Skills | What it's for |
|---|---|---|
| [`qc`](plugins/qc) | `qc`, `qc-negative`, `qc-edge`, `qc-fuzz`, `qc-security` | QC of APIs, apps and libraries you own: invalid input, edge cases, fuzzing, defensive security checks |
| [`scheduled-job`](plugins/scheduled-job) | `new-job` | Build a new scheduled data job (Go, the seinjob/orgjob design): interview, git repo, publish folder, Windows/Linux operator tools, scheduler, runbook |
| [`sdd-workspace`](plugins/sdd-workspace) | `new-workspace` | Build a spec-driven-development workspace hub (the mosa-workspace / mytok-workspace design): interview, OpenSpec store with the English `superpowers-bridge` schema, cross-repo docs, per-stack build/test/verify scripts, code repos wired to the hub |

## Install

```bash
claude plugin marketplace add /Users/baskarabagus/MPM_DEV_2026/k4-skills   # or the git URL once pushed
claude plugin install scheduled-job@k4-skills
claude plugin install qc@k4-skills
claude plugin install sdd-workspace@k4-skills
```

In a session, `/plugin` lists and manages them. After editing a skill here,
run `claude plugin marketplace update k4-skills` so installed copies pick up
the change.

## Layout

```
.claude-plugin/marketplace.json   the plugin list
plugins/<name>/.claude-plugin/plugin.json
plugins/<name>/skills/<skill>/SKILL.md (+ references/, scripts/, assets/)
```

`plugins/qc` came from github.com/S1K4RA/qc-claude-skills with its history
(`git subtree`). Pull later changes with:
`git subtree pull --prefix=plugins/qc https://github.com/S1K4RA/qc-claude-skills.git main`.

`plugins/sdd-workspace/skills/new-workspace/assets/superpowers-bridge` is an English-only copy of
`superpowers-bridge` from github.com/JiangWay/openspec-schemas (MIT). Its `NOTICE.md` lists the
changes and how to take a newer upstream version.
