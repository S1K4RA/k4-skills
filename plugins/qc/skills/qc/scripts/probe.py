#!/usr/bin/env python3
"""Black-box HTTP probe engine for QC of an API you own.

Stdlib only (urllib) so it runs on any Python 3.8+ with no pip installs.

It reads a target's OpenAPI document (OpenAPI 3 or Swagger 2, JSON; YAML too
when PyYAML happens to be installed) or an explicit endpoint list, then sends a
bounded set of probes per mode and records what came back. It does not decide
pass/fail on its own for the subtle cases: it emits structured JSON that the
calling skill (Claude) reads and judges against the endpoint's intended
behaviour. Clear-cut signals are flagged inline so nothing gets lost;
summarize.py condenses a run (or compares it with an earlier one).

Modes:
  negative  wrong types, missing required fields, bad methods, malformed bodies
  edge      boundary values, from the schema (min/max, maxLength, enum, format)
            plus generic ones: empty, huge, zero, negative, unicode, whitespace
  fuzz      random/structured junk in each parameter and body field
  security  auth enforcement (no / invalid / unsigned / tampered / expired
            token), CORS, injection *markers* that should be rejected or
            escaped, sensitive fields, exposed internal paths, response headers
  scope     the same requests as user A and as user B (needs --token-env-b):
            does B reach A's records, or routes only A may use

Flags (heuristics for the caller to judge), worst first:
  cross-user-access  scope: user B got a 2xx on a path or query filled with
                     A's ids
  cross-user-write   scope: user B's write to A's record got a 2xx
  privileged-access  scope: user B got a 2xx on a --forbid-b route
  auth-not-enforced  2xx without a valid token on a route the spec protects
  exposed-internal   a well-known internal path (/.env, /actuator/env, ...)
                     is served; its content is never stored
  sensitive-field    a 2xx body carries a password, hash, secret or key field
  cors-reflects-origin  a foreign Origin is allowed, with credentials
  template-evaluated a template marker came back evaluated ({{7*7}} as 49)
  header-injection   a CR/LF marker in a parameter became a response header
  open-redirect      a redirect-like parameter set the Location to our marker
  exception-leak     stack trace, SQL or driver error in the body
  no-response        connection refused/reset mid-run (a crash?)
  server-error       5xx
  reflected-marker   an HTML marker came back raw in an HTML response
  accepted-invalid   2xx on input the schema or the probe says is invalid
  timeout            no answer within --timeout (a hang)
  same-data-both-users  scope: identical 2xx bodies (16+ bytes) for A and B on
                     a route that is not public; expected on shared reference
                     data, so judge or accept it
  slow               answered, but slower than --slow-ms

A clean result only counts when the probe got as far as the handler. Every
read route first gets one normal request (probe "baseline:valid", or
"headers:baseline" in security mode); when that is turned away (401/403, 404,
a redirect, a 4xx) the endpoint is listed in meta.not_reached. Routes and
parts that got no probes at all are in meta.unprobed, with the reason.

Scope & safety (enforced here, not just documented):
  - Only http(s)://localhost, 127.0.0.1, or a host passed via --allow-host.
    Any other host aborts. Redirects are recorded, never followed, so a probe
    cannot leave that host (or carry the token elsewhere).
  - Read-only by default. POST/PUT/PATCH routes are probed only with
    --allow-writes, DELETE routes only with --allow-deletes. Most bodies are
    invalid variants meant to be *rejected*, but boundary values that the
    schema allows, markers in free-text fields and the auth probes are valid
    requests: a correct target stores them. Use both flags only against a
    throwaway database.
  - A global request cap, a per-request timeout and an optional delay keep this
    from ever looking like a load or denial-of-service test.
  - TLS certificates are verified for every host except loopback; --insecure
    turns that off for a DEV host with a self-signed certificate.
  - Tokens are read from the environment and never written to the results;
    a token echoed back by the target is replaced with <token>. The engine
    signs nothing: the tampered variants are the user's own token with its
    signature broken or removed, which a correct API must refuse.

Endpoint list format (--endpoints instead of OpenAPI, --extra-endpoints to add
routes the OpenAPI document does not list):
  [{"path": "/api/items/{id}", "method": "GET", "auth": "required",
    "params": [{"name": "page", "in": "query", "type": "integer",
                "required": false, "schema": {"type": "integer", "minimum": 1}}],
    "body_schema": null}]
  "auth" is required | public | unknown; "body_schema" is a JSON Schema object.

Values (--value, repeatable): NAME=VALUE fills a path, query or required header
parameter of that name on every route; /path/part:NAME=VALUE only on routes
whose path contains /path/part (ids of different kinds share the name "id").

Accepted findings (--accept FILE): a JSON list of rules; a flag matching a rule
moves to "accepted_flags" and no longer counts (summarize.py honours the same
file, including "missing-header:<Name>" and "header-issue:<key>" rules):
  [{"flag": "auth-not-enforced", "method": "GET", "path": "/api/health",
    "probe": "authz:", "reason": "public by design"}]
  Only these keys are allowed (a typo is refused rather than ignored); every
  key but "flag" is optional; "probe" matches as a prefix.

Exit status: 0 done; 1 flags with --fail-on-flags, or no endpoints; 2 refused
or bad arguments; 3 coverage gaps with --fail-on-gaps (request cap reached,
endpoints not reached, inconclusive scope checks, user B's token rejected,
nothing sent at all).

Usage:
  probe.py --base http://localhost:5040 --mode negative --out results.json \
           [--openapi <url-or-file>] [--endpoints endpoints.json] \
           [--extra-endpoints more.json] \
           [--token-env QC_TOKEN] [--token-env-b QC_TOKEN_B] \
           [--token-env-expired QC_TOKEN_EXPIRED] \
           [--auth-header Authorization] [--auth-scheme Bearer] \
           [--value id=7 --value /api/orders/:id=7] [--only /api/items] \
           [--forbid-b /api/admin] [--allow-writes] [--allow-deletes] \
           [--max-requests 300] [--iterations 25] [--seed 1337] [--timeout 8] \
           [--slow-ms 3000] [--delay-ms 0] [--accept accepted.json] \
           [--allow-host dev.internal] [--insecure] \
           [--fail-on-flags] [--fail-on-gaps]
"""
import argparse
import base64
import copy
import http.client
import json
import os
import random
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

VERSION = "1.3.0"

# ── marker payloads ─────────────────────────────────────────────────────────
# These are detection markers, not weaponised exploits. The point of sending
# them is to confirm the API *rejects or escapes* them. The SQL markers only
# break a query's quoting (a syntax error if the value is concatenated in);
# none of them is a tautology, a comment or a second statement, so a vulnerable
# query fails instead of matching, changing or deleting more rows.
SQLI_MARKERS = ["qc'mark", 'qc"mark', "qc'\"mark", "qc\\mark"]
XSS_MARKERS = ["<script>qcmark</script>", "\"><img src=x>", "javascript:qcmark"]
PATH_MARKERS = ["../../qcmark", "..\\..\\qcmark", "%2e%2e%2fqcmark"]
TEMPLATE_MARKER = "qc{{7*7}}${7*7}mark"       # evaluated: "qc49..." or "...49mark"
CRLF_MARKER = "qc\r\nX-Qc-Injected: 1"        # injected: an X-Qc-Injected header
REDIRECT_MARKER = "https://qc-redirect.invalid/qcmark"
REDIRECT_PARAMS = re.compile(
    r"^(next|ur[il]|redirect|redirect_?(ur[il]|to)|return|return_?(ur[il]|to)|"
    r"continue|dest|destination|callback|target|goto|forward)$", re.I)
CORS_ORIGIN = "https://qc-origin.invalid"
OVERFLOW = "A" * 20000
UNICODE = "héllo→世界→🙂→\u0000​"
WHITESPACE = "   \t\n  "

EDGE_STRINGS = ["", " ", WHITESPACE, "0", "-1", "-0", OVERFLOW, UNICODE,
                "null", "NaN", "undefined", "true", "999999999999999999999",
                "2020-13-45", "1e309"]
EDGE_NUMBERS = [0, -1, -0, 2**31, -(2**31) - 1, 2**63, -(2**63) - 1,
                999999999999, 0.0000001, -999999999999, float("inf")]

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SECURITY_HEADERS = ("Strict-Transport-Security", "X-Content-Type-Options",
                    "X-Frame-Options", "Content-Security-Policy", "Cache-Control")
DISCLOSURE_HEADERS = ("Server", "X-Powered-By", "X-AspNet-Version", "X-AspNetMvc-Version")

# Worst first; summarize.py orders findings by it.
FLAG_ORDER = ["cross-user-access", "cross-user-write", "privileged-access",
              "auth-not-enforced", "exposed-internal", "sensitive-field",
              "cors-reflects-origin", "template-evaluated", "header-injection",
              "open-redirect", "exception-leak", "no-response", "server-error",
              "reflected-marker", "accepted-invalid", "timeout",
              "same-data-both-users", "slow"]
HIGH_FLAGS = set(FLAG_ORDER[:6])

# A field whose name says it holds a credential (password, passwordHash,
# hashed_password, clientSecret, api_key, salt ...), with a non-empty value.
# Names that only mention one (passwordMinLength, passwordUpdatedAt,
# secretQuestion) are not. The value is replaced before anything is written
# to the results.
SENSITIVE_FIELD = re.compile(
    r'"(\w*(?:password|passwd|pwd)(?:_?(?:hash|digest|salt|enc\w*))?|'
    r'\w*(?:secret|secret_?key|private_?key|api_?key)|salt|ssn)"'
    r'\s*:\s*("(?:[^"\\]|\\.)+"|[1-9]\d*)', re.I)

# Internal paths that should never be served, and what a real hit looks like
# (a single-page app answers 200 to anything, so the status is not enough).
# Sent without a token. The body is never stored. The first two are plain
# text files: an HTML page that happens to contain `name=value` lines is not one.
PLAIN_TEXT_EXPOSURES = ("/.env", "/.git/config")
EXPOSURE_PATHS = [
    ("/.env", r"(?m)^(export\s+)?[A-Z][A-Z0-9_]*=\S"),
    ("/.git/config", r"(?m)^\[core\]"),
    ("/actuator/env", r"propertySources"),
    ("/actuator", r'"_links"'),
    ("/metrics", r"(?m)^# (HELP|TYPE) "),
    ("/debug/pprof/", r"pprof"),
    ("/debug/vars", r'"memstats"'),
    ("/server-status", r"Apache Server Status"),
    ("/phpinfo.php", r"phpinfo\(\)|PHP Version"),
    ("/elmah.axd", r"Error Log for"),
    ("/trace.axd", r"Application Trace"),
    ("/_profiler", r"Symfony Profiler"),
]

# Where frameworks usually serve their OpenAPI document, tried in order when
# --openapi is not given (ASP.NET, FastAPI, Spring, Express/Nest, misc).
OPENAPI_PATHS = ["/swagger/v1/swagger.json", "/openapi.json", "/v3/api-docs",
                 "/swagger.json", "/api-docs", "/api/openapi.json",
                 "/docs/openapi.json", "/api-docs.json", "/openapi.yaml"]

# Lower-cased substrings that mean a response leaked internals: stack traces
# and SQL/driver errors across the common server stacks.
LEAK_SIGNATURES = (
    "stack trace", "stacktrace", "unhandled exception",
    "microsoft.data.sqlclient", "sqlexception", "nullreferenceexception",
    "dbupdateexception", "java.lang.", "exception in thread", "org.hibernate",
    "traceback (most recent call last)", "psycopg2", "sqlalchemy.exc",
    "sqlite3.operationalerror", "django.db", "unhandledpromiserejection",
    "pdoexception", "activerecord::", "sqlstate", "pg::",
    "syntax error at or near", "you have an error in your sql syntax",
    "unclosed quotation mark",
)
# Stack-frame shapes: .NET "   at A.B.C() in /x.cs:line 3", Java "\tat a.b.C(",
# Node "    at Object.<anonymous> (/x.js", Go "goroutine 7 [running]",
# PHP "in /x.php on line 12", Oracle "ORA-00942".
LEAK_PATTERNS = re.compile(
    r"(^|\n)[ \t]+at [\w.$<>`\[\]]+(\.[\w$<>`\[\]]+)*\s*\(|"
    r"goroutine \d+ \[|"
    r"in \S+\.php on line \d+|"
    r"\bora-\d{5}\b")

TIMEOUT = 8.0
SLOW_MS = 3000
ACCEPT_RULES = []
ACCEPT_KEYS = {"flag", "method", "path", "probe", "reason"}
INSECURE = False   # --insecure: skip TLS verification on non-loopback hosts too
SCRUB = []         # token strings that must never reach the results file


def iso_now():
    return datetime.now(timezone.utc).isoformat()


_LOOPBACK = {}


def is_loopback(host):
    """localhost, a loopback address, or a name that resolves to one."""
    if host not in _LOOPBACK:
        ok = host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
        if not ok and host:
            try:
                ok = socket.gethostbyname(host).startswith("127.")
            except (OSError, UnicodeError):
                ok = False
        _LOOPBACK[host] = ok
    return _LOOPBACK[host]


def host_allowed(base, allow_hosts):
    u = urllib.parse.urlparse(base)
    host = u.hostname or ""
    return u.scheme in ("http", "https") and (is_loopback(host) or host in allow_hosts)


def ssl_context(url, insecure):
    """Local dev certificates are self-signed, so loopback is not verified.
    Every other host is, unless the caller asked for --insecure."""
    ctx = ssl.create_default_context()
    if insecure or is_loopback(urllib.parse.urlparse(url).hostname or ""):
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def transport_warnings(base, has_token):
    u = urllib.parse.urlparse(base)
    if has_token and u.scheme == "http" and not is_loopback(u.hostname or ""):
        return [f"the token is sent over plain http to {u.hostname}: anyone on the "
                "network path can read it. Use the https URL of that host."]
    return []


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx is an answer to record, not an instruction to follow: following
    it would turn a login redirect into a 200 and could take the request (and
    its Authorization header) to a host nobody authorised."""
    def redirect_request(self, *args, **kwargs):
        return None


_OPENERS = {}


def _opener(url):
    verified = not (INSECURE or is_loopback(urllib.parse.urlparse(url).hostname or ""))
    if verified not in _OPENERS:
        _OPENERS[verified] = urllib.request.build_opener(
            _NoRedirect, urllib.request.HTTPSHandler(context=ssl_context(url, INSECURE)))
    return _OPENERS[verified]


class Caps:
    """Global request budget (and optional spacing) so a run can never turn
    into a load test."""
    def __init__(self, limit, delay_ms=0):
        self.limit = limit
        self.delay = delay_ms / 1000.0
        self.used = 0

    def take(self):
        if self.used >= self.limit:
            return False
        if self.used and self.delay:
            time.sleep(self.delay)
        self.used += 1
        return True


def do_request(method, url, body=None, headers=None, timeout=None, raw=None, limit=8192):
    """`body` is JSON-encoded; `raw` sends bytes/str as-is (for malformed bodies).
    `limit` caps the bytes read from the response; None reads it all (OpenAPI).
    Response header names come back lower-cased."""
    headers = dict(headers or {})
    data = None
    if raw is not None:
        data = raw.encode("utf-8") if isinstance(raw, str) else raw
        headers.setdefault("Content-Type", "application/json")
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    t0 = time.time()

    def answer(status, hdrs, payload):
        return {"url": url[:2000], "status": status, "ms": round((time.time() - t0) * 1000),
                "headers": {k.lower(): v for k, v in (hdrs.items() if hdrs else [])},
                "cookies": (hdrs.get_all("Set-Cookie") or []) if hdrs else [],
                "body": payload.decode("utf-8", "replace")}
    try:
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        with _opener(url).open(req, timeout=timeout or TIMEOUT) as r:
            return answer(r.status, r.headers, r.read(limit) if limit else r.read())
    except urllib.error.HTTPError as e:   # every non-2xx, redirects included
        try:
            payload = e.read(limit) if limit else e.read()
        except (OSError, http.client.HTTPException):
            payload = b""
        return answer(e.code, e.headers, payload)
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError,
            http.client.HTTPException) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, ssl.SSLCertVerificationError):
            print(f"REFUSED: the TLS certificate of {urllib.parse.urlparse(url).hostname} "
                  f"could not be verified ({reason}). If this is a DEV host with a "
                  "self-signed certificate, pass --insecure.", file=sys.stderr)
            sys.exit(2)
        return {"url": url[:2000], "status": None, "ms": round((time.time() - t0) * 1000),
                "headers": {}, "cookies": [], "body": "", "error": str(reason)}


# ── OpenAPI loading ─────────────────────────────────────────────────────────

def parse_spec(text):
    try:
        return json.loads(text)
    except ValueError:
        try:
            import yaml  # optional; only when the project already has PyYAML
        except ImportError:
            return None
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError:
            return None


def _get_spec(url):
    """GET a spec URL, following redirects only while they stay on its origin."""
    origin = urllib.parse.urlparse(url)[:2]
    for _ in range(4):
        r = do_request("GET", url, timeout=10, limit=None)
        if r["status"] not in (301, 302, 303, 307, 308):
            return r
        url = urllib.parse.urljoin(url, r["headers"].get("location", ""))
        if urllib.parse.urlparse(url)[:2] != origin:
            return r
    return r


def fetch_spec(args):
    """Return (spec dict, source) from --openapi (URL or file) or discovery."""
    if args.openapi and not args.openapi.startswith(("http://", "https://")):
        with open(args.openapi, encoding="utf-8") as f:
            return parse_spec(f.read()), args.openapi
    candidates = [args.openapi] if args.openapi else [
        args.base.rstrip("/") + p for p in OPENAPI_PATHS]
    for url in candidates:
        r = _get_spec(url)
        if r["status"] == 200 and r["body"]:
            spec = parse_spec(r["body"])
            if isinstance(spec, dict) and spec.get("paths"):
                return spec, url
    return None, ", ".join(candidates)


JSON_TYPES = {"string", "integer", "number", "boolean", "object", "array", "null"}


def resolve(spec, node, seen=(), memo=None):
    """Inline local $refs (and merge allOf) so schemas carry their real limits.
    `seen` is the chain of $refs being expanded: a schema that refers back to
    itself ends as {} instead of looping, however deeply it is nested. `memo`
    holds the $refs already expanded in this call, so a spec whose schemas all
    refer to each other costs one expansion per schema, not one per path.
    OpenAPI 3.1 type lists (["string", "null"]) become the one real type."""
    if memo is None:
        memo = {}
    if isinstance(node, list):
        return [resolve(spec, n, seen, memo) for n in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or ref in seen:
            return {}
        if ref not in memo:
            target = spec
            for part in ref.lstrip("#/").split("/"):
                target = target.get(part.replace("~1", "/").replace("~0", "~"), {}) \
                    if isinstance(target, dict) else {}
            memo[ref] = resolve(spec, target, seen + (ref,), memo)
        return memo[ref]
    out = {k: resolve(spec, v, seen, memo) for k, v in node.items()}
    kinds = out.get("type")
    if isinstance(kinds, list) and kinds and set(kinds) <= JSON_TYPES:
        out["type"] = next((k for k in kinds if k != "null"), "null")
    if "allOf" in out:
        merged = {"type": "object", "properties": {}, "required": []}
        for part in out.pop("allOf"):
            merged["properties"].update(part.get("properties", {}))
            merged["required"] += part.get("required", [])
        merged["properties"].update(out.get("properties", {}))
        merged["required"] += out.get("required", [])
        out = {**out, **merged}
    for key in ("oneOf", "anyOf"):
        if key in out and out[key] and "type" not in out:
            out = {**out[key][0], **{k: v for k, v in out.items() if k != key}}
    return out


def auth_of(spec, op):
    """required | public | unknown, from the operation's or the global
    `security`. An empty list, or an empty requirement, means public."""
    sec = op.get("security", spec.get("security"))
    if sec is None:
        return "unknown"
    if not sec or any(not req for req in sec):
        return "public"
    return "required"


def _listed(path):
    """Endpoints from an --endpoints / --extra-endpoints file, with defaults."""
    with open(path, encoding="utf-8") as f:
        eps = json.load(f)
    for ep in eps:
        ep["method"] = ep.get("method", "GET").upper()
        ep.setdefault("params", [])
        ep.setdefault("auth", "unknown")
        ep.setdefault("body_schema", None)
        ep.setdefault("has_body", bool(ep["body_schema"]))
        ep["body_schema"] = resolve({}, ep["body_schema"])
        for p in ep["params"]:
            p["schema"] = resolve({}, p.get("schema") or {"type": p.get("type", "string")})
            p["type"] = p["schema"].get("type", "string")
    return eps


def _from_spec(spec):
    # Path prefix the routes are mounted under: Swagger 2 basePath, or the
    # path part of the first OpenAPI 3 server url.
    prefix = spec.get("basePath") or ""
    servers = spec.get("servers") or []
    if not prefix and servers and isinstance(servers[0], dict):
        prefix = urllib.parse.urlparse(servers[0].get("url", "")).path
    prefix = prefix.rstrip("/")
    eps = []
    for path, item in spec.get("paths", {}).items():
        item = resolve(spec, item) if "$ref" in item else item
        shared = item.get("parameters", [])  # path-level parameters
        for method, op in item.items():
            if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
                continue
            params, body_schema = [], None
            has_body = "requestBody" in op
            if has_body:
                content = resolve(spec, op["requestBody"]).get("content", {})
                media = next((m for m in content if "json" in m), None)
                if media:
                    body_schema = content[media].get("schema")
            for p in shared + op.get("parameters", []):
                p = resolve(spec, p)
                if p.get("in") == "body":  # Swagger 2 body parameter
                    has_body, body_schema = True, p.get("schema")
                    continue
                # Swagger 2 keeps the schema keywords on the parameter itself.
                schema = p.get("schema") or {k: v for k, v in p.items() if k in (
                    "type", "format", "enum", "minimum", "maximum", "minLength",
                    "maxLength", "items", "default")}
                params.append({"name": p.get("name"), "in": p.get("in"),
                               "type": schema.get("type", "string"),
                               "required": p.get("required", False),
                               "schema": schema})
            eps.append({"path": prefix + path, "method": method.upper(),
                        "params": params, "has_body": has_body,
                        "body_schema": body_schema, "auth": auth_of(spec, op)})
    return eps


def load_endpoints(args):
    """Return [{path, method, params, has_body, body_schema, auth, siblings}].
    `siblings` are the methods defined on the same path, so a wrong-method
    probe never turns out to be a real operation."""
    if args.endpoints:
        eps = _listed(args.endpoints)
    else:
        spec, source = fetch_spec(args)
        if not spec:
            print(f"could not load an OpenAPI document from {source}; pass "
                  "--openapi <url-or-file> or --endpoints <file>", file=sys.stderr)
            return []
        eps = _from_spec(spec)
    if args.extra_endpoints:
        known = {(e["method"], e["path"]) for e in eps}
        eps += [e for e in _listed(args.extra_endpoints)
                if (e["method"], e["path"]) not in known]
    methods = {}
    for ep in eps:
        methods.setdefault(ep["path"], set()).add(ep["method"])
    for ep in eps:
        ep["siblings"] = methods[ep["path"]]
    return eps


# ── values from schemas ─────────────────────────────────────────────────────

def sample(schema, depth=0):
    """A plausible valid value for a schema: the base that body probes mutate."""
    schema = schema or {}
    for key in ("example", "default"):
        if key in schema:
            return schema[key]
    if schema.get("enum"):
        return schema["enum"][0]
    t = schema.get("type", "object" if "properties" in schema else "string")
    if t == "object" and depth < 4:
        return {k: sample(v, depth + 1) for k, v in schema.get("properties", {}).items()}
    if t == "array" and depth < 4:
        return [sample(schema.get("items"), depth + 1)]
    if t in ("integer", "number"):
        lo, hi = schema.get("minimum"), schema.get("maximum")
        v = 1 if lo is None else lo
        return v if hi is None else min(v, hi)
    if t == "boolean":
        return True
    fmt = schema.get("format", "")
    if fmt == "date":
        return "2024-01-01"
    if fmt == "date-time":
        return "2024-01-01T00:00:00Z"
    if fmt == "uuid":
        return "00000000-0000-0000-0000-000000000001"
    if fmt == "email":
        return "qc@example.com"
    return "q" * max(schema.get("minLength", 0), 2)


def wrong_type(schema):
    t = (schema or {}).get("type", "string")
    return {"integer": "notanumber", "number": "notanumber", "boolean": "maybe",
            "array": "notalist", "object": "notanobject"}.get(t, {"qc": 1})


def boundaries(schema):
    """[(label, value, invalid)] at the schema's own limits. invalid=True means
    the schema forbids the value, so a 2xx is accepted-invalid; False means it
    is the last allowed value."""
    s = schema or {}
    out = []
    lo, hi = s.get("minimum"), s.get("maximum")
    if lo is not None:
        out += [(f"min-1={lo - 1}", lo - 1, True), (f"min={lo}", lo, False)]
    if hi is not None:
        out += [(f"max+1={hi + 1}", hi + 1, True), (f"max={hi}", hi, False)]
    if s.get("maxLength") is not None:
        n = s["maxLength"]
        out += [(f"maxLength+1={n + 1}", "A" * (n + 1), True),
                (f"maxLength={n}", "A" * n, False)]
    if s.get("minLength"):
        n = s["minLength"]
        out.append((f"minLength-1={n - 1}", "A" * (n - 1), True))
    if s.get("enum"):
        out.append(("not-in-enum", "qc_not_in_enum", True))
    bad_format = {"date": "2020-13-45", "date-time": "2020-13-45T25:61:00Z",
                  "uuid": "not-a-uuid", "email": "not-an-email",
                  "uri": "not a uri"}.get(s.get("format"))
    if bad_format:
        out.append((f"bad-{s['format']}", bad_format, True))
    return out


def violates(schema, v):
    """True when a generic edge value breaks the schema's own numeric or
    length limits, so a 2xx on it is accepted-invalid too."""
    s = schema or {}
    t = s.get("type", "string")
    if isinstance(v, bool):
        return False
    if t in ("integer", "number"):
        try:
            n = float(v)
        except (TypeError, ValueError):
            return False
        lo, hi = s.get("minimum"), s.get("maximum")
        return (lo is not None and n < lo) or (hi is not None and n > hi)
    if t == "string" and isinstance(v, str) and s.get("maxLength") is not None:
        return len(v) > s["maxLength"]
    return False


def body_fields(schema, prefix=(), depth=0):
    """[(path, schema, required)] for every field of an object schema, nested
    objects included, so limits below the top level are exercised too."""
    out = []
    required = set(schema.get("required") or [])
    for name, fs in (schema.get("properties") or {}).items():
        fs = fs if isinstance(fs, dict) else {}
        path = prefix + (name,)
        out.append((path, fs, name in required))
        if depth < 3 and (fs.get("type") == "object" or "properties" in fs):
            out += body_fields(fs, path, depth + 1)
    return out


def with_field(body, path, value):
    """A copy of `body` with the field at `path` set to `value`."""
    out = copy.deepcopy(body)
    node = out
    for key in path[:-1]:
        if not isinstance(node.get(key), dict):
            node[key] = {}
        node = node[key]
    node[path[-1]] = value
    return out


def without_field(body, path):
    out = copy.deepcopy(body)
    node = out
    for key in path[:-1]:
        node = node.get(key) if isinstance(node, dict) else None
    if isinstance(node, dict):
        node.pop(path[-1], None)
    return out


def fill_path(path, values, default):
    return re.sub(r"\{([^}]+)\}",
                  lambda m: urllib.parse.quote(str(values.get(m.group(1), default)), safe=""),
                  path)


# ── tokens ──────────────────────────────────────────────────────────────────

def _b64d(segment):
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _b64e(obj):
    raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


# No signature at all, and an expiry far ahead, so only the missing signature
# can be the reason a correct API refuses it.
FORGED_UNSIGNED = "%s.%s." % (_b64e({"alg": "none", "typ": "JWT"}),
                              _b64e({"sub": "qc", "exp": 4102444800}))


def jwt_parts(token):
    """(header, payload, [segments]) when the token is a JWT, else None."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        return None
    try:
        header, payload = json.loads(_b64d(parts[0])), json.loads(_b64d(parts[1]))
    except (ValueError, TypeError):
        return None
    if not (isinstance(header, dict) and isinstance(payload, dict)):
        return None
    return header, payload, parts


def derived_tokens(token):
    """Broken variants of the user's own JWT that a correct API must refuse:
    one changed signature character, and the same claims with no signature.
    Nothing is signed here, so no key is needed (or wanted)."""
    jwt = jwt_parts(token)
    if not jwt:
        return []
    header, _, (h, p, sig) = jwt
    out = []
    if sig:
        mid = len(sig) // 2
        swapped = "A" if sig[mid] != "A" else "B"
        out.append(("authz:tampered-signature", f"{h}.{p}.{sig[:mid]}{swapped}{sig[mid + 1:]}"))
    out.append(("authz:unsigned-real-claims", f"{_b64e({**header, 'alg': 'none'})}.{p}."))
    return out


def scrub_list(tokens):
    """Strings to blank out of the results: each token, and for a JWT its
    payload and signature segments (the tampered variants reuse them)."""
    out = set()
    for token in tokens:
        if not token or len(token) < 8:
            continue  # too short to replace without mangling ordinary text
        out.add(token)
        jwt = jwt_parts(token)
        if jwt:
            out.update(seg for seg in jwt[2][1:] if len(seg) >= 8)
    return sorted(out, key=len, reverse=True)


def clean(text, status=None):
    """Text that is safe to store: tokens blanked, and on a 2xx the values of
    credential-like fields withheld."""
    text = text or ""
    for secret in SCRUB:
        text = text.replace(secret, "<token>")
    if status is not None and 200 <= status < 300:
        text = SENSITIVE_FIELD.sub(lambda m: f'"{m.group(1)}": "<withheld>"', text)
    return text


# ── flags and records ───────────────────────────────────────────────────────

def load_accept(path):
    """Accept rules from a JSON file. A rule with a mistyped key would match
    far more than its author meant, so unknown keys are an error."""
    with open(path, encoding="utf-8") as f:
        rules = json.load(f)
    if not isinstance(rules, list):
        raise ValueError(f"{path}: expected a JSON list of rules")
    for i, rule in enumerate(rules, 1):
        if not isinstance(rule, dict) or not isinstance(rule.get("flag"), str):
            raise ValueError(f'{path}: rule {i} needs a "flag"')
        unknown = sorted(set(rule) - ACCEPT_KEYS)
        if unknown:
            raise ValueError(f"{path}: rule {i} has unknown key(s) {', '.join(unknown)}; "
                             f"allowed: {', '.join(sorted(ACCEPT_KEYS))}")
    return rules


def accept_warnings(rules):
    out = []
    for i, rule in enumerate(rules, 1):
        if not rule.get("reason"):
            out.append(f"accept rule {i} ({rule['flag']}) has no reason")
        if rule["flag"] in HIGH_FLAGS and not rule.get("path"):
            out.append(f"accept rule {i} accepts {rule['flag']} on every route: give it a path")
    return out


def accepted(rule, ep, probe, flag_name):
    return (rule.get("flag") == flag_name
            and rule.get("method", ep["method"]) == ep["method"]
            and rule.get("path", ep["path"]) == ep["path"]
            and probe.startswith(rule.get("probe", "")))


def flag(resp, probe, ep, marker=None, invalid=None):
    """Heuristic inline flags for the clear-cut cases Claude shouldn't miss,
    plus informational notes that are not findings on their own."""
    flags, notes = [], []
    s = resp.get("status")
    body = resp.get("body", "") or ""
    h = {k.lower(): v for k, v in (resp.get("headers") or {}).items()}
    ctype = h.get("content-type", "").lower()
    ok = s is not None and 200 <= s < 300
    if s is None:
        err = (resp.get("error") or "").lower()
        flags.append("timeout" if "timed out" in err else "no-response")
    elif s >= 500:
        flags.append("server-error")
    elif resp.get("ms", 0) > SLOW_MS:
        flags.append("slow")
    low = body.lower()
    if any(sig in low for sig in LEAK_SIGNATURES) or LEAK_PATTERNS.search(low):
        flags.append("exception-leak")
    if ok and not probe.startswith("exposure:") and SENSITIVE_FIELD.search(body):
        flags.append("sensitive-field")
    if marker == TEMPLATE_MARKER:
        if "qc49" in body or "49mark" in body:
            flags.append("template-evaluated")
    elif marker == CRLF_MARKER:
        if "x-qc-injected" in h:
            flags.append("header-injection")
    elif marker == REDIRECT_MARKER:
        if s and 300 <= s < 400 and re.match(r"(https:)?//qc-redirect\.invalid",
                                             h.get("location", "")):
            flags.append("open-redirect")
    elif marker in XSS_MARKERS and marker in body:
        # Raw HTML only runs where a browser renders it as HTML.
        if "json" in ctype:
            notes.append("marker echoed inside a JSON response (escape it wherever it is rendered)")
        elif not ctype or any(t in ctype for t in ("html", "xml", "svg")):
            flags.append("reflected-marker")
        else:
            notes.append(f"marker echoed in a {ctype.split(';')[0]} response (not rendered as HTML)")
    if probe.startswith("authz:") and ok and ep.get("auth") != "public":
        flags.append("auth-not-enforced")
    if probe.startswith("cors:"):
        origin = h.get("access-control-allow-origin", "")
        credentials = h.get("access-control-allow-credentials", "").strip().lower() == "true"
        if origin == CORS_ORIGIN and credentials:
            flags.append("cors-reflects-origin")
        elif origin == CORS_ORIGIN:
            notes.append("any Origin is allowed, without credentials: fine for public data only")
        elif origin == "*" and ep.get("auth") == "required":
            notes.append("Access-Control-Allow-Origin: * on a route the spec protects")
    if invalid and ok:
        flags.append("accepted-invalid")
    return sorted(set(flags)), notes


def header_report(resp, authenticated):
    """Security headers on a normal response: which are missing, which have a
    value that does not do the job, what the server gives away, cookie flags."""
    h = resp.get("headers") or {}
    https = (resp.get("url") or "").startswith("https://")
    status = resp.get("status") or 0
    present = {name: h.get(name.lower()) for name in SECURITY_HEADERS}
    if not https and not present["Strict-Transport-Security"]:
        present["Strict-Transport-Security"] = "n/a (plain http: browsers ignore it)"
    issues = []

    def issue(key, text):
        issues.append({"key": key, "text": text})
    nosniff = h.get("x-content-type-options")
    if nosniff and nosniff.strip().lower() != "nosniff":
        issue("weak:X-Content-Type-Options", f"weak X-Content-Type-Options: {nosniff}")
    hsts = h.get("strict-transport-security")
    if https and hsts and re.search(r"max-age\s*=\s*0\b", hsts):
        issue("weak:Strict-Transport-Security", f"weak Strict-Transport-Security: {hsts}")
    cache = h.get("cache-control")
    if authenticated and 200 <= status < 300 and cache and not re.search(
            r"no-store|private|no-cache", cache, re.I):
        issue("weak:Cache-Control", f"weak Cache-Control on an authenticated response: {cache}")
    for name in DISCLOSURE_HEADERS:
        value = h.get(name.lower())
        if value and (name != "Server" or re.search(r"\d", value)):
            issue(f"discloses:{name}", f"discloses {name}: {value}")
    for cookie in resp.get("cookies") or []:
        name = cookie.split("=", 1)[0].strip()
        attrs = [a.strip().lower() for a in cookie.split(";")[1:]]
        lacks = [label for label, wanted in (("HttpOnly", "httponly"), ("Secure", "secure"),
                                             ("SameSite", "samesite"))
                 if not any(a.startswith(wanted) for a in attrs)
                 and (label != "Secure" or https)]
        if lacks:
            issue(f"cookie:{name}", f"cookie {name} lacks {', '.join(lacks)}")
    out = {"security_headers": present}
    if issues:
        out["header_issues"] = issues
    return out


def record(results, ep, probe, resp, marker=None, expect=None, invalid=None,
           sent=None, extra=None, add_flags=(), add_notes=(), withhold=None):
    """Append one result row. `withhold` replaces the body snippet when the
    body must not be stored at all."""
    flags, notes = flag(resp, probe, ep, marker, invalid)
    flags = sorted(set(flags) | set(add_flags))
    notes = notes + list(add_notes)
    accepted_flags = [f for f in flags
                      if any(accepted(r, ep, probe, f) for r in ACCEPT_RULES)]
    status = resp.get("status")
    row = {
        "path": ep["path"], "method": ep["method"], "auth": ep.get("auth"),
        "probe": probe, "marker": marker, "expected": expect,
        "url": clean(resp.get("url")), "status": status, "ms": resp.get("ms"),
        "error": clean(resp.get("error")) or None,
        "flags": [f for f in flags if f not in accepted_flags],
        "body_snippet": withhold if withhold is not None
        else clean(resp.get("body"), status)[:400],
    }
    if status and 300 <= status < 400:
        row["location"] = clean((resp.get("headers") or {}).get("location"))
    if accepted_flags:
        row["accepted_flags"] = accepted_flags
    if notes:
        row["notes"] = notes
    if sent is not None:
        row["request_body"] = clean(sent if isinstance(sent, str) else json.dumps(sent))[:600]
    if extra:
        row.update(extra)
    results.append(row)
    return row


# ── mode runners ────────────────────────────────────────────────────────────

def writable(ep, ctx):
    """Read routes always; POST/PUT/PATCH with --allow-writes; DELETE only
    with --allow-deletes."""
    if ep["method"] in SAFE_METHODS:
        return True
    return ctx["allow_deletes"] if ep["method"] == "DELETE" else ctx["allow_writes"]


def _object_fields(ep):
    """(schema, [(path, field schema, required)]) for a JSON object body."""
    s = ep.get("body_schema") or {}
    if s.get("type", "object" if "properties" in s else None) != "object":
        return None, []
    return s, body_fields(s)


def _label(path):
    return ".".join(path)


def required_query(ep, values):
    """Required query params with a plausible value, so a request is turned
    away by what the probe is about and not by validation."""
    return {p["name"]: values.get(p["name"], sample(p["schema"])) for p in ep["params"]
            if p["in"] == "query" and p.get("required") and p["name"]}


def baseline(ep, ctx, probe="baseline:valid"):
    """One normal request to a read route. Its status says whether the other
    probes on this route can reach the handler at all (see reach_gaps)."""
    if ep["method"] not in SAFE_METHODS or not ctx["caps"].take():
        return
    path = fill_path(ep["path"], ctx["values"], "1")
    r = do_request(ep["method"],
                   build_url(ctx["base"], path, required_query(ep, ctx["values"]) or None),
                   headers=ctx["headers"])
    record(ctx["results"], ep, probe, r,
           expect="2xx: shows that probes on this route reach its handler",
           extra=header_report(r, bool(ctx["token"])) if probe.startswith("headers") else None)


def _send_body(ep, base, path, headers, caps, results, probe, body, expect,
               invalid=None, marker=None, raw=None):
    if not caps.take():
        return False
    r = do_request(ep["method"], build_url(base, path), headers=headers,
                   body=None if raw is not None else body, raw=raw)
    record(results, ep, probe, r, marker=marker, expect=expect, invalid=invalid,
           sent=raw if raw is not None else body)
    return True


def run_negative(ep, ctx):
    base, headers, caps, results = ctx["base"], ctx["headers"], ctx["caps"], ctx["results"]
    baseline(ep, ctx)
    path = fill_path(ep["path"], {}, "0")  # templated ids get an obvious bad value
    # 1. A method the route does not define. Methods the spec does define on
    #    this path are real operations, not wrong ones, so they are left alone.
    for m in ("GET", "POST", "DELETE"):
        if m == ep["method"] or m in ep["siblings"]:
            continue
        if (m == "POST" and not ctx["allow_writes"]) or (m == "DELETE" and not ctx["allow_deletes"]):
            continue
        if not caps.take():
            return
        r = do_request(m, build_url(base, path), headers=headers)
        record(results, ep, f"negative:wrong-method:{m}", r, expect="405/404")
    safe = ep["method"] in SAFE_METHODS
    # 2. Wrong type in a templated id that the spec types as a number.
    if "{" in ep["path"] and safe and any(
            p["in"] == "path" and p["type"] in ("integer", "number") for p in ep["params"]):
        if caps.take():
            bad = fill_path(ep["path"], {}, "notanid")
            r = do_request(ep["method"], build_url(base, bad), headers=headers)
            record(results, ep, "negative:wrong-type-path", r, expect="400/404", invalid=True)
    good_path = fill_path(ep["path"], ctx["values"], "1")
    # 3. Missing *required* query params → send none. Optional-only endpoints
    #    legitimately return 200 here, so they are not probed.
    if safe and any(p["in"] == "query" and p.get("required") for p in ep["params"]):
        if caps.take():
            r = do_request(ep["method"], build_url(base, good_path), headers=headers)
            record(results, ep, "negative:missing-required-query", r, expect="400", invalid=True)
    # 4. Wrong type for typed query params only (a string param accepts anything).
    qp = {p["name"]: wrong_type(p["schema"]) for p in ep["params"]
          if p["in"] == "query" and p["name"] and p["type"] in ("integer", "number", "boolean")}
    if qp and safe and caps.take():
        r = do_request(ep["method"],
                       build_url(base, good_path, {**required_query(ep, ctx["values"]), **qp}),
                       headers=headers)
        record(results, ep, "negative:wrong-type-query", r, expect="400", invalid=True)
    if safe or not ep.get("has_body") or not writable(ep, ctx):
        return
    # 5. Bodies: malformed JSON, then schema-aware invalid variants.
    for payload in ('{"bad": }', "not json at all", "[]", "null"):
        if not _send_body(ep, base, good_path, headers, caps, results,
                          "negative:malformed-body", None, "400", invalid=True, raw=payload):
            return
    schema, fields = _object_fields(ep)
    if not schema:
        return
    full = sample(schema)
    if schema.get("required") and not _send_body(
            ep, base, good_path, headers, caps, results,
            "negative:body-empty-object", {}, "400", invalid=True):
        return
    for path_, _, required in fields:
        if required and not _send_body(
                ep, base, good_path, headers, caps, results,
                f"negative:body-missing:{_label(path_)}", without_field(full, path_),
                "400", invalid=True):
            return
    for path_, fs, _ in fields:
        if not _send_body(ep, base, good_path, headers, caps, results,
                          f"negative:body-wrong-type:{_label(path_)}",
                          with_field(full, path_, wrong_type(fs)), "400", invalid=True):
            return


def run_edge(ep, ctx):
    base, headers, caps, results = ctx["base"], ctx["headers"], ctx["caps"], ctx["results"]
    if not writable(ep, ctx):
        return
    baseline(ep, ctx)
    # Templated path ids: schema limits first, then generic edge values.
    if "{" in ep["path"]:
        # An endpoint list may not declare its path params: the {placeholders}
        # are the slots then, so a --value for one never pins the probe.
        slots = [p for p in ep["params"] if p["in"] == "path"] or [
            {"name": n, "schema": {}} for n in re.findall(r"\{([^}]+)\}", ep["path"])]
        for slot in slots:
            vals = list(boundaries(slot["schema"]))
            vals += [(str(v)[:12], v, violates(slot["schema"], v) or None) for v in
                     ["0", "-1", "999999999999", "abc", UNICODE[:8], OVERFLOW[:2000]]]
            for label, v, inv in vals:
                if not caps.take():
                    return
                p = fill_path(ep["path"], {**ctx["values"], slot["name"]: v}, v)
                r = do_request(ep["method"], build_url(base, p), headers=headers)
                record(results, ep, f"edge:path:{slot['name']}={label}", r,
                       expect="400/404" if inv else "400/404 (not 500)", invalid=inv)
    path2 = fill_path(ep["path"], ctx["values"], "1")
    needed = required_query(ep, ctx["values"])
    # Query param boundary values, one param at a time; the route's other
    # required params stay filled, or validation of *those* would answer.
    for qp in [p for p in ep["params"] if p["in"] == "query" and p["name"]]:
        pool = EDGE_NUMBERS if qp["type"] in ("integer", "number") else EDGE_STRINGS
        vals = boundaries(qp["schema"]) + [
            (str(v)[:12], v, violates(qp["schema"], v) or None) for v in pool]
        for label, v, inv in vals:
            if not caps.take():
                break
            r = do_request(ep["method"], build_url(base, path2, {**needed, qp["name"]: v}),
                           headers=headers)
            record(results, ep, f"edge:query:{qp['name']}={label}", r,
                   expect="400" if inv else "handled, no 500", invalid=inv)
    # Body fields at their limits, nested ones included (write routes only).
    schema, fields = _object_fields(ep)
    if not schema or ep["method"] in SAFE_METHODS:
        return
    full = sample(schema)
    for path_, fs, required in fields:
        vals = boundaries(fs)
        if required:
            vals.append(("null", None, True))
        kind = fs.get("type", "object" if "properties" in fs else "string")
        generic = {"integer": EDGE_NUMBERS[:4], "number": EDGE_NUMBERS[:4],
                   "string": ["", WHITESPACE, OVERFLOW, UNICODE]}.get(kind, [])
        vals += [(str(v)[:12] or "empty", v, violates(fs, v) or None) for v in generic]
        for label, v, inv in vals:
            if not _send_body(ep, base, path2, headers, caps, results,
                              f"edge:body:{_label(path_)}={label}", with_field(full, path_, v),
                              "400" if inv else "handled, no 500", invalid=inv):
                return


def run_fuzz(ep, ctx):
    base, headers, caps, results, rnd = (ctx["base"], ctx["headers"], ctx["caps"],
                                         ctx["results"], ctx["rnd"])
    if not writable(ep, ctx):
        return
    baseline(ep, ctx)
    qparams = [p for p in ep["params"] if p["in"] == "query" and p["name"]]
    schema, fields = _object_fields(ep)
    with_body = schema and ep["method"] not in SAFE_METHODS
    full = sample(schema) if with_body else None
    for _ in range(ctx["iterations"]):
        if not caps.take():
            break
        q = {p["name"]: _fuzz_value(rnd) for p in qparams}
        p2 = fill_path(ep["path"], {}, _fuzz_value(rnd)[:20]) if "{" in ep["path"] else ep["path"]
        body = None
        if with_body:
            body = full
            for path_, _, _ in rnd.sample(fields, k=rnd.randint(1, len(fields))) if fields else []:
                body = with_field(body, path_, rnd.choice([
                    _fuzz_value(rnd), None, rnd.randint(-(2**40), 2**40),
                    [_fuzz_value(rnd)], {"qc": _fuzz_value(rnd)}]))
        r = do_request(ep["method"], build_url(base, p2, q), headers=headers, body=body)
        record(results, ep, "fuzz:body" if with_body else "fuzz:query", r,
               expect="no 500, no crash", sent=body)


def auth_probes(ctx):
    """[(probe label, headers)] for requests a protected route must refuse."""
    name, fmt = ctx["auth_header"], ctx["fmt_auth"]
    probes = [("authz:no-token", {}),
              ("authz:invalid-token", {name: fmt("not.a.real.token")}),
              ("authz:forged-unsigned", {name: fmt(FORGED_UNSIGNED)})]
    probes += [(label, {name: fmt(token)}) for label, token in ctx["derived_tokens"]]
    if ctx["expired_token"]:
        probes.append(("authz:expired-token", {name: fmt(ctx["expired_token"])}))
    return probes


def looks_exposed(path, resp):
    """True when a 2xx body is what the internal file at `path` looks like."""
    status, body = resp.get("status"), resp.get("body") or ""
    if status is None or not 200 <= status < 300:
        return False
    if path in PLAIN_TEXT_EXPOSURES and (
            "html" in (resp.get("headers") or {}).get("content-type", "").lower()
            or body.lstrip().startswith("<")):
        return False
    return bool(re.search(dict(EXPOSURE_PATHS)[path], body))


def run_exposure(ctx):
    """Once per unscoped security run: internal paths nothing should serve.
    Sent without a token, since being public is what makes them a finding."""
    for path, _ in EXPOSURE_PATHS:
        if not ctx["caps"].take():
            return
        ep = {"path": path, "method": "GET", "auth": "n/a"}
        r = do_request("GET", build_url(ctx["base"], path))
        hit = looks_exposed(path, r)
        withheld = None
        if r["status"] is not None and 200 <= r["status"] < 300:
            withheld = (f"<withheld: {len(r['body'])} bytes, "
                        + ("matching what this file looks like>" if hit
                           else "not what this file looks like (a catch-all page?)>"))
        record(ctx["results"], ep, f"exposure:{path}", r, expect="404",
               add_flags=["exposed-internal"] if hit else [], withhold=withheld)


def run_security(ep, ctx):
    base, headers, caps, results = ctx["base"], ctx["headers"], ctx["caps"], ctx["results"]
    safe = ep["method"] in SAFE_METHODS
    if not writable(ep, ctx):
        return
    path = fill_path(ep["path"], ctx["values"], "1")
    # Required query params get a plausible value, so a request is turned away
    # by auth (or not) rather than by validation.
    needed = required_query(ep, ctx["values"])
    expect_auth = {"public": "2xx is fine (public by spec)"}.get(ep.get("auth"), "401/403")
    schema, fields = _object_fields(ep)
    full = sample(schema) if schema else ({} if ep.get("has_body") else None)
    # 0. A normal request: response headers, and whether the route is reached.
    baseline(ep, ctx, "headers:baseline")
    # 1. Authorization enforcement: no token, a junk one, an unsigned one, the
    #    user's own token with its signature broken, an expired one. On a write
    #    route the body is valid, so a 2xx means the write went through.
    for probe, hdrs in auth_probes(ctx):
        if not caps.take():
            return
        r = do_request(ep["method"], build_url(base, path, needed or None),
                       headers={**ctx["extra_headers"], **hdrs}, body=None if safe else full)
        record(results, ep, probe, r, expect=expect_auth, sent=None if safe else full)
    if safe:
        # 2. CORS: a page on another site asks for this route.
        if not caps.take():
            return
        r = do_request(ep["method"], build_url(base, path, needed or None),
                       headers={**headers, "Origin": CORS_ORIGIN})
        record(results, ep, "cors:foreign-origin", r,
               expect="no Access-Control-Allow-Origin for an unknown origin")
        # 3. Injection markers in query params: confirm rejection or escaping.
        markers = SQLI_MARKERS[:2] + XSS_MARKERS[:2] + PATH_MARKERS[:1] + [
            TEMPLATE_MARKER, CRLF_MARKER]
        for qp in [p for p in ep["params"] if p["in"] == "query" and p["name"]]:
            for marker in markers + ([REDIRECT_MARKER] if REDIRECT_PARAMS.match(qp["name"]) else []):
                if not caps.take():
                    return
                r = do_request(ep["method"], build_url(base, path, {**needed, qp["name"]: marker}),
                               headers=headers)
                record(results, ep, f"security:injection-marker:{qp['name']}", r,
                       marker=marker, expect="rejected or escaped, never 500, reflected or evaluated")
        # ... and in path params, where ids are concatenated into queries and
        # file names into paths.
        for pp in [p for p in ep["params"] if p["in"] == "path" and p["name"]]:
            for marker in (SQLI_MARKERS[0], XSS_MARKERS[0], PATH_MARKERS[0]):
                if not caps.take():
                    return
                target = fill_path(ep["path"], {**ctx["values"], pp["name"]: marker}, "1")
                r = do_request(ep["method"], build_url(base, target, needed or None),
                               headers=headers)
                record(results, ep, f"security:injection-marker:path.{pp['name']}", r,
                       marker=marker, expect="400/404, never 500 or reflected")
        return
    # ... and in string body fields of write routes.
    for path_, fs, _ in fields:
        if fs.get("type", "object" if "properties" in fs else "string") != "string":
            continue
        for marker in SQLI_MARKERS[:2] + XSS_MARKERS[:2] + PATH_MARKERS[:1] + [TEMPLATE_MARKER]:
            if not _send_body(ep, base, path, headers, caps, results,
                              f"security:injection-marker:body.{_label(path_)}",
                              with_field(full, path_, marker),
                              "rejected or escaped, never 500, reflected or evaluated",
                              marker=marker):
                return


def run_scope(ep, ctx):
    """The same request as user A, then as user B. Ids come only from --value
    (ids that belong to A), so a 2xx for B there is a real signal. Write
    routes get one request, as B, with an empty body."""
    values, caps = ctx["values"], ctx["caps"]
    names = re.findall(r"\{([^}]+)\}", ep["path"])
    query = [p for p in ep["params"] if p["in"] == "query" and p["name"]]
    required_q = [p["name"] for p in query if p.get("required")]
    # An optional query param the caller gave a value for is an id to test
    # (?userId=<A's id>), the classic way around a per-user filter.
    supplied_q = [p["name"] for p in query if not p.get("required") and p["name"] in values]
    forbidden = any(part in ep["path"] for part in ctx["forbid_b"])
    missing = [n for n in names + required_q if n not in values]
    if missing and not forbidden:
        if writable(ep, ctx) and (names or ep["method"] in SAFE_METHODS):
            ctx["skipped"].append({"method": ep["method"], "path": ep["path"], "needs": missing})
        return
    q = {**required_query(ep, values), **{n: values[n] for n in supplied_q}}
    url = build_url(ctx["base"], fill_path(ep["path"], values, "1"), q or None)

    def finish(row, new):
        for f in new:
            if any(accepted(r, ep, row["probe"], f) for r in ACCEPT_RULES):
                row.setdefault("accepted_flags", []).append(f)
            else:
                row["flags"] = sorted(set(row["flags"] + [f]))

    if ep["method"] not in SAFE_METHODS:
        if not (names or forbidden) or not writable(ep, ctx) or not caps.take():
            return
        body = {} if ep.get("has_body") else None
        b = do_request(ep["method"], url, headers=ctx["headers_b"], body=body)
        b_ok = b["status"] is not None and 200 <= b["status"] < 300
        row = record(ctx["results"], ep, "scope:b-writes", b, sent=body,
                     expect="B gets 403/404 on a record or route that is not theirs",
                     add_notes=["validation answered before any ownership check could: "
                                "inconclusive"] if b["status"] in (400, 422) else [])
        if b_ok:
            finish(row, ["privileged-access" if forbidden else "cross-user-write"])
        return
    if not caps.take():
        return
    a = do_request(ep["method"], url, headers=ctx["headers"])
    if not caps.take():
        return
    b = do_request(ep["method"], url, headers=ctx["headers_b"])
    a_ok = a["status"] is not None and 200 <= a["status"] < 300
    b_ok = b["status"] is not None and 200 <= b["status"] < 300
    same = a_ok and b_ok and a["body"] == b["body"]
    big = len((a["body"] or "").strip()) >= 16  # skip {"ok":true}-size bodies
    row = record(ctx["results"], ep, "scope:a-vs-b", b,
                 expect="B gets 403/404, or only B's own data",
                 extra={"status_a": a["status"], "len_a": len(a["body"] or ""),
                        "len_b": len(b["body"] or ""), "same_body": same})
    if forbidden and b_ok:
        finish(row, ["privileged-access"])
    elif names and a_ok and b_ok:
        finish(row, ["cross-user-access"])
    elif supplied_q and same and big:
        finish(row, ["cross-user-access"])
    elif not names and same and big and ep.get("auth") != "public":
        finish(row, ["same-data-both-users"])  # public data is the same for everyone
    if (names or supplied_q or forbidden) and not a_ok:
        # A could not read it either, so B being refused proves nothing.
        ctx["inconclusive"].append({
            "method": ep["method"], "path": ep["path"], "status_a": a["status"],
            "reason": "user A did not get a 2xx: check that the --value ids are A's"
                      + (" and that A is the user allowed on this route" if forbidden else "")})


def build_url(base, path, query=None):
    url = base.rstrip("/") + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    return url


def _rand_str(rnd, n):
    alph = "abcdefghijklmnopqrstuvwxyz0123456789-_./'\"<>%"
    return "".join(rnd.choice(alph) for _ in range(n))


def _fuzz_value(rnd):
    kind = rnd.randint(0, 6)
    if kind == 0:
        return _rand_str(rnd, rnd.randint(1, 64))
    if kind == 1:
        return str(rnd.randint(-(2**40), 2**40))
    if kind == 2:
        return rnd.choice(SQLI_MARKERS + XSS_MARKERS + PATH_MARKERS)
    if kind == 3:
        return UNICODE
    if kind == 4:
        return "A" * rnd.randint(1000, 8000)
    if kind == 5:
        return rnd.choice(["", " ", "null", "undefined", "NaN", "0", "-1"])
    return urllib.parse.quote(_rand_str(rnd, 20))


# ── coverage: what was not probed, and what was probed but never reached ────

def unprobed_reasons(ep, ctx):
    """Why (part of) an endpoint got no probes. Listed in meta.unprobed so a
    clean report cannot be read as full coverage."""
    reasons = []
    if ep["method"] == "DELETE" and not ctx["allow_deletes"]:
        reasons.append("DELETE route: needs --allow-deletes (throwaway database only)")
    elif ep["method"] not in SAFE_METHODS and not ctx["allow_writes"] and ep["method"] != "DELETE":
        reasons.append("write route: body and auth probes need --allow-writes "
                       "(throwaway database only)")
    elif ep["method"] not in SAFE_METHODS and ep.get("has_body") and not _object_fields(ep)[0]:
        reasons.append("the body is not a JSON object schema (form, multipart, array "
                       "or none given): body not probed")
    other = [p["name"] for p in ep.get("params", [])
             if p.get("in") in ("header", "cookie") and p.get("name")]
    if other:
        reasons.append("header/cookie parameters are filled when required but never "
                       "probed: " + ", ".join(other))
    return reasons


def reach_gaps(results, endpoints, authenticated):
    """Endpoints whose probes ran but were turned away before the handler, so
    their clean results say nothing about it. Read routes are judged by their
    baseline request; write routes by whether auth answered every probe."""
    by = {}
    for r in results:
        by.setdefault((r["method"], r["path"]), []).append(r)
    blocked = ("the token was rejected or lacks permission on this route" if authenticated
               else "no token: only the auth check answered")
    gaps = []
    for ep in endpoints:
        rows = by.get((ep["method"], ep["path"]), [])
        if ep["method"] in SAFE_METHODS:
            base = next((r for r in rows
                         if r["probe"] in ("baseline:valid", "headers:baseline")), None)
            status = base["status"] if base else None
            if status is None or 200 <= status < 300 or status >= 500:
                continue
            if status in (401, 403):
                reason = blocked
            elif 300 <= status < 400:
                reason = f"redirected to {base.get('location') or '?'} (a sign-in page?)"
            elif status == 404:
                reason = "404 on a normal request: pass a real id with --value"
            elif status == 429:
                reason = "rate limited: raise --delay-ms"
            else:
                reason = (f"{status} on a normal request: a param it needs may want a real "
                          "--value, and clean results may be validation only")
        else:
            seen = {r["status"] for r in rows
                    if not r["probe"].startswith(("authz:", "negative:wrong-method"))}
            if not seen:
                continue
            status = sorted(seen, key=str)[0]
            if seen <= {401, 403}:
                reason = blocked
            elif seen == {404}:
                reason = "404 on every probe: pass a real id with --value"
            elif all(s is not None and 300 <= s < 400 for s in seen):
                reason = "every probe was redirected (a sign-in page?)"
            else:
                continue
        gaps.append({"method": ep["method"], "path": ep["path"], "status": status,
                     "reason": reason})
    return gaps


def main():
    global TIMEOUT, SLOW_MS, ACCEPT_RULES, INSECURE, SCRUB
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="base URL, e.g. http://localhost:5040")
    ap.add_argument("--mode", required=True,
                    choices=["negative", "edge", "fuzz", "security", "scope"])
    ap.add_argument("--out", required=True, help="JSON results file to write")
    ap.add_argument("--openapi", "--swagger", dest="openapi",
                    help="OpenAPI URL or local file (default: try common paths)")
    ap.add_argument("--endpoints", help="JSON endpoint list instead of OpenAPI")
    ap.add_argument("--extra-endpoints",
                    help="JSON endpoint list added to the OpenAPI ones: routes that "
                         "exist in the code but not in the document")
    ap.add_argument("--token-env", default="QC_TOKEN",
                    help="env var holding a user-supplied token (default QC_TOKEN)")
    ap.add_argument("--token-env-b", default="QC_TOKEN_B",
                    help="env var with a second user's token, for --mode scope")
    ap.add_argument("--token-env-expired", default="QC_TOKEN_EXPIRED",
                    help="env var with an expired token of a real user, if you have "
                         "one: security mode checks that it is refused")
    ap.add_argument("--auth-header", default="Authorization",
                    help="header the token goes in (default Authorization)")
    ap.add_argument("--auth-scheme", default="Bearer",
                    help="token prefix; '' sends the raw token (API keys)")
    ap.add_argument("--value", action="append", default=[], metavar="NAME=VALUE",
                    help="real value for a path, query or required header param "
                         "(repeatable); /PATH:NAME=VALUE applies only to routes "
                         "containing /PATH. Scope mode treats these as user A's ids")
    ap.add_argument("--forbid-b", action="append", default=[], metavar="/PATH",
                    help="scope mode: routes containing /PATH are for user A only "
                         "(admin routes); a 2xx for user B is privileged-access")
    ap.add_argument("--only", help="substring filter on path")
    ap.add_argument("--allow-writes", action="store_true",
                    help="probe POST/PUT/PATCH routes (throwaway database only)")
    ap.add_argument("--allow-deletes", action="store_true",
                    help="probe DELETE routes (throwaway database only)")
    ap.add_argument("--max-requests", type=int, default=300)
    ap.add_argument("--iterations", type=int, default=25)
    ap.add_argument("--seed", type=int, default=1337)
    ap.add_argument("--timeout", type=float, default=8.0, help="seconds per request")
    ap.add_argument("--slow-ms", type=int, default=3000, help="flag answers slower than this")
    ap.add_argument("--delay-ms", type=int, default=0,
                    help="pause between requests, in ms (per process: parallel runs "
                         "each pause on their own). Use it on a shared DEV host")
    ap.add_argument("--accept", help="JSON file of accepted findings (see above)")
    ap.add_argument("--allow-host", action="append", default=[])
    ap.add_argument("--insecure", action="store_true",
                    help="do not verify the TLS certificate of an --allow-host "
                         "(loopback is never verified)")
    ap.add_argument("--fail-on-flags", action="store_true",
                    help="exit 1 when any result is flagged (for one-command gates)")
    ap.add_argument("--fail-on-gaps", action="store_true",
                    help="exit 3 when the run left gaps: request cap reached, "
                         "endpoints not reached, inconclusive scope checks, a "
                         "rejected token for user B, or nothing sent")
    args = ap.parse_args()
    TIMEOUT, SLOW_MS, INSECURE = args.timeout, args.slow_ms, args.insecure

    if args.delay_ms < 0:
        print("--delay-ms must be 0 or more", file=sys.stderr)
        sys.exit(2)
    if not host_allowed(args.base, set(args.allow_host)):
        print(f"REFUSED: {args.base} is not localhost and not in --allow-host. "
              "Probes only run against a service you started or a host you "
              "explicitly authorise.", file=sys.stderr)
        sys.exit(2)
    warnings = []
    if args.accept:
        try:
            ACCEPT_RULES = load_accept(args.accept)
        except ValueError as e:
            print(f"REFUSED: {e}", file=sys.stderr)
            sys.exit(2)
        warnings += accept_warnings(ACCEPT_RULES)

    def fmt_auth(token):
        return f"{args.auth_scheme} {token}".strip()

    def auth_headers(env):
        token = (os.environ.get(env) or "").strip()
        return {args.auth_header: fmt_auth(token)} if token else {}

    token = (os.environ.get(args.token_env) or "").strip()
    token_b = (os.environ.get(args.token_env_b) or "").strip()
    expired = (os.environ.get(args.token_env_expired) or "").strip()
    headers, headers_b = auth_headers(args.token_env), auth_headers(args.token_env_b)
    SCRUB = scrub_list([token, token_b, expired])
    warnings += transport_warnings(args.base, bool(token or token_b))
    if expired:
        jwt = jwt_parts(expired)
        if jwt and isinstance(jwt[1].get("exp"), (int, float)) and jwt[1]["exp"] > time.time():
            warnings.append(f"{args.token_env_expired} has not expired yet: "
                            "the expired-token probe was left out")
            expired = ""
    if args.mode == "scope" and not (headers and headers_b):
        print(f"scope mode needs two users' tokens: set {args.token_env} (user A) and "
              f"{args.token_env_b} (user B)", file=sys.stderr)
        sys.exit(2)
    values, routed = {}, []
    for kv in args.value:
        name, sep, val = kv.partition("=")
        if not sep or not name:
            print(f"--value expects [/PATH:]NAME=VALUE, got {kv!r}", file=sys.stderr)
            sys.exit(2)
        if name.startswith("/") and ":" in name:
            route, name = name.rsplit(":", 1)
            routed.append((route, name, val))
        else:
            values[name] = val

    endpoints = load_endpoints(args)
    if args.only:
        endpoints = [e for e in endpoints if args.only in e["path"]]
    if not endpoints:
        print("no endpoints resolved (no OpenAPI document or empty --only filter)",
              file=sys.stderr)
        sys.exit(1)

    ctx = {"base": args.base, "token": token, "headers": headers, "headers_b": headers_b,
           "caps": Caps(args.max_requests, args.delay_ms), "results": [],
           "allow_writes": args.allow_writes, "allow_deletes": args.allow_deletes,
           "iterations": args.iterations, "rnd": random.Random(args.seed),
           "auth_header": args.auth_header, "fmt_auth": fmt_auth,
           "derived_tokens": derived_tokens(token), "expired_token": expired,
           "forbid_b": args.forbid_b, "values": values, "extra_headers": {},
           "skipped": [], "inconclusive": []}
    runner = {"negative": run_negative, "edge": run_edge, "fuzz": run_fuzz,
              "security": run_security, "scope": run_scope}[args.mode]
    caps = ctx["caps"]
    unprobed = [{"method": ep["method"], "path": ep["path"], "reason": reason}
                for ep in endpoints for reason in unprobed_reasons(ep, ctx)]
    if args.mode == "security" and not args.only:
        run_exposure(ctx)
    for ep in endpoints:
        if caps.used >= caps.limit:
            break
        ctx["values"] = {**values, **{n: v for route, n, v in routed if route in ep["path"]}}
        # Required header params get a plain value so the request is not
        # refused for lacking them; the auth header stays ours.
        extra = {p["name"]: str(ctx["values"].get(p["name"], sample(p["schema"])))
                 for p in ep["params"]
                 if p.get("in") == "header" and p.get("required") and p.get("name")
                 and p["name"].lower() not in (args.auth_header.lower(), "content-type", "accept")}
        ctx["extra_headers"] = extra
        ctx["headers"], ctx["headers_b"] = {**extra, **headers}, {**extra, **headers_b}
        runner(ep, ctx)

    results = ctx["results"]
    flagged = [r for r in results if r["flags"]]
    not_reached = [] if args.mode == "scope" else reach_gaps(results, endpoints, bool(headers))
    guarded = [r for r in results if r["probe"] in ("baseline:valid", "headers:baseline")
               and r["auth"] != "public"]
    if headers and guarded and all(r["status"] == 401 for r in guarded):
        warnings.append(f"the token in {args.token_env} was rejected (401) on every protected "
                        "route probed: it may have expired, and these results only "
                        "test the auth check")
    # Scope mode: 401 means the token itself was refused (a user who is merely
    # not allowed gets 403 or 404). If that is all B ever got where A got in,
    # B's token is dead and the run says nothing about scope.
    b_rejected = False
    if args.mode == "scope":
        compared = [r for r in results if r["probe"] == "scope:a-vs-b" and r["auth"] != "public"
                    and r.get("status_a") is not None and 200 <= r["status_a"] < 300]
        b_rejected = bool(compared) and all(
            r["status"] == 401 or (r["status"] is not None and 300 <= r["status"] < 400)
            for r in compared)
        if b_rejected:
            warnings.append(f"the token in {args.token_env_b} was rejected (401 or a sign-in "
                            "redirect) on every protected route user A could read: it may have "
                            "expired, and this run says nothing about scope")
    cap_reached = caps.used >= caps.limit
    nothing_sent = not results
    out = {
        "meta": {
            "engine": VERSION, "base": args.base, "mode": args.mode, "generated": iso_now(),
            "endpoints": len(endpoints), "requests": caps.used,
            "max_requests": args.max_requests, "cap_reached": cap_reached,
            "only": args.only, "values": sorted(set(values) | {n for _, n, _ in routed}),
            "authenticated": bool(headers), "allow_writes": args.allow_writes,
            "allow_deletes": args.allow_deletes, "iterations": args.iterations,
            "seed": args.seed, "delay_ms": args.delay_ms, "flagged": len(flagged),
            "accepted": sum(1 for r in results if r.get("accepted_flags")),
            "auth_from_spec": sorted({e.get("auth", "unknown") for e in endpoints}),
            "skipped": ctx["skipped"], "unprobed": unprobed, "not_reached": not_reached,
            "inconclusive": ctx["inconclusive"], "warnings": warnings,
        },
        "results": results,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    print(f"{args.mode}: {caps.used} requests over {len(endpoints)} endpoints, "
          f"{len(flagged)} flagged → {args.out}"
          + (" (request cap reached: later endpoints were not probed)" if cap_reached else "")
          + (f"; {len(ctx['skipped'])} endpoints skipped, need --value"
             if ctx["skipped"] else "")
          + (" (nothing was sent: check --only and --value)" if nothing_sent else "")
          + (f"; {len(not_reached)} endpoints not reached" if not_reached else "")
          + (f"; {len(ctx['inconclusive'])} scope checks inconclusive"
             if ctx["inconclusive"] else ""))
    # Flags are heuristics for the caller to judge; only --fail-on-flags turns
    # them into an exit status, so a plain run never masquerades as a gate.
    if args.fail_on_flags and flagged:
        sys.exit(1)
    if args.fail_on_gaps and (cap_reached or not_reached or ctx["inconclusive"]
                              or b_rejected or nothing_sent):
        sys.exit(3)
    sys.exit(0)


if __name__ == "__main__":
    main()
