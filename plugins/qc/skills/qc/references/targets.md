# QC targets: HTTP services and code

Each QC type (negative, edge, fuzz, security) adapts to the kind of target.
An HTTP API is the richest target because it is a black-box surface the probe
engine can sweep. Client apps, libraries, and parsers are tested through the
project's own test runner plus focused review.

Paths below are relative to the `qc` skill's directory (`<qc>`): its base
directory when the `qc` skill is loaded, or `../qc` next to any focused skill.

## HTTP service, black box (primary path)

1. **Bring the service up and get its base URL.** Use the project profile's
   start command, through the helper so a service that is already running is
   reused and never stopped:
   ```bash
   eval "$(bash <qc>/scripts/serve.sh up --name <svc> --url http://localhost:<port> \
     --health <openapi-path> --start '<start command>' [--cwd <dir>])"   # sets BASE, STARTED
   ```
   `--health` must be a path only this service serves; a service is reused
   only when it answers 2xx there, and `up` fails if another program holds
   the port. State and log go to a directory under `$TMPDIR` that only you
   can read (`--state-dir <dir>` moves them; pass the same one to `down`).
   When the usual port is taken by something else, `--free-port` picks
   another and fills `{port}` in `--start`/`--stop`.
   Stop only what it started: `[[ "$STARTED" == 1 ]] && bash <qc>/scripts/serve.sh down --name <svc>`.
   `BASE` and `STARTED` are shell variables: run `up`, the probes and `down`
   in one shell command, or carry the printed values over by hand. Several
   callers may run `up` for one name; only the one that got `STARTED=1` runs
   `down`, after the others have finished.
   If the project has its own start/stop wrapper that daemonises, pass it as
   `--start` and its stop command as `--stop`. For an authorised remote host,
   skip the helper, set `BASE` yourself, and pass `--allow-host`.
2. **Run the engine** for the mode(s) you want, writing JSON to the session's
   scratchpad (or another temp directory, never the repo):
   ```bash
   python3 <qc>/scripts/probe.py --base "$BASE" --mode <mode> \
     --out "<scratchpad>/qc-<svc>-<mode>.json" [--only /api/orders] \
     [--value id=<real id>] [--accept <file>] [--openapi <url-or-file>] \
     [--extra-endpoints <file>] [--allow-host <dev-host>] [--allow-writes] \
     [--allow-deletes] [--delay-ms 100] [--fail-on-flags] [--fail-on-gaps]
   ```
   The OpenAPI document is auto-discovered at the common paths; without one,
   pass `--openapi <file>` or write an `--endpoints` list from the routes in
   code (format in `probe.py --help`). `--only` narrows to a path substring.
   The engine resolves `$ref`s and uses each parameter's and body field's
   schema (min/max, maxLength, enum, format) and each route's `security`.
   `--value name=value` supplies real ids and required params so probes reach
   the handler instead of a 404; `--value /api/orders/:id=7` limits a value
   to routes containing that path. The token in `QC_TOKEN` (or
   `--token-env <VAR>`) is sent as a bearer token; `QC_TOKEN_B` is a second
   user for `--mode scope`. `--allow-writes` adds POST/PUT/PATCH routes and
   `--allow-deletes` adds DELETE routes: only against a local throwaway
   database, since boundary-valid bodies, accepted invalid ones and DELETEs
   on existing ids all change data. `--extra-endpoints <file>` adds routes
   that exist in the code but not in the OpenAPI document.
   `--delay-ms` spaces requests on a shared DEV host (the profile's request
   delay; it applies per process, so parallel runs each pause separately).
   `--fail-on-flags` turns flags into exit 1 for one-command gates, and
   `--fail-on-gaps` turns coverage gaps into exit 3 (cap reached, endpoints
   not reached, inconclusive scope checks, user B's token rejected, nothing
   sent), so a gate cannot pass on a run whose token had expired.
   Every read route first gets one normal request (`baseline:valid`). When
   that is turned away, the endpoint goes in `meta.not_reached`: the rest of
   its probes met auth or a 404, not the handler.
3. **Summarise, then judge.**
   ```bash
   python3 <qc>/scripts/summarize.py "<scratchpad>"/qc-<svc>-*.json [--accept <file>] \
     [--baseline <earlier JSON>...] [--fail-on-new]
   ```
   It opens with what the run did **not** test (*Not reached*, *Inconclusive
   scope checks*, *Not probed*, skipped endpoints, a request cap that cut the
   run short), then groups results by endpoint × probe × flag, worst first,
   with a replay line each, and shows the status mix per endpoint, missing or
   weak security headers, notes, and accept rules that matched nothing.
   With `--baseline` it lists New / Fixed / Still failing, and says when the
   two runs covered different scopes; `--fail-on-new` makes that a
   regression gate. Flags are heuristics (`probe.py --help` lists them all):
   judge each against the route's intent. Open the raw JSON only for the rows
   the summary points to.
4. **Accept what is by design.** Findings the team accepts (a public route,
   a header a gateway adds) go in an accept file, listed in the profile, so
   later runs and gates stay quiet about them. Format: `probe.py --help`.
   Give every rule a `path` and a `reason`: a rule without a path accepts
   that flag on every route, and a mistyped key is refused.
5. **Scope by name.** When the user names a route group, an endpoint, or a
   project-specific endpoint ID, map it to a path prefix (the profile says
   where IDs are mapped) and pass `--only`.

GraphQL or RPC services: the engine does not speak them. Treat them as a code
target (below) and write temporary tests against the resolvers or handlers.

## Code target, through its test runner

For client apps, libraries, CLIs, and the server's own units: exercise parsing,
validation, and state logic with hostile inputs.

- **Baseline first**: run the existing suite, so new failures are yours.
- **Start from a template.** `<qc>/templates/` has a seeded hostile-input
  generator with negative, edge, and fuzz groups for Dart/Flutter
  (`hostile_inputs_test.dart`) and Vitest/Jest (`hostile_inputs.test.ts`);
  copy it, fill its TODOs with the unit in scope. For other stacks, port the
  same shape.
- **Temporary tests live inside the project**, because runners only collect
  files under it and imports only resolve there. Use a `qc_tmp` folder in the
  test root, run just that folder, and delete it after reporting unless the
  user wants the tests kept (then move them next to the existing tests and
  name them like those).

| Stack | Runner | Temporary tests | Fuzz / property support |
|---|---|---|---|
| Dart / Flutter | `flutter test` / `dart test` | `test/qc_tmp/` | seeded `Random` loops |
| JS / TS | Vitest, Jest | `src/**/qc_tmp/` or `test/qc_tmp/` | `fast-check` if already a dependency, else seeded loops |
| Python | pytest | `tests/qc_tmp/` | `hypothesis` if installed, else seeded loops |
| .NET | `dotnet test` | `qc_tmp/` folder in the existing test project | FsCheck if referenced, else seeded loops |
| Java / Kotlin | JUnit (Gradle/Maven) | `src/test/.../qc_tmp/` | jqwik if present, else seeded loops |
| Go | `go test` | `qc_tmp_test.go` beside the package | native `go test -fuzz` |
| Rust | `cargo test` | `tests/qc_tmp.rs` | `proptest` if present, else seeded loops |

Do not add dependencies for a QC run. Use what the project already has.

- **negative / edge**: model deserialisers (`fromJson`, DTO mappers), form
  validators, repository and API-response parsing; feed missing fields, wrong
  types, nulls, empty lists, huge strings, bad dates, boundary numbers.
- **fuzz**: seeded random structures into parsers and validators; assert
  parse-or-handled-error, never an unhandled crash.
- **security**: work through `security-code-review.md` (next to this
  file): ownership checks in queries, mass assignment, string-built SQL,
  token validation and storage, output escaping, logging, client storage and
  transport, dependency audit. Read, don't exfiltrate; never touch secret
  config.
