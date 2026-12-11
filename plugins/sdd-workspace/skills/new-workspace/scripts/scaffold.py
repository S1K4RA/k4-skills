#!/usr/bin/env python3
"""Scaffold a spec-driven-development workspace hub from a spec file.

    python3 scaffold.py --example > spec.json        # a spec to edit
    python3 scaffold.py --spec spec.json --check     # validate only, write nothing
    python3 scaffold.py --spec spec.json [--git]     # create the hub at spec["hub_dir"]

The hub holds no application code: OpenSpec specs and changes (superpowers-bridge schema),
cross-repo docs, a machine-readable repo map (workspace.json) and the helper scripts.
The scripts are copied unchanged from assets/skeleton: they read every repo key, base branch
and stack kind from workspace.json, so nothing in them names the product.

It writes only inside hub_dir. It never touches the code repos: scripts/wire-repo.sh in the
new hub does that, on request. With --git it runs `git init` and makes one commit; it never
adds a remote and never pushes.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKELETON = os.path.join(SKILL, "assets", "skeleton")
BRIDGE = os.path.join(SKILL, "assets", "superpowers-bridge")

KINDS = ["dotnet", "flutter", "node", "laravel", "go", "generic"]
RESERVED_KEYS = {"hub", "untagged", "all"}
# A repo key that is also a hub script name gets no scripts/<key>.sh shortcut.
SCRIPT_NAMES = {"setup", "verify", "doctor", "status", "spec", "worktree", "repo", "wire-repo"}

KIND_COMMANDS = {
    "dotnet": ["dotnet"],
    "flutter": ["fvm", "flutter", "dart"],
    "node": ["node", "npm", "npx", "pnpm", "yarn"],
    "laravel": ["php", "composer"],
    "go": ["go", "gofmt"],
    "generic": [],
}
KIND_SECRETS = {
    "flutter": ["**/config.dev.json", "**/config.staging.json", "**/config.prod.json"],
}
KIND_SUMMARY = {
    "dotnet": "`build [--release]`, `test [<substring>]`, `format [--apply]` (changed `*.cs`)",
    "flutter": "`pub-get`, `analyze [--changed]`, `format [--apply]` (changed `*.dart`), `test [paths]`, `build <target>`, `codegen`, `clean`",
    "node": "`install`, `build [script]`, `test`, `lint [--fix]` (changed files, eslint), `clean`",
    "laravel": "`install`, `lint [--fix]` (changed `*.php`: `php -l` and pint), `test [<filter>] [--suite <name>]`, `clean`",
    "go": "`build [--windows]`, `test [pkg]`, `vet`, `fmt [--apply]` (changed `*.go`), `tidy`",
    "generic": "`build`, `test`, `lint`: the commands written in `workspace.json` for this repo",
}
EXTRA_DOCS = {
    "runbooks": ("Operations runbooks for servers and services", "How do I deploy, install or operate X?"),
    "urd": ("User requirement documents", "Business requirements (URD)"),
    "specprog": ("Program specifications", "Program spec (specprog)"),
    "test-scenarios": ("Test scenarios that span repos, and QC results", "Test scenarios across repos"),
    "findings": ("Dated findings from reviews and investigations", "What did the review or investigation of X find?"),
}

EXAMPLE = {
    "name": "acme",
    "title": "Acme",
    "description": "Acme is the dealer ordering system.",
    "hub_dir": "/absolute/path/to/acme-workspace",
    "hub_base_branch": "main",
    "contract_owner": "be",
    "docs": ["runbooks", "urd", "specprog", "test-scenarios"],
    "gate": {"code_review": True, "qc": False},
    "secret_globs": [],
    "extra_commands": [],
    "repos": [
        {
            "key": "be",
            "title": "Acme backend",
            "folder": "acme-be",
            "remote": "https://git.example.com/acme/acme-be.git",
            "path": "/absolute/path/to/acme-be",
            "base_branch": "development",
            "kind": "dotnet",
            "stack": ".NET 8, ASP.NET Core, EF Core, SQL Server",
            "rules": ["CLAUDE.md"],
            "build": "dotnet build Acme.sln",
            "test": "dotnet test Acme.Tests/Acme.Tests.csproj",
            "solution": "Acme.sln",
            "test_project": "Acme.Tests/Acme.Tests.csproj",
            "owns": ["api", "db-schema", "migrations"],
            "repo_docs": ["README.md"],
        },
        {
            "key": "app",
            "title": "Acme mobile app",
            "folder": "acme-app",
            "remote": "https://git.example.com/acme/acme-app.git",
            "path": "/absolute/path/to/acme-app",
            "base_branch": "dev",
            "kind": "flutter",
            "stack": "Flutter (fvm), Bloc, Dio",
            "rules": ["CLAUDE.md"],
            "build": "fvm flutter build apk",
            "test": "fvm flutter test",
            "build_args": "--dart-define-from-file=config.dev.json",
            "owns": ["mobile-ui"],
            "repo_docs": ["README.md"],
        },
        {
            "key": "jobs",
            "title": "Acme background jobs",
            "folder": "acme-jobs",
            "remote": "https://git.example.com/acme/acme-jobs.git",
            "optional": True,
            "base_branch": "main",
            "kind": "go",
            "stack": "Go, one binary run as a service",
            "rules": ["CLAUDE.md"],
            "build": "go build ./...",
            "test": "go test ./...",
            "owns": ["scheduled-jobs"],
            "repo_docs": ["README.md"],
        },
    ],
}

# Optional per-repo fields copied to workspace.json as they are.
REPO_PASSTHROUGH = [
    "mirror", "release_branch", "install", "lint", "solution", "test_project", "build_args", "mobile", "note",
]


def fail(msg):
    print("scaffold.py: " + msg, file=sys.stderr)
    sys.exit(2)


def validate(spec):
    errs = []
    name = spec.get("name", "")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", name or ""):
        errs.append('name: lowercase letters, digits and hyphens, starting with a letter (it is the OpenSpec store id), got %r' % name)
    if not spec.get("title"):
        errs.append("title: the product's display name is required")
    hub = spec.get("hub_dir", "")
    if not hub or not os.path.isabs(hub):
        errs.append("hub_dir: an absolute path is required, got %r" % hub)
    repos = spec.get("repos") or []
    if not repos:
        errs.append("repos: at least one code repo is required")
    seen = set()
    for i, r in enumerate(repos):
        k = r.get("key", "")
        where = "repos[%d] (%s)" % (i, k or "?")
        if not re.fullmatch(r"[a-z][a-z0-9]*", k or ""):
            errs.append("%s: key must be lowercase letters and digits (it becomes the task tag [key])" % where)
        if k in RESERVED_KEYS:
            errs.append("%s: key %r is reserved" % (where, k))
        if k in seen:
            errs.append("%s: duplicate key" % where)
        seen.add(k)
        if r.get("kind") not in KINDS:
            errs.append("%s: kind must be one of %s, got %r" % (where, ", ".join(KINDS), r.get("kind")))
        for f in ("title", "base_branch", "stack"):
            if not r.get(f):
                errs.append("%s: %s is required" % (where, f))
        if not r.get("folder") and not r.get("remote") and not r.get("path"):
            errs.append("%s: give folder, remote or path so the repo can be named" % where)
        if r.get("path") and not os.path.isabs(r["path"]):
            errs.append("%s: path must be absolute" % where)
        if r.get("kind") == "generic" and not (r.get("build") or r.get("test")):
            errs.append("%s: a generic repo needs a build or test command (its gates are those commands)" % where)
    owner = spec.get("contract_owner")
    if owner and owner not in seen:
        errs.append("contract_owner: %r is not a repo key" % owner)
    for d in spec.get("docs") or []:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", d):
            errs.append("docs: %r is not a folder name (lowercase, digits, hyphens)" % d)
    return errs


def folder_of(r):
    if r.get("folder"):
        return r["folder"]
    if r.get("path"):
        return os.path.basename(r["path"].rstrip("/"))
    return re.sub(r"\.git$", "", r["remote"].rstrip("/").split("/")[-1])


def join_words(items, last="and"):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " %s %s" % (last, items[-1])


def render(text, tokens):
    for k, v in tokens.items():
        text = text.replace("{{%s}}" % k, v)
    left = re.findall(r"\{\{[A-Z_]+\}\}", text)
    if left:
        fail("template token(s) not filled: %s" % ", ".join(sorted(set(left))))
    return text


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    if mode:
        os.chmod(path, mode)


def template(name):
    with open(os.path.join(SKELETON, "templates", name), encoding="utf-8") as f:
        return f.read()


def yaml_list(items, indent):
    # A JSON string is a valid YAML double-quoted scalar, so colons and brackets are safe.
    return "".join("%s- %s\n" % (" " * indent, json.dumps(i, ensure_ascii=False)) for i in items)


def build(spec):
    name, title = spec["name"], spec["title"]
    hub_dir = spec["hub_dir"].rstrip("/")
    hub = os.path.basename(hub_dir)
    repos = spec["repos"]
    keys = [r["key"] for r in repos]
    today = datetime.date.today().isoformat()
    owner = spec.get("contract_owner") or ""
    extra_docs = [d for d in (spec.get("docs") or []) if d not in ("architecture", "contracts", "decisions")]
    gate = spec.get("gate") or {}
    review, qc = bool(gate.get("code_review")), bool(gate.get("qc"))
    kinds = sorted({r["kind"] for r in repos}, key=KINDS.index)

    # ---- workspace.json
    ws_repos = {}
    for r in repos:
        e = {"title": r["title"]}
        if r.get("remote"):
            e["remote"] = r["remote"]
        if r.get("optional"):
            e["optional"] = True
        e["base_branch"] = r["base_branch"]
        e["kind"] = r["kind"]
        e["stack"] = r["stack"]
        e["rules"] = r.get("rules") or ["CLAUDE.md"]
        for f in ("build", "test"):
            if r.get(f):
                e[f] = r[f]
        for f in REPO_PASSTHROUGH:
            if f in r and r[f] not in (None, ""):
                e[f] = r[f]
        e["owns"] = r.get("owns") or []
        e["repo_docs"] = r.get("repo_docs") or []
        ws_repos[r["key"]] = e
    commands = sorted({c for r in repos for c in KIND_COMMANDS[r["kind"]]} | set(spec.get("extra_commands") or []))
    secrets = sorted({g for r in repos for g in KIND_SECRETS.get(r["kind"], [])} | set(spec.get("secret_globs") or []))
    workspace = {
        "$comment": (
            "Agent-readable map of the %s workspace: %d code repo(s) (%s) and this hub. remote is the git "
            "origin. kind picks the stack library the scripts use (scripts/lib/stack-<kind>.sh). "
            "base_branch is what the scripts diff against, branch topics from and verify against. "
            "optional: true marks a repo that not every machine has cloned; the scripts skip it with a "
            "one-line note when workspace.local.json has no folder for it. permissions feeds "
            "scripts/setup.sh: secret_globs are denied to a Claude session, commands are allowed without "
            "a prompt. Local paths are NOT here; they live in workspace.local.json (gitignored). Run "
            "scripts/setup.sh after editing either file." % (title, len(repos), ", ".join(keys))
        ),
        "name": name,
        "title": title,
        "repos": ws_repos,
        "hub": {
            "base_branch": spec.get("hub_base_branch") or "main",
            "index": "docs/INDEX.md",
            "specs": "openspec/specs/",
            "changes": "openspec/changes/",
            "contracts": "docs/contracts/",
            "decisions": "docs/decisions/",
        },
        "permissions": {"secret_globs": secrets, "commands": commands},
    }
    if owner:
        workspace["contract_owner"] = owner
    if review or qc:
        # Read at run time by the hub's .claude/hooks/openspec-post-apply-gate.sh.
        workspace["gate"] = {"code_review": review, "qc": qc}

    # ---- tokens shared by the templates
    code = lambda items: ", ".join("`%s`" % i for i in items)
    tags = ["`[%s]`" % k for k in keys]
    repo_rows = ["| Key | Repo | Stack |", "|---|---|---|"]
    clone = ["mkdir -p ~/%s && cd ~/%s" % (name, name), "git clone <this hub's remote> %s" % hub]
    onboard = []
    for r in repos:
        f = folder_of(r)
        link = "[%s](%s)" % (f, re.sub(r"\.git$", "", r["remote"])) if r.get("remote", "").startswith("http") else f
        opt = " (optional until cloned)" if r.get("optional") else ""
        repo_rows.append("| `%s` | %s | %s%s |" % (r["key"], link, r["stack"], opt))
        clone.append("git clone %s%s" % (r.get("remote") or "<remote of %s>" % f, "        # optional" if r.get("optional") else ""))
        onboard.append("   - `%s`: %s (%s)%s" % (
            r["key"], f, r["title"],
            ". Optional: if it isn't cloned and the user doesn't want it yet, leave it out." if r.get("optional") else ""))
    shortcuts = code("scripts/%s.sh" % k for k in keys if k not in SCRIPT_NAMES) or "none (the repo keys clash with script names)"
    extra_sentence = ""
    if extra_docs:
        extra_sentence = ", plus " + join_words("`docs/%s/`" % d for d in extra_docs)
    extra_rows = "".join(
        "| %s | `docs/%s/` | |\n" % (EXTRA_DOCS.get(d, ("Documents: " + d, ""))[0], d) for d in extra_docs)
    stack_rows = "".join(
        "| `scripts/%s` | %s (%s): %s |\n" % (
            ("%s.sh" % r["key"]) if r["key"] not in SCRIPT_NAMES else "repo.sh %s" % r["key"],
            r["title"], r["kind"], KIND_SUMMARY[r["kind"]])
        for r in repos)

    gate_steps = []
    if review:
        gate_steps.append("run `/code-review` (or `superpowers:requesting-code-review`) over the change's whole diff in every touched repo and fix the important findings")
    if qc:
        gate_steps.append("run `/qc:qc` with the change as its scope")
    gate_section = gate_row = ""
    gate_guidance = []
    if gate_steps:
        gate_section = (
            "\n## Post-implementation gate\n\n"
            "When the last implementation task of a change is ticked, and before `/opsx:verify`: %s. "
            "Record the result of each in `verify.md`. Don't skip it because the change looks small: "
            "it is the only review the change gets before it is archived.\n\n"
            "In a hub session a Claude Code hook enforces this: `.claude/hooks/openspec-post-apply-gate.sh` "
            "(registered in `.claude/settings.json`) notices a ticked task plus a code edit, and when you try to "
            "end the turn it blocks once and lists the steps. It reads which steps apply from `workspace.json` → "
            "`gate`. If you stopped only to ask the user something, end the turn: the gate re-arms on the next "
            "tick.\n" % ", then ".join(gate_steps))
        gate_row = (
            "| Last implementation task of a change just got ticked | Before `/opsx:verify`, run the "
            "post-implementation gate in every touched repo and record it in `verify.md` (AGENTS.md → "
            "Post-implementation gate) |\n")
        gate_guidance = [
            "When the implementation tasks are done, and before verify: %s. Record the results in verify.md."
            % ", then ".join(s.replace("`", "") for s in gate_steps)]

    secret_extra = ""
    if secrets:
        secret_extra = ", and this workspace's own patterns in `workspace.json` → `permissions.secret_globs` (%s)" % code(secrets)

    tokens = {
        "NAME": name, "TITLE": title, "HUB": hub, "TODAY": today,
        "DESCRIPTION": (spec.get("description") or "").strip(),
        "REPO_COUNT": str(len(repos)),
        "REPO_TABLE": "\n".join(repo_rows),
        "KEYS_CODE": code(keys),
        "KEYS_CSV": ", ".join(keys),
        "FIRST_KEY": keys[0],
        "CLONE_LINES": "\n".join(clone),
        "OPTIONAL_HINT": " (leave an optional repo out)" if any(r.get("optional") for r in repos) else "",
        "STATUS_BLOCK": "\n".join("  [%s] openspec -> hub; pointer present; hook present" % k for k in keys),
        "TAGS_OR": join_words(tags, "or"),
        "CONTRACT_SENTENCE": (" Do `[%s]` first, because the other repos consume its contract." % owner) if owner and len(keys) > 1 else "",
        "EXTRA_DOCS_SENTENCE": extra_sentence,
        "EXTRA_DOCS_ROWS": extra_rows,
        "KIND_LIST": ", ".join(kinds),
        "SHORTCUTS": shortcuts,
        "ONBOARD_REPO_LINES": "\n".join(onboard),
        "SECRET_EXTRA": secret_extra,
        "TASK_TAG_EXAMPLES": join_words(("`- [ ] [%s] ...`" % k for k in keys), "or"),
        "GATE_SECTION": gate_section,
        "GATE_ROW": gate_row,
        "STACK_ROWS": stack_rows,
    }

    files = {}
    files["workspace.json"] = json.dumps(workspace, indent=2, ensure_ascii=False) + "\n"
    files["workspace.local.example.json"] = json.dumps({
        "$comment": "Copy to workspace.local.json (gitignored) and set the absolute path of each repo on this machine. Leave an optional repo out if you have not cloned it. Then run scripts/setup.sh.",
        "paths": {r["key"]: "/absolute/path/to/%s" % folder_of(r) for r in repos},
    }, indent=2) + "\n"
    local_paths = {r["key"]: r["path"].rstrip("/") for r in repos if r.get("path")}
    if local_paths:
        files["workspace.local.json"] = json.dumps({"paths": local_paths}, indent=2) + "\n"

    files[".gitignore"] = (
        "# Per-machine config: local repo paths + generated Claude settings\n"
        "workspace.local.json\n.claude/settings.local.json\n\n"
        "# Per-machine secrets and tokens (never commit)\n.local/\n\n"
        "# Generated indexes\ngraphify-out/\n\n.DS_Store\n*.swp\n")
    files[".openspec-store/store.yaml"] = "version: 1\nid: %s\n" % name

    files["README.md"] = render(template("README.md.tmpl"), tokens)
    files["AGENTS.md"] = render(template("AGENTS.md.tmpl"), tokens)
    files["CLAUDE.md"] = render(template("CLAUDE.md.tmpl"), tokens)

    # ---- docs
    files["docs/_templates/doc.md"] = (
        "---\nid: kebab-case-unique-id\ntitle: Short human title\n"
        "repos: [%s]          # which repos this doc concerns\n"
        "capabilities: []               # openspec/specs/<capability> names\n"
        "status: draft                  # draft | active | implemented | deprecated\n"
        "source: hand-written           # hand-written | generated\n"
        "generated_by:                  # script that regenerates it, when source: generated\n"
        "last_verified: YYYY-MM-DD      # last date checked against the code\n---\n\n"
        "# Title\n\nOne-paragraph summary: what this is and when an agent should read it.\n\n"
        "## Facts\n\nShort, checkable statements. Put each claim next to the file that backs it, "
        "e.g. `%s:path/to/File.ext`.\n\n## Open questions\n\n"
        "- Q1 — owner, and what is blocked until it is answered.\n" % (", ".join(keys), keys[0]))
    front = lambda i, t: (
        "---\nid: %s\ntitle: %s\nrepos: [%s]\nstatus: active\nsource: hand-written\nlast_verified: %s\n---\n\n"
        % (i, t, ", ".join(keys), today))
    rules_rows = "".join(
        "| Coding rules of `%s` (%s) | %s |\n" % (r["key"], r["title"], ", ".join("`%s:%s`" % (r["key"], f) for f in (r.get("rules") or ["CLAUDE.md"])))
        for r in repos)
    index_extra = "".join("| %s | `docs/%s/` |\n" % (EXTRA_DOCS.get(d, ("", "Documents in docs/%s" % d))[1], d) for d in extra_docs)
    folder_extra = "".join("| `docs/%s/` | %s |\n" % (d, EXTRA_DOCS.get(d, ("Documents: " + d, ""))[0]) for d in extra_docs)
    files["docs/INDEX.md"] = front("index", "Routing table for agents") + (
        "# Where to look\n\nFind the question type, then open only the listed place. A `<key>:` prefix (%s) "
        "is a path inside that repo; resolve it with `workspace.local.json`.\n\n"
        "| Question | Look in |\n|---|---|\n"
        "| What does feature X do, and what must hold? | `openspec/specs/<capability>/spec.md` |\n"
        "| What is being built right now? | `openspec/changes/` (not `archive/`) |\n"
        "| Why was X built this way? | `openspec/changes/archive/<date>-<name>/design.md`, `docs/decisions/` |\n"
        "| What does one repo offer that another consumes (API, payload, table)? | `docs/contracts/` |\n"
        "| How do the systems fit together (auth, deploy)? | `docs/architecture/` |\n"
        "%s%s"
        "| Which repo owns X? | `workspace.json` → `repos.<key>.owns` |\n"
        "| What moved here and what stays in the repos? | `docs/MIGRATION.md` |\n\n"
        "Add a row whenever you add a doc that answers a new kind of question. A doc that no row leads to "
        "will not be found.\n\n## Folders\n\n| Folder | Holds |\n|---|---|\n"
        "| `docs/architecture/` | System-wide design that spans repos |\n"
        "| `docs/contracts/` | Contracts between the repos, one note per capability |\n"
        "| `docs/decisions/` | Short decision records: `NNNN-title.md` |\n"
        "%s| `docs/_templates/` | Frontmatter template for new docs |\n"
        % (", ".join("`%s:`" % k for k in keys), index_extra, rules_rows, folder_extra))
    stays = "".join(
        "| %s | %s | Coding rules and docs tied to that codebase |\n"
        % (r["key"], ", ".join("`%s`" % f for f in dict.fromkeys((r.get("rules") or ["CLAUDE.md"]) + (r.get("repo_docs") or []))))
        for r in repos)
    files["docs/MIGRATION.md"] = front("migration", "What moves into the hub and what stays in the repos") + (
        "# Migration plan\n\n**Rule:** if a doc changes in the same PR as the code, it stays in the code repo. "
        "If it spans repos or isn't tied to one codebase, it moves here.\n\n"
        "## Moves to the hub\n\nFill this in as you find them. Nothing has been moved yet.\n\n"
        "| From | To | Note |\n|---|---|---|\n"
        "| `<key>:openspec/specs/`, `<key>:openspec/changes/` (a repo with its own OpenSpec root) | `openspec/specs/`, `openspec/changes/` | Keep folder names. Then delete them in the repo and run `scripts/wire-repo.sh <key>`. |\n"
        "| `<key>:<a doc that spans repos>` | `docs/architecture/` or `docs/contracts/` | Add the frontmatter from `docs/_templates/doc.md`, then fix the links in the repo. |\n\n"
        "## Stays in the code repo\n\n| Repo | Keep | Why |\n|---|---|---|\n%s\n"
        "## Steps\n\n"
        "1. Run `scripts/setup.sh`, then `scripts/wire-repo.sh --all` to add the OpenSpec pointer, the hub "
        "section and the reminder hook to each repo. Commit those changes in each repo.\n"
        "2. For a repo that had its own `openspec/`: move its `specs/` and `changes/` (with `archive/`) into "
        "the hub's `openspec/`, delete them and `schemas/` in the repo, then run `scripts/wire-repo.sh <key>` "
        "again. Tag the tasks of moved changes with the repo key if that is worth doing.\n"
        "3. Run `openspec list --specs` from inside each code repo: it should print "
        "`Using OpenSpec root: %s` and the hub's specs.\n"
        "4. Move the docs in the \"Moves\" table and fix the links in each repo.\n"
        "5. Add a PR-template line to each repo: \"Spec/contract updated in %s? Link: ___\".\n" % (stays, name, hub))
    tmpl_note = " Every file here starts with the frontmatter in `../_templates/doc.md`.\n"
    files["docs/architecture/README.md"] = "# Architecture\n\nSystem-wide design that spans repos: how the systems fit together, auth, deploy topology. One topic per file." + tmpl_note
    files["docs/contracts/README.md"] = "# Contracts\n\nWhat one repo offers and another consumes: API request and response shapes, message and push payloads, shared tables. One note per capability; state each shape once and let the consumers reference it. Generated files (for example an OpenAPI export) go in a subfolder and are never hand-edited." + tmpl_note
    files["docs/decisions/README.md"] = "# Decision records\n\nShort decision records named `NNNN-kebab-title.md`: context, decision, consequences." + tmpl_note
    for d in extra_docs:
        files["docs/%s/README.md" % d] = "# %s\n\n%s.%s" % (d, EXTRA_DOCS.get(d, ("Documents: " + d, ""))[0], tmpl_note)

    # ---- openspec
    slash = " / ".join(keys)
    tag_list = join_words(("[%s]" % k for k in keys), "or")
    repo_ctx = ", ".join("%s (%s)" % (r["key"], r["stack"]) for r in repos)
    task_rules = ["Start every task line with a repo tag, %s. Split a cross-repo task into one task per repo." % tag_list]
    if owner and len(keys) > 1:
        task_rules.append("Order tasks so the [%s] contract work lands before the tasks that consume it, or say they run against a mock." % owner)
    apply_guidance = [
        "Apply may run from the hub or from a code repo. Edit code in the repo named by each task's tag (%s), at its path from workspace.local.json, and run git, worktree, build and test commands with that repo as the working directory (the scripts in scripts/ do this). From a code repo, pick only the tasks tagged with that repo's key." % tag_list,
        "Never read, print or edit secret files (.env*, appsettings*.json, service-account JSON, keystores, keys, and workspace.json -> permissions.secret_globs). When a task needs one changed, tell the user the key and file.",
    ] + gate_guidance
    files["openspec/config.yaml"] = (
        "schema: superpowers-bridge\n\ncontext: |\n"
        "  %s is one product built from %d code repo(s), listed in workspace.json: %s.\n"
        "  This hub holds specs only, no code.\n"
        "  Each repo's own rules file (workspace.json -> repos.<key>.rules) governs how code is written there.\n\n"
        "rules:\n  proposal:\n%s  design:\n%s  tasks:\n%s  verify:\n%s\noperations:\n  apply:\n    guidance:\n%s"
        % (title, len(repos), repo_ctx,
           yaml_list(["List the affected repos (%s) and say what each one must change." % slash,
                      "State every contract change (API, payload, shared schema) and mark it new, changed or removed."], 4),
           yaml_list(["For a contract change, give the request and response shape once. Consumer sections reference it."], 4),
           yaml_list(task_rules, 4),
           yaml_list(["Run scripts/verify.sh --change <name> --md and record its table, one row per gate and repo.",
                      "Record the PR or MR link of every touched repo."], 4),
           yaml_list(apply_guidance, 6)))
    files["openspec/specs/.gitkeep"] = ""
    files["openspec/changes/archive/.gitkeep"] = ""

    # ---- snippets
    files["snippets/openspec-pointer.yaml"] = (
        "# This file is <code-repo>/openspec/config.yaml. The openspec/ folder must hold ONLY this file\n"
        "# (no specs/ or changes/), so every openspec command and /opsx:* skill run in that repo\n"
        "# uses the hub store \"%s\". Register the store once per machine: %s/scripts/setup.sh\n"
        "store: %s\n" % (name, hub, name))
    files["snippets/repo-pointer.md"] = render(template("repo-pointer.md.tmpl"), tokens)
    hook_name = "%s-workspace-reminder.sh" % name
    files["snippets/hooks/" + hook_name] = render(template("reminder-hook.sh.tmpl"), tokens)
    files["snippets/hooks/settings.example.json"] = json.dumps({
        "$comment": "What scripts/wire-repo.sh adds to a code repo's Claude Code settings. Replace REPO_KEY with the repo's key.",
        "hooks": {"PostToolUse": [{
            "matcher": "Edit|Write|MultiEdit|NotebookEdit",
            "hooks": [{"type": "command", "command": 'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/%s" REPO_KEY' % hook_name}],
        }]},
    }, indent=2) + "\n"

    # ---- post-apply gate hook (hub sessions), only when a gate was chosen
    if review or qc:
        with open(os.path.join(SKELETON, "hooks", "openspec-post-apply-gate.sh"), encoding="utf-8") as f:
            files[".claude/hooks/openspec-post-apply-gate.sh"] = f.read()
        gate_cmd = {"type": "command", "timeout": 10,
                    "command": 'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/openspec-post-apply-gate.sh"'}
        files[".claude/settings.json"] = json.dumps({"hooks": {
            "PostToolUse": [{"matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash|Skill", "hooks": [gate_cmd]}],
            "Stop": [{"hooks": [gate_cmd]}],
        }}, indent=2) + "\n"

    # ---- per-key shortcuts
    for k in keys:
        if k in SCRIPT_NAMES:
            continue
        files["scripts/%s.sh" % k] = (
            "#!/usr/bin/env bash\n# Shortcut: scripts/%s.sh <command> ... is scripts/repo.sh %s <command> ...\n"
            "# scripts/%s.sh help lists the commands.\n"
            "exec bash \"$(dirname \"$0\")/repo.sh\" %s \"$@\"\n" % (k, k, k, k))
    return hub_dir, files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", help="path of the spec JSON")
    ap.add_argument("--example", action="store_true", help="print an example spec and exit")
    ap.add_argument("--check", action="store_true", help="validate the spec and list what would be written")
    ap.add_argument("--git", action="store_true", help="git init the hub and make the first commit (never pushes)")
    a = ap.parse_args()

    if a.example:
        print(json.dumps(EXAMPLE, indent=2))
        return
    if not a.spec:
        ap.error("--spec is required (or --example)")
    try:
        with open(a.spec, encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError) as e:
        fail("cannot read the spec: %s" % e)
    errs = validate(spec)
    if errs:
        print("scaffold.py: the spec has %d problem(s):" % len(errs), file=sys.stderr)
        for e in errs:
            print("  - " + e, file=sys.stderr)
        sys.exit(2)

    hub_dir, files = build(spec)
    if os.path.exists(hub_dir) and os.listdir(hub_dir):
        fail("%s exists and is not empty; choose another hub_dir or empty it yourself" % hub_dir)
    script_files = sorted(
        os.path.relpath(os.path.join(d, f), SKELETON)
        for d, _, fs in os.walk(os.path.join(SKELETON, "scripts")) for f in fs if f.endswith(".sh"))
    if a.check:
        print("spec ok. Would create %s with:" % hub_dir)
        for p in sorted(list(files) + script_files):
            print("  " + p)
        print("  openspec/schemas/superpowers-bridge/ (the English bridge schema)")
        return

    for rel, text in files.items():
        mode = 0o755 if rel.endswith(".sh") else None
        write(os.path.join(hub_dir, rel), text, mode)
    for rel in script_files:
        dst = os.path.join(hub_dir, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(SKELETON, rel), dst)
        os.chmod(dst, 0o755 if "/lib/" not in rel else 0o644)
    shutil.copytree(BRIDGE, os.path.join(hub_dir, "openspec", "schemas", "superpowers-bridge"))

    print("created %s (%d files + scripts + the superpowers-bridge schema)" % (hub_dir, len(files)))
    if a.git:
        branch = spec.get("hub_base_branch") or "main"
        run = lambda *c: subprocess.run(["git", "-C", hub_dir] + list(c), check=True, stdout=subprocess.DEVNULL)
        try:
            run("init", "-q", "-b", branch)
            run("add", "-A")
            run("commit", "-q", "-m", "chore: scaffold %s workspace hub" % spec["name"])
            print("git: initialised on %s with one commit (no remote added, nothing pushed)" % branch)
        except (subprocess.CalledProcessError, OSError) as e:
            print("git: FAILED (%s); the files are in place, run git init yourself" % e, file=sys.stderr)
            sys.exit(1)
    print("next: cd %s && scripts/setup.sh" % hub_dir)


if __name__ == "__main__":
    main()
