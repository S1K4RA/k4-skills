#!/usr/bin/env python3
"""A deliberately buggy local API for testing probe.py, summarize.py and serve.sh.

  python3 mock_api.py <port>

Tokens: "Bearer good" is user A, "Bearer other" is user B; JWT_A is user A as
a JWT (the engine derives tampered variants from a JWT), JWT_A_EXPIRED is the
same user with a past `exp`. Planted defects:
  GET  /api/items?page=<int>   spec says protected, serves anyone; 500 +
                               Python traceback on a non-integer page
  GET  /api/items/{id}         500 past the spec's maximum id (2^31-1)
  GET  /api/search?q=          public by spec (fine); reflects q into HTML
  GET  /api/lookup?code=       public; echoes code inside a JSON error (a note)
  GET  /api/secure             correct: 401 without a valid token
  POST /api/orders             500 + traceback when "name" is missing; accepts
                               qty above the schema's maximum of 100
  GET  /api/me/orders          same list for every user (not scoped)
  GET  /api/orders/{id}        order 7 is user A's, but user B can read it
  PATCH /api/orders/{id}       ... and user B can change it
  GET  /api/slow?wait=         hangs 2.5 s when wait=0
  GET  /api/redir              protected, correct: 302 to /login without a token
  GET  /api/lower              correct: all security headers, in lower case
  GET  /api/weak               X-Content-Type-Options: yes, X-Powered-By, a
                               cookie without HttpOnly/Secure/SameSite
  GET  /api/cors               reflects any Origin and allows credentials
  GET  /api/greet?name=        evaluates {{7*7}} in name (template injection)
  GET  /api/lang?lang=         copies lang into a response header unescaped
  GET  /api/go?next=           redirects wherever next says (open redirect)
  GET  /api/files/{name}       500 + traceback when name contains a quote
  GET  /api/tenant             correct: needs the X-Tenant header (400 without)
  GET  /api/jwt                accepts any unexpired JWT: signature and alg
                               are never checked
  GET  /api/noexp              accepts user A's expired JWT
  GET  /api/profile            returns the user's passwordHash
  GET  /api/whoami             correct, but echoes the caller's token
  GET  /api/reports?userId=    any user can read any userId's report
  GET  /api/admin/stats        any signed-in user gets the admin figures
  GET/DELETE /api/things/{id}  correct; every DELETE is recorded in /_log
  POST /api/notes              spec says protected, takes anyone; 500 +
                               traceback when meta.priority is not a number
  GET  /api/hidden             works, but is not in the OpenAPI document
  GET  /.env                   serves a secrets file
GET /_log lists the requests received (method, path, auth). OpenAPI 3 at
/openapi.json (routes relative to server url /api; $refs used for a parameter
and the order schema; global bearer security).
"""
import base64
import json
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


def _b64(obj):
    raw = json.dumps(obj, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


JWT_A = "%s.%s.c2lnbmF0dXJlLW9mLXVzZXItYQ" % (
    _b64({"alg": "HS256", "typ": "JWT"}), _b64({"sub": "a", "exp": 4102444800}))
JWT_A_EXPIRED = "%s.%s.c2lnbmF0dXJlLW9mLWV4cGlyZWQ" % (
    _b64({"alg": "HS256", "typ": "JWT"}), _b64({"sub": "a", "exp": 1000}))

PUBLIC = {"security": []}
SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "mock", "version": "1"},
    "servers": [{"url": "/api"}],
    "security": [{"bearer": []}],
    "components": {
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
        "parameters": {"Page": {"name": "page", "in": "query", "required": True,
                                "schema": {"type": "integer", "minimum": 1}}},
        "schemas": {
            "Order": {"type": "object", "required": ["name", "qty"], "properties": {
                "name": {"type": "string", "maxLength": 10},
                "qty": {"type": "integer", "minimum": 1, "maximum": 100}}},
            "Note": {"type": "object", "required": ["text"], "properties": {
                "text": {"type": "string"},
                "tag": {"type": ["string", "null"], "maxLength": 5},  # OpenAPI 3.1 nullable
                "meta": {"type": "object", "required": ["priority"], "properties": {
                    "priority": {"type": "integer", "minimum": 1, "maximum": 5}}}}},
        },
    },
    "paths": {
        "/items": {"get": {"parameters": [{"$ref": "#/components/parameters/Page"}]}},
        "/items/{id}": {
            "parameters": [{"name": "id", "in": "path", "required": True,
                            "schema": {"type": "integer", "maximum": 2147483647}}],
            "get": {}},
        "/search": {"get": {**PUBLIC, "parameters": [
            {"name": "q", "in": "query", "schema": {"type": "string"}}]}},
        "/lookup": {"get": {**PUBLIC, "parameters": [
            {"name": "code", "in": "query", "schema": {"type": "string", "enum": ["A", "B"]}}]}},
        "/secure": {"get": {}},
        "/orders": {"post": {"requestBody": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Order"}}}}}},
        "/me/orders": {"get": {}},
        "/orders/{id}": {
            "parameters": [{"name": "id", "in": "path", "required": True,
                            "schema": {"type": "integer"}}],
            "get": {},
            "patch": {"requestBody": {"content": {"application/json": {"schema": {
                "type": "object", "properties": {"note": {"type": "string"}}}}}}}},
        "/slow": {"get": {**PUBLIC, "parameters": [
            {"name": "wait", "in": "query", "schema": {"type": "integer"}}]}},
        "/redir": {"get": {}},
        "/lower": {"get": PUBLIC},
        "/weak": {"get": PUBLIC},
        "/cors": {"get": PUBLIC},
        "/greet": {"get": {**PUBLIC, "parameters": [
            {"name": "name", "in": "query", "schema": {"type": "string"}}]}},
        "/lang": {"get": {**PUBLIC, "parameters": [
            {"name": "lang", "in": "query", "schema": {"type": "string"}}]}},
        "/go": {"get": {**PUBLIC, "parameters": [
            {"name": "next", "in": "query", "schema": {"type": "string"}}]}},
        "/files/{name}": {"get": {**PUBLIC, "parameters": [
            {"name": "name", "in": "path", "required": True, "schema": {"type": "string"}}]}},
        "/tenant": {"get": {**PUBLIC, "parameters": [
            {"name": "X-Tenant", "in": "header", "required": True,
             "schema": {"type": "string"}}]}},
        "/jwt": {"get": {}},
        "/noexp": {"get": {}},
        "/profile": {"get": {}},
        "/whoami": {"get": {}},
        "/reports": {"get": {"parameters": [
            {"name": "userId", "in": "query", "schema": {"type": "string"}}]}},
        "/admin/stats": {"get": {}},
        "/things/{id}": {
            "parameters": [{"name": "id", "in": "path", "required": True,
                            "schema": {"type": "integer", "minimum": 1}}],
            "get": {}, "delete": {}},
        "/notes": {"post": {"requestBody": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Note"}}}}}},
        "/upload": {"post": {"requestBody": {"content": {"multipart/form-data": {
            "schema": {"type": "object", "properties": {
                "file": {"type": "string", "format": "binary"}}}}}}}},
    },
}
TRACE = "Traceback (most recent call last):\n  File \"app.py\", line 3\nKeyError"
SECURITY_HEADERS = {"strict-transport-security": "max-age=31536000",
                    "x-content-type-options": "nosniff", "x-frame-options": "DENY",
                    "content-security-policy": "default-src 'none'",
                    "cache-control": "no-store"}
LOG = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, body, ctype="application/json", headers=None):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def token(self):
        return (self.headers.get("Authorization") or "").replace("Bearer ", "", 1)

    def user(self):
        return {"good": "a", "other": "b", JWT_A: "a"}.get(self.token())

    def unexpired_jwt(self):
        """The planted defect of /api/jwt: any JWT whose exp lies ahead."""
        parts = self.token().split(".")
        if len(parts) != 3:
            return False
        try:
            payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
            return payload.get("exp", 0) > time.time()
        except (ValueError, AttributeError):
            return False

    def note(self):
        if self.path != "/_log":
            LOG.append({"method": self.command, "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "api_key": self.headers.get("X-Api-Key")})

    def do_GET(self):
        self.note()
        u = urlparse(self.path)
        q = parse_qs(u.query, keep_blank_values=True)
        if u.path == "/_log":
            return self.send(200, json.dumps(LOG))
        if u.path == "/openapi.json":
            return self.send(200, json.dumps(SPEC))
        if u.path == "/login":
            return self.send(200, "<html>sign in</html>", "text/html")
        if u.path == "/.env":
            return self.send(200, "DB_PASSWORD=hunter2\nAPI_KEY=abc123\n", "text/plain")
        if u.path == "/api/items":
            if "page" not in q:
                return self.send(400, '{"error":"page is required"}')
            try:
                int(q["page"][0])
            except ValueError:
                return self.send(500, TRACE, "text/plain")
            return self.send(200, "[]")
        if u.path.startswith("/api/items/"):
            raw = u.path.rsplit("/", 1)[1]
            if not raw.isdigit():
                return self.send(404, '{"error":"not found"}')
            if int(raw) > 2**31 - 1:
                return self.send(500, '{"error":"overflow"}')
            return self.send(200, '{"id":%s}' % raw)
        if u.path == "/api/search":
            return self.send(200, "<p>results for %s</p>" % q.get("q", [""])[0], "text/html")
        if u.path == "/api/lookup":
            code = q.get("code", [""])[0]
            if code in ("A", "B"):
                return self.send(200, '{"code":"%s"}' % code)
            return self.send(400, json.dumps({"error": "unknown code " + code}))
        if u.path == "/api/slow":
            if q.get("wait", [""])[0] == "0":
                time.sleep(2.5)
            return self.send(200, "{}")
        if u.path == "/api/lower":
            return self.send(200, "{}", headers=SECURITY_HEADERS)
        if u.path == "/api/weak":
            return self.send(200, "{}", headers={
                "X-Content-Type-Options": "yes", "X-Powered-By": "Express",
                "Set-Cookie": "sid=abc123; Path=/"})
        if u.path == "/api/cors":
            return self.send(200, "{}", headers={
                "Access-Control-Allow-Origin": self.headers.get("Origin") or "*",
                "Access-Control-Allow-Credentials": "true"})
        if u.path == "/api/greet":
            name = q.get("name", [""])[0].replace("{{7*7}}", "49")
            return self.send(200, "hello " + name, "text/plain")
        if u.path == "/api/lang":
            return self.send(200, "{}", headers={"Content-Language": q.get("lang", ["en"])[0]})
        if u.path == "/api/go":
            if q.get("next"):
                return self.send(302, "", headers={"Location": q["next"][0]})
            return self.send(200, "{}")
        if u.path.startswith("/api/files/"):
            if "'" in unquote(u.path):
                return self.send(500, TRACE, "text/plain")
            return self.send(200, '{"file":"ok"}')
        if u.path == "/api/tenant":
            if not self.headers.get("X-Tenant"):
                return self.send(400, '{"error":"X-Tenant header is required"}')
            return self.send(200, '{"tenant":"ok"}')
        if u.path == "/api/hidden":
            return self.send(200, '{"hidden":true}')
        if u.path == "/api/jwt":
            if self.user() or self.unexpired_jwt():
                return self.send(200, '{"ok":true}')
            return self.send(401, '{"error":"unauthorized"}')
        if u.path == "/api/noexp":
            if self.user() or self.token() == JWT_A_EXPIRED:
                return self.send(200, '{"ok":true}')
            return self.send(401, '{"error":"unauthorized"}')
        if u.path == "/api/redir" and not self.user():
            return self.send(302, "", headers={"Location": "/login"})
        if not self.user():
            return self.send(401, '{"error":"unauthorized"}')
        if u.path in ("/api/secure", "/api/redir"):
            return self.send(200, '{"ok":true}')
        if u.path == "/api/profile":
            return self.send(200, json.dumps({
                "id": 1, "email": "a@example.com",
                "passwordHash": "$2b$10$abcdefghijklmnopqrstuv"}))
        if u.path == "/api/whoami":
            return self.send(200, json.dumps({"user": self.user(), "token": self.token()}))
        if u.path == "/api/reports":
            uid = q.get("userId", [self.user()])[0]
            return self.send(200, json.dumps([{"user": uid, "total": 12345, "period": "Q1"}]))
        if u.path == "/api/admin/stats":
            return self.send(200, '{"users":2,"revenue":99999}')
        if u.path == "/api/me/orders":
            return self.send(200, '[{"id":7,"owner":"a"}]')
        if u.path.startswith("/api/things/"):
            return self.send(200, '{"thing":"%s"}' % self.user())
        if u.path.startswith("/api/orders/"):
            raw = u.path.rsplit("/", 1)[1]
            if raw == "7":
                return self.send(200, '{"id":7,"owner":"a"}')
            return self.send(404, '{"error":"not found"}')
        return self.send(404, '{"error":"not found"}')

    def json_body(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            return json.loads(raw)
        except ValueError:
            return ValueError

    def do_POST(self):
        self.note()
        u = urlparse(self.path)
        if u.path == "/api/notes":
            return self.post_note()
        if u.path != "/api/orders":
            return self.send(405, '{"error":"method not allowed"}')
        if not self.user():
            return self.send(401, '{"error":"unauthorized"}')
        body = self.json_body()
        if body is ValueError:
            return self.send(400, '{"error":"malformed json"}')
        if not isinstance(body, dict):
            return self.send(400, '{"error":"object expected"}')
        name = body["name"] if "name" in body else None
        if name is None:
            return self.send(500, TRACE, "text/plain")
        if not isinstance(name, str) or len(name) > 10:
            return self.send(400, '{"error":"bad name"}')
        qty = body.get("qty")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            return self.send(400, '{"error":"bad qty"}')
        return self.send(201, '{"id":8}')

    def post_note(self):
        body = self.json_body()
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return self.send(400, '{"error":"text is required"}')
        meta = body.get("meta", {})
        if not isinstance(meta, dict):
            return self.send(400, '{"error":"bad meta"}')
        if "priority" in meta and not isinstance(meta["priority"], int):
            return self.send(500, TRACE, "text/plain")
        return self.send(201, '{"id":1}')

    def do_PATCH(self):
        self.note()
        u = urlparse(self.path)
        if not u.path.startswith("/api/orders/"):
            return self.send(405, '{"error":"method not allowed"}')
        if not self.user():
            return self.send(401, '{"error":"unauthorized"}')
        if u.path.rsplit("/", 1)[1] != "7" or not isinstance(self.json_body(), dict):
            return self.send(404, '{"error":"not found"}')
        return self.send(200, '{"id":7,"patched":true}')

    def do_DELETE(self):
        self.note()
        if not urlparse(self.path).path.startswith("/api/things/"):
            return self.send(405, '{"error":"method not allowed"}')
        if not self.user():
            return self.send(401, '{"error":"unauthorized"}')
        return self.send(204, "")


class Server(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer.server_bind also calls socket.getfqdn(host). On GitHub's macOS runners that
        # reverse lookup of 127.0.0.1 takes many seconds, so the mock answered too late for the
        # tests that wait for it. Bind only; the name is never used.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        pass  # clients that time out on /api/slow hang up mid-response; that's the point


if __name__ == "__main__":
    Server(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
