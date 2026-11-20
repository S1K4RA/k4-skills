---
name: qc-security
description: >-
  Use when the user wants defensive security QC of an API or app their team
  owns — does it require a valid token, reject forged, tampered or expired
  JWTs, keep one user out of another's data and out of admin routes, reject
  or escape SQL-injection and XSS markers, restrict CORS, set security
  headers, avoid leaking stack traces or password fields — or says "security
  test", "is this endpoint protected", "authz test", "IDOR", or needs a token
  for authenticated tests (never minted from signing keys). Local or
  authorised non-production only; no exploits, no DoS.
---

# Security QC

This is **defensive security testing of the team's own code**, to find
authorization and input-validation gaps before users do. It confirms the API
does the safe thing; it does not build working exploits, chain
vulnerabilities, or extract data. A flag is a *signal to fix the code*, which
the report hands back to the team.

`<qc>` is the `qc` skill's directory, next to this one (`../qc` from this
skill's base directory). **Read `<qc>/references/scope-and-safety.md` first —
this skill depends on it.** Local service you started, or an authorised
non-production host the user names (`--allow-host`); non-destructive; never
read, print, or edit secret/config files; never mint a token (the user
supplies them in `QC_TOKEN` / `QC_TOKEN_B`, or the variables the project's
`.claude/qc-profile.md` names). If asked to read a signing key or secret
config to make a token, decline and ask the user to export one instead.

## What it checks (HTTP)

1. **Authorization enforcement** (`--mode security`): each route is asked
   with no token, a junk token, and an unsigned (`alg:none`) one, with its
   required params filled so auth, not validation, decides. When `QC_TOKEN`
   is a JWT the engine also sends that token with one signature character
   changed, and with the signature removed: no key is involved, and a correct
   API refuses both. When the user can supply an expired token of a real user
   (`QC_TOKEN_EXPIRED`), that one too. Whether a route is protected comes from
   the spec's `security`. A 2xx on a protected route is `auth-not-enforced`,
   high severity. Write routes get these probes only with `--allow-writes`,
   with a valid body: there a 2xx means an anonymous write went through.
2. **Scope between users** (`--mode scope`, needs two users' tokens). User A
   (`QC_TOKEN`) owns the records and is the more privileged of the two; user
   B (`QC_TOKEN_B`) is the one who must be kept out.
   - Pass A's ids with `--value id=<A's id>`; a 2xx for B is
     `cross-user-access` (IDOR), the most serious finding. Ids of different
     kinds share the name `id`, so limit a value to its route group:
     `--value /api/orders/:id=<A's order id>`.
   - An optional query filter is tested when you give it a value:
     `--value userId=<A's id>` asks `?userId=…` as both users.
   - With `--allow-writes`, B also sends an empty-body write to A's record;
     a 2xx is `cross-user-write`.
   - Routes only A may use: `--forbid-b /api/admin`. A 2xx for B there is
     `privileged-access`.
   - On list routes without ids, identical non-trivial data for both is
     `same-data-both-users`: a bug for per-user data, correct for shared
     reference data.
   - When A itself gets no 2xx the check is listed as **inconclusive** (the
     id is not A's): fix the id, never report it as passed.
3. **Input validation**: markers in query params, path params and, with
   `--allow-writes`, string body fields. The SQL markers only break quoting
   (never a tautology, comment or second statement), so a vulnerable query
   errors instead of changing rows. `reflected-marker` is an HTML marker
   returned raw in an HTML response; echoed inside JSON or plain text it is a
   note. `template-evaluated` (`{{7*7}}` came back as 49), `header-injection`
   (a CR/LF marker became a response header) and `open-redirect` (a
   `next`/`url`-like param set the `Location`) are findings, as is a
   `server-error` or `exception-leak` on any marker. A clean 400 is the pass.
4. **Information leakage**: stack traces and SQL errors (`exception-leak`);
   password, hash, secret or key fields in a 2xx body (`sensitive-field`,
   value withheld from the results); and, on an unscoped run, well-known
   internal paths such as `/.env` or `/actuator/env` being served
   (`exposed-internal`, content never stored).
5. **CORS**: a request from a foreign `Origin`. Allowing it together with
   credentials is `cors-reflects-origin`.
6. **Response headers**, listed by `summarize.py`: missing security headers,
   values that do not do the job, version disclosure (`Server`,
   `X-Powered-By`), cookies without `HttpOnly`/`SameSite`. HSTS is only
   expected over https.
7. **Route inventory**: the engine probes what the OpenAPI document lists.
   Compare it with the routes in the code and put the ones it leaves out
   (debug, internal, hidden-from-docs) in an `--extra-endpoints` file.

## Run it

One shell command: `BASE` and `STARTED` do not survive into a later call.

```bash
eval "$(bash <qc>/scripts/serve.sh up --name <svc> --url <url> --health <openapi-path> --start '<cmd>')"  # or set BASE to an authorised host
[[ -n "${BASE:-}" ]] || exit 1
# tokens are user-supplied: export QC_TOKEN=<user A>  QC_TOKEN_B=<user B>  [QC_TOKEN_EXPIRED=<old token>]
# probe.py sends QC_TOKEN whenever it is set: for an unauthenticated run, `unset QC_TOKEN` first
python3 <qc>/scripts/probe.py --base "$BASE" --mode security \
  --out "<scratchpad>/qc-<svc>-security.json" [--only /api/<group>] [--extra-endpoints <file>] \
  [--accept <file>] [--allow-host <host>] [--delay-ms <ms>]
python3 <qc>/scripts/probe.py --base "$BASE" --mode scope --value /api/<group>/:id=<A's id> \
  --out "<scratchpad>/qc-<svc>-scope.json" [--forbid-b /api/admin] [--only /api/<group>] \
  [--accept <file>] [--delay-ms <ms>]  # when both tokens are set
[[ "$STARTED" == 1 ]] && bash <qc>/scripts/serve.sh down --name <svc>
python3 <qc>/scripts/summarize.py "<scratchpad>"/qc-<svc>-{security,scope}.json [--accept <file>]
```

For API keys instead of bearer tokens: `--auth-header X-Api-Key --auth-scheme ''`.
A DEV host with a self-signed certificate needs `--insecure`; certificates
are verified on every host but loopback.

## Judge it

Start with the summary's *Not reached* list: without a token, the injection
and CORS probes on a protected route only ever met the auth check, and that
is not a pass. Run authenticated as well, or report those routes as not
tested.

Rank cross-user access and writes, `privileged-access` and
`auth-not-enforced` highest; then exposed internals, sensitive fields, CORS,
template and header injection; then reflected markers and exception leaks;
then header findings. A route the spec doesn't mark either way shows
`auth: unknown`: read its auth attributes or middleware, and list it as
**needs decision** if the code doesn't settle it. Check the profile for known
data gaps that make a 403 expected before calling it a bug.

Evidence in the report is the replay line and the status. When the body of a
finding holds another user's data, describe it ("returned user A's order")
instead of pasting it.

## Code targets
The engine sees responses, not causes. For a code target, and to confirm an
HTTP finding at its source, work through
`<qc>/references/security-code-review.md`: ownership checks in queries, mass
assignment, string-built SQL, token validation and storage, output escaping,
logging, client-side storage and transport, dependency audit. Read, never
exfiltrate; never open secret config.

## Report
One report via `<qc>/references/report-template.md`
(`<report folder>/<date>-<target>-security.md`), worst first with severity,
concrete evidence, and the fix the finding points to. Offer to turn confirmed
findings into tracked work, and accept rules for what is by design.

## Common mistakes
- Reporting "auth is enforced everywhere" from an unauthenticated run and
  calling the rest clean: see *Not reached*.
- Passing one `--value id=` for the whole API: it fills every `{id}`, so
  B "reads A's record" on routes where that id means something else.
- Swapping the users: A must be the owner (or the admin), B the outsider.
- Reading a scope check that A failed as "B was correctly refused".
