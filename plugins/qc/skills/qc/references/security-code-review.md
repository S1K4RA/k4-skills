# Security review of code targets

The probe engine sees responses, not causes. Use this checklist for a code
target (an app, a library, the server's own units), and to trace an HTTP
finding to the line that causes it. Each item says what to look for and what
makes it a finding. Report only what the code shows; a pattern that *could*
be unsafe elsewhere is a note, not a finding.

Read source code. Do not open secret or config-secret files to do this
(`scope-and-safety.md` lists them): whether a secrets file is *tracked* is a
question for `git ls-files`, which shows names, not contents.

## Access control

| Look at | Finding when |
|---|---|
| Every route / handler / resolver | one that changes or returns non-public data has no auth attribute, middleware or guard, and nothing upstream adds it |
| Queries that load a record by id | the id comes from the request and the query does not also filter by the caller (owner, tenant, dealer): any signed-in user can read or change it |
| Role or permission checks | they run in the client only, or after the data has already been loaded and returned |
| Request bodies bound straight onto an entity or model | the caller can set fields it should not (`role`, `isAdmin`, `ownerId`, `price`, `status`): bind to a DTO that lists what is allowed |
| List and export endpoints | no page-size ceiling, or the filter that scopes the list to the caller is optional |

## Input handling

| Look at | Finding when |
|---|---|
| SQL and other query languages | a query is built by concatenating or interpolating request data instead of using parameters |
| Shell commands, file paths, URLs fetched by the server | request data reaches them without an allow-list (command injection, path traversal, requests to internal hosts) |
| Deserialisation | untrusted input is deserialised into arbitrary types (polymorphic type names taken from the payload) |
| HTML and templates | request data is written unescaped (`innerHTML`, `v-html`, `dangerouslySetInnerHTML`, `\|safe`, raw template output) |
| Redirects | the target comes from the request and is not checked against known paths or hosts |
| File uploads | type and size are not checked server-side, or the stored name comes from the client |

## Tokens, sessions, secrets

| Look at | Finding when |
|---|---|
| Token validation set-up (in code) | signature, expiry, issuer or audience checks are switched off, or the accepted algorithms are not pinned |
| Password handling | stored or compared in plain text, or hashed with a fast hash (MD5, SHA-1, unsalted SHA-256) |
| Logging and error handlers | tokens, passwords, full request bodies or personal data are logged, or exception details are returned to the client |
| Tracked files (`git ls-files`, names only) | a secrets file is committed, or `.gitignore` does not cover the ones `scope-and-safety.md` names |
| CORS and cookie set-up | any origin is allowed together with credentials; session cookies lack `HttpOnly`, `Secure` or `SameSite` |
| Login, reset and OTP endpoints | no attempt limit or lockout (read the code for it; do not test it by hammering the endpoint) |

## Client apps (mobile, web)

| Look at | Finding when |
|---|---|
| Where tokens are kept | in plain storage (`SharedPreferences`, `UserDefaults`, `localStorage`) rather than the platform's secure store |
| Transport | cleartext HTTP is allowed, or certificate checks are disabled outside debug builds |
| Deep links and route parameters | a parameter is used without validation to open a screen, load a record or call the API |
| Bundled files | API keys or secrets are compiled into the app |
| Logs and crash reports | tokens or personal data are printed, including in release builds |
| WebViews | JavaScript is enabled for content the app does not control |

## Dependencies

Run the audit command the project already has, if any, and report its high
and critical findings: `npm audit`, `dotnet list package --vulnerable`,
`pip-audit`, `cargo audit`, `govulncheck ./...`, `flutter pub outdated`. Do
not install a scanner for a QC run; say that no audit tool was available.

## Reporting

Each finding names the file and line, the input that reaches it, and what a
correct version does. Where the project has tests, the best evidence is a
failing test in `qc_tmp` (see `targets.md`): the ownership check that is
missing, the marker that comes out unescaped. Never paste a secret, a token
or another user's data into the report.
