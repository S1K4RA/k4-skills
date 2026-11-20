# qc-claude-skills

Claude Code skills for **quality-assurance testing of code you own**: the
negative, edge-case, fuzz, and security checks a QC engineer would run, in one
command or one kind at a time.

| Skill | Use it for |
|---|---|
| `qc` | All four kinds at once, one consolidated report |
| `qc-negative` | Invalid input: wrong method, missing fields, wrong types, malformed JSON |
| `qc-edge` | Boundaries: empty, zero, negative, overflow, huge strings, unicode, bad dates, pagination extremes |
| `qc-fuzz` | Many seeded random and malformed inputs, looking for crashes, 500s, and hangs |
| `qc-security` | Auth enforcement (missing, forged, tampered, expired tokens), one user reading or changing another's data (IDOR), admin-only routes, injection markers, CORS, leaked errors and credential fields, exposed internal paths, security headers |

They work on two kinds of target:

- **HTTP APIs**, black box: `probe.py` reads the OpenAPI document (it finds
  it at the usual paths), resolves `$ref`s, and uses each field's limits
  (min/max, maxLength, enum, format) and each route's `security` to send a
  bounded set of probes. It flags 5xx, leaked stack traces and SQL errors,
  reflected markers, missing auth, invalid input that was accepted, hangs,
  crashes, and, with two users' tokens, one user reading or changing the
  other's records. It also says what it did **not** test: endpoints whose
  probes only met a 401 or a 404, routes it left alone, scope checks that
  proved nothing. `summarize.py` condenses a run into replayable findings,
  worst first, and compares it with an earlier run.
- **App and library code**, through the project's own test runner: temporary
  tests in a `qc_tmp` folder, deleted afterwards, started from the seeded
  templates in `skills/qc/templates/` (Dart/Flutter, Vitest/Jest). Guidance
  covers Dart/Flutter, JS/TS, Python, .NET, JVM, Go, and Rust.

Say "QC the orders API", "fuzz the invoice parser", or "is /api/admin
protected?" and the matching skill takes over.

## Install

**As a plugin** (recommended; updates with `/plugin update`):

```
/plugin marketplace add S1K4RA/qc-claude-skills
/plugin install qc@qc-claude-skills
```

The repository is private, so your `git` needs access to it (for example,
`gh auth login`).

**As plain skills**, copied into one project or into your user folder:

```bash
git clone https://github.com/S1K4RA/qc-claude-skills.git
bash qc-claude-skills/install.sh --project /path/to/project   # -> .claude/skills/
bash qc-claude-skills/install.sh --user                       # -> ~/.claude/skills/
```

Restart Claude Code afterwards.

## Per-project setup: the QC profile

The skills contain nothing project-specific. Anything that differs per
project goes in an optional `.claude/qc-profile.md` in that project: the
targets, how to start them, the token variable, allowed DEV hosts, the report
folder and its frontmatter, and how findings are tracked (regression tests,
OpenSpec scenarios, issues).

Without a profile, the skills use defaults (`QC_TOKEN`, local targets only,
reports in `qc-reports/`) and work out the rest from the repo. After the
first run they offer to save what they learned as a profile. The format is in
[`skills/qc/references/project-profile.md`](skills/qc/references/project-profile.md),
and [`examples/qc-profile.example.md`](examples/qc-profile.example.md) is a
filled-in profile for a multi-repo product.

## Safety lines

These rules are enforced in the engine, not only written in the docs:

- **Local or authorised hosts only.** `probe.py` refuses any host other than
  localhost unless you pass it with `--allow-host`, and records redirects
  instead of following them, so a probe never leaves that host. Production is
  never in scope.
- **Read-only by default.** POST/PUT/PATCH routes are probed only with
  `--allow-writes`, DELETE routes only with `--allow-deletes`. Most bodies
  are invalid and meant to be rejected, but boundary values the schema allows
  are valid and get stored, and an invalid one that is accepted is a finding
  and also a write. Use both flags only against a throwaway database.
- **Bounded.** A request cap, a per-request timeout and an optional delay
  apply. This is correctness testing, not load or DoS testing.
- **No secrets.** The skills never read secret or config files and never mint
  tokens. For authenticated probes you export a token yourself
  (`export QC_TOKEN=...`). Tokens are sent only to the allowed host, over
  verified TLS outside loopback, and never written to the results.

Full text: [`skills/qc/references/scope-and-safety.md`](skills/qc/references/scope-and-safety.md).

## Running the engine by hand

```bash
python3 skills/qc/scripts/probe.py --help
eval "$(bash skills/qc/scripts/serve.sh up --name api --url http://localhost:8000 \
  --start 'uvicorn app:app --port 8000' --health /openapi.json)"
python3 skills/qc/scripts/probe.py --base "$BASE" --mode security --out /tmp/qc-security.json
QC_TOKEN=<user A> QC_TOKEN_B=<user B> python3 skills/qc/scripts/probe.py --base "$BASE" \
  --mode scope --value /api/orders/:id=<one of A's order ids> --forbid-b /api/admin \
  --out /tmp/qc-scope.json
[[ "$STARTED" == 1 ]] && bash skills/qc/scripts/serve.sh down --name api
python3 skills/qc/scripts/summarize.py /tmp/qc-*.json [--baseline <earlier run>] [--fail-on-new]
```

As a CI or pre-release gate: `probe.py ... --fail-on-flags --accept qc-accepted.json`
fails on any unaccepted flag (exit 1); add `--fail-on-gaps` so it also fails
(exit 3) when the run did not really test the target: an expired token, a
placeholder id, the request cap. `summarize.py ... --baseline last.json
--fail-on-new` fails only on regressions.

Python 3.8+ (stdlib only), bash, and curl.

## Development

```bash
python3 -m unittest discover -s tests -v
claude plugin eval . --runs 1 --no-publish     # skill evals (costs model usage)
```

`tests/mock_api.py` is a deliberately buggy API with one planted defect per
check. The tests confirm each mode finds its defect and stays quiet on the
correct routes, that redirects are not followed, tokens stay out of the
results, DELETE is never sent without its flag, the request cap, seed and
delay hold, remote hosts are refused, and `serve.sh` starts a service once
and stops only what it started. `evals/` checks that the right skill fires,
that the safety lines hold, and that a run summary is judged correctly. CI runs the unit tests on Python 3.8 and 3.13
(`.github/workflows/test.yml`). Release notes and the version-bump rule are in
`CHANGELOG.md`.
