#!/usr/bin/env python3
"""End-to-end checks for probe.py, summarize.py and serve.sh against
tests/mock_api.py.

  python3 -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "qc", "scripts")
PROBE = os.path.join(SCRIPTS, "probe.py")
SUMMARIZE = os.path.join(SCRIPTS, "summarize.py")
SERVE = os.path.join(SCRIPTS, "serve.sh")
MOCK = os.path.join(ROOT, "tests", "mock_api.py")
CLEAN_ENV = {k: v for k, v in os.environ.items()
             if k not in ("QC_TOKEN", "QC_TOKEN_B", "QC_TOKEN_EXPIRED", "QC_STATE_DIR")}
TWO_USERS = {"QC_TOKEN": "good", "QC_TOKEN_B": "other"}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOCK_API = load_module("qc_mock_api", MOCK)
JWT_A, JWT_A_EXPIRED = MOCK_API.JWT_A, MOCK_API.JWT_A_EXPIRED


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(url, timeout=60):
    # Generous: `python -m http.server` does a reverse DNS lookup at start that is slow on some
    # CI runners. It returns as soon as the server answers, so a fast machine does not wait.
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"{url} never came up")


class ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.server = subprocess.Popen([sys.executable, MOCK, str(cls.port)])
        wait_up(cls.base + "/openapi.json")
        cls.tmp = tempfile.mkdtemp()
        cls.runs = 0

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait()

    def probe(self, mode, *extra, env=None):
        ProbeTest.runs += 1
        out = os.path.join(self.tmp, f"{mode}-{self.runs}.json")
        p = subprocess.run([sys.executable, PROBE, "--base", self.base, "--mode", mode,
                            "--out", out, *extra], capture_output=True, text=True,
                           env={**CLEAN_ENV, **(env or {})})
        data = None
        if os.path.exists(out) and p.returncode != 2:
            with open(out) as f:
                data = json.load(f)
        return p, data, out

    def rows(self, data, path, probe=""):
        return [r for r in data["results"] if r["path"] == path and r["probe"].startswith(probe)]

    def flagged(self, data, path, flag, probe=""):
        return [r for r in self.rows(data, path, probe) if flag in r["flags"]]

    # discovery and spec use

    def test_resolves_refs_server_prefix_and_auth(self):
        _, data, _ = self.probe("security")
        items = self.rows(data, "/api/items", "authz:no-token")
        self.assertEqual(items[0]["auth"], "required")
        self.assertIn("page=1", items[0]["url"])  # required param sent, so auth decides
        self.assertEqual(self.rows(data, "/api/search")[0]["auth"], "public")

    def test_swagger2_file_with_base_path(self):
        spec = {"swagger": "2.0", "basePath": "/api", "paths": {
            "/items": {"get": {"parameters": [
                {"name": "page", "in": "query", "required": True, "type": "integer"}]}}}}
        f = os.path.join(self.tmp, "swagger2.json")
        with open(f, "w") as fh:
            json.dump(spec, fh)
        _, data, _ = self.probe("negative", "--openapi", f)
        self.assertTrue(self.flagged(data, "/api/items", "exception-leak"))

    # negative

    def test_negative_flags_traceback_on_wrong_type(self):
        _, data, _ = self.probe("negative")
        self.assertTrue(self.flagged(data, "/api/items", "server-error", "negative:wrong-type-query"))
        self.assertTrue(self.flagged(data, "/api/items", "exception-leak"))

    def test_negative_wrong_type_path_id_and_replay_url(self):
        _, data, _ = self.probe("negative")
        hits = self.rows(data, "/api/items/{id}", "negative:wrong-type-path")
        self.assertEqual(hits[0]["status"], 404)
        self.assertEqual(hits[0]["flags"], [])
        self.assertTrue(all(r["url"].startswith(self.base) for r in data["results"]))

    def test_negative_body_probes_need_writes_and_find_missing_field(self):
        _, ro, _ = self.probe("negative", env={"QC_TOKEN": "good"})
        self.assertFalse(self.rows(ro, "/api/orders", "negative:body"))
        _, data, _ = self.probe("negative", "--allow-writes", env={"QC_TOKEN": "good"})
        missing = self.flagged(data, "/api/orders", "server-error", "negative:body-missing:name")
        self.assertTrue(missing)
        self.assertIn('"qty"', missing[0]["request_body"])
        wrong = self.rows(data, "/api/orders", "negative:body-wrong-type:qty")
        self.assertEqual((wrong[0]["status"], wrong[0]["flags"]), (400, []))

    # edge

    def test_edge_uses_schema_limits(self):
        _, data, _ = self.probe("edge", "--only", "/api/items/")
        over = self.rows(data, "/api/items/{id}", "edge:path:id=max+1")
        self.assertIn("server-error", over[0]["flags"])
        last = self.rows(data, "/api/items/{id}", "edge:path:id=max=")
        self.assertEqual(last[0]["status"], 200)

    def test_edge_body_over_maximum_is_accepted_invalid(self):
        _, data, _ = self.probe("edge", "--allow-writes", "--only", "/api/orders",
                                env={"QC_TOKEN": "good"})
        self.assertTrue(self.flagged(data, "/api/orders", "accepted-invalid", "edge:body:qty=max+1"))
        self.assertFalse(self.flagged(data, "/api/orders", "accepted-invalid", "edge:body:name=maxLength+1"))

    def test_edge_query_enum_outside_is_rejected_cleanly(self):
        _, data, _ = self.probe("edge", "--only", "/api/lookup")
        r = self.rows(data, "/api/lookup", "edge:query:code=not-in-enum")[0]
        self.assertEqual((r["status"], r["flags"]), (400, []))

    # fuzz

    def test_fuzz_is_capped_and_seeded(self):
        _, a, _ = self.probe("fuzz", "--max-requests", "20", "--seed", "7")
        self.assertEqual(a["meta"]["requests"], 20)
        self.assertTrue(a["meta"]["cap_reached"])
        _, b, _ = self.probe("fuzz", "--max-requests", "20", "--seed", "7")
        self.assertEqual([r["url"] for r in a["results"]], [r["url"] for r in b["results"]])

    def test_fuzz_bodies_record_what_was_sent(self):
        _, data, _ = self.probe("fuzz", "--allow-writes", "--only", "/api/orders",
                                "--iterations", "5", env={"QC_TOKEN": "good"})
        rows = self.rows(data, "/api/orders", "fuzz:body")
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(r["request_body"] for r in rows))

    # security

    def test_security_auth_follows_spec(self):
        _, data, _ = self.probe("security")
        self.assertTrue(self.flagged(data, "/api/items", "auth-not-enforced"))
        self.assertFalse(self.flagged(data, "/api/search", "auth-not-enforced"))
        self.assertFalse(self.flagged(data, "/api/secure", "auth-not-enforced"))

    def test_security_reflection_html_flagged_json_noted(self):
        _, data, _ = self.probe("security")
        self.assertTrue(self.flagged(data, "/api/search", "reflected-marker"))
        lookup = self.rows(data, "/api/lookup", "security:injection-marker")
        self.assertFalse(any("reflected-marker" in r["flags"] for r in lookup))
        self.assertTrue(any(r.get("notes") for r in lookup))

    def test_token_from_env(self):
        _, data, _ = self.probe("security", "--only", "/api/secure", env={"QC_TOKEN": "good"})
        self.assertTrue(data["meta"]["authenticated"])
        self.assertEqual(self.rows(data, "/api/secure", "headers:baseline")[0]["status"], 200)

    # scope

    def test_scope_needs_two_tokens(self):
        p, _, _ = self.probe("scope", env={"QC_TOKEN": "good"})
        self.assertEqual(p.returncode, 2)

    def test_scope_finds_cross_user_access_and_unscoped_list(self):
        _, data, _ = self.probe("scope", "--value", "id=7",
                                env={"QC_TOKEN": "good", "QC_TOKEN_B": "other"})
        self.assertTrue(self.flagged(data, "/api/orders/{id}", "cross-user-access"))
        self.assertTrue(self.flagged(data, "/api/me/orders", "same-data-both-users"))
        self.assertFalse(self.rows(data, "/api/secure")[0]["flags"])  # {"ok":true} is too small to judge
        needs = [s for s in data["meta"]["skipped"] if s["path"] == "/api/items"]
        self.assertEqual(needs[0]["needs"], ["page"])

    # flags: hangs, slowness, gates, accept rules, delay

    def test_timeout_and_slow_flags(self):
        _, data, _ = self.probe("edge", "--only", "/api/slow", "--timeout", "1",
                                "--max-requests", "3")
        self.assertTrue(self.flagged(data, "/api/slow", "timeout"))
        _, data, _ = self.probe("edge", "--only", "/api/slow", "--slow-ms", "1000",
                                "--max-requests", "3")
        self.assertTrue(self.flagged(data, "/api/slow", "slow"))

    def test_fail_on_flags_exit_code(self):
        p, _, _ = self.probe("negative", "--fail-on-flags")
        self.assertEqual(p.returncode, 1)

    def test_accept_rules_silence_flags(self):
        rules = os.path.join(self.tmp, "accept.json")
        with open(rules, "w") as f:
            json.dump([{"flag": "auth-not-enforced", "path": "/api/items", "reason": "x"}], f)
        _, data, _ = self.probe("security", "--only", "/api/items", "--accept", rules)
        rows = self.rows(data, "/api/items", "authz:")
        self.assertTrue(rows and all("auth-not-enforced" in r.get("accepted_flags", []) for r in rows))
        self.assertFalse(self.flagged(data, "/api/items", "auth-not-enforced"))

    def test_delay_spaces_requests(self):
        t0 = time.time()
        _, data, _ = self.probe("security", "--only", "/api/secure", "--max-requests", "4",
                                "--delay-ms", "150")
        self.assertEqual(data["meta"]["requests"], 4)
        self.assertEqual(data["meta"]["delay_ms"], 150)
        self.assertGreaterEqual(time.time() - t0, 0.3)

    def test_negative_delay_refused(self):
        p = subprocess.run([sys.executable, PROBE, "--base", "http://127.0.0.1:1",
                            "--mode", "negative", "--delay-ms", "-5",
                            "--out", os.path.join(self.tmp, "x.json")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--delay-ms", p.stderr)

    def test_refuses_remote_host(self):
        p = subprocess.run([sys.executable, PROBE, "--base", "http://example.com",
                            "--mode", "negative", "--out", os.path.join(self.tmp, "x.json")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("REFUSED", p.stderr)

    # summarize

    def summarize(self, *args):
        return subprocess.run([sys.executable, SUMMARIZE, *args], capture_output=True, text=True)

    def test_summary_groups_findings_and_headers(self):
        _, _, out = self.probe("security")
        s = self.summarize(out)
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("`auth-not-enforced` — `GET /api/items` — authz:no-token", s.stdout)
        self.assertIn("## Missing security headers", s.stdout)
        self.assertIn("replay: `GET http://127.0.0.1", s.stdout)

    def test_summary_baseline_diff_and_gate(self):
        _, data, before = self.probe("negative")
        # The baseline pretends /api/items' leak didn't exist yet.
        data["results"] = [r for r in data["results"] if r["path"] != "/api/items"]
        with open(before, "w") as f:
            json.dump(data, f)
        _, _, after = self.probe("negative")
        s = self.summarize(after, "--baseline", before, "--fail-on-new")
        self.assertEqual(s.returncode, 1)
        new = s.stdout.split("**New**")[1].split("**Fixed**")[0]
        self.assertIn("/api/items", new)
        self.assertEqual(self.summarize(after, "--baseline", after, "--fail-on-new").returncode, 0)

    def test_summary_accept_missing_header(self):
        _, _, out = self.probe("security", "--only", "/api/secure")
        rules = os.path.join(self.tmp, "hdr.json")
        with open(rules, "w") as f:
            json.dump([{"flag": "missing-header:" + h} for h in (
                "Strict-Transport-Security", "X-Content-Type-Options", "X-Frame-Options",
                "Content-Security-Policy", "Cache-Control")], f)
        self.assertNotIn("Missing security headers", self.summarize(out, "--accept", rules).stdout)

    def json_file(self, name, obj):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            json.dump(obj, f)
        return path

    # redirects and response headers

    def test_redirect_is_recorded_not_followed(self):
        _, data, _ = self.probe("security", "--only", "/api/redir")
        row = self.rows(data, "/api/redir", "authz:no-token")[0]
        self.assertEqual((row["status"], row["location"]), (302, "/login"))
        self.assertFalse(self.flagged(data, "/api/redir", "auth-not-enforced"))

    def test_security_headers_match_in_any_case(self):
        _, _, out = self.probe("security", "--only", "/api/lower")
        self.assertNotIn("Missing security headers", self.summarize(out).stdout)

    def test_hsts_is_not_demanded_over_plain_http(self):
        _, _, out = self.probe("security", "--only", "/api/secure")
        missing = self.summarize(out).stdout.split("## Missing security headers")[1]
        self.assertIn("X-Content-Type-Options", missing)
        self.assertNotIn("Strict-Transport-Security", missing)

    def test_header_issues_weak_value_disclosure_and_cookie(self):
        _, _, out = self.probe("security", "--only", "/api/weak")
        issues = self.summarize(out).stdout.split("## Header issues")[1]
        self.assertIn("X-Content-Type-Options: yes", issues)
        self.assertIn("X-Powered-By", issues)
        self.assertIn("cookie sid lacks HttpOnly", issues)

    # coverage that is honest about what it did not test

    def test_unprobed_routes_are_listed_with_the_reason(self):
        _, data, out = self.probe("negative")
        reasons = {(u["method"], u["path"]): u["reason"] for u in data["meta"]["unprobed"]}
        self.assertIn("--allow-writes", reasons[("POST", "/api/orders")])
        self.assertIn("--allow-deletes", reasons[("DELETE", "/api/things/{id}")])
        self.assertIn("## Not probed", self.summarize(out).stdout)

    def test_non_json_body_is_listed_as_unprobed(self):
        _, data, _ = self.probe("negative", "--allow-writes", "--only", "/api/upload")
        self.assertIn("JSON", data["meta"]["unprobed"][0]["reason"])

    def test_endpoint_behind_auth_is_reported_as_not_reached(self):
        _, data, out = self.probe("edge", "--only", "/api/orders/")
        gaps = [g for g in data["meta"]["not_reached"]
                if (g["method"], g["path"]) == ("GET", "/api/orders/{id}")]
        self.assertEqual(gaps[0]["status"], 401)
        self.assertIn("## Not reached", self.summarize(out).stdout)

    def test_placeholder_id_is_reported_as_not_reached(self):
        _, data, _ = self.probe("edge", "--only", "/api/orders/", env={"QC_TOKEN": "good"})
        gap = [g for g in data["meta"]["not_reached"] if g["method"] == "GET"][0]
        self.assertEqual(gap["status"], 404)
        self.assertIn("--value", gap["reason"])

    def test_reached_endpoint_is_not_reported(self):
        _, data, _ = self.probe("edge", "--only", "/api/orders/", "--value", "id=7",
                                env={"QC_TOKEN": "good"})
        self.assertFalse([g for g in data["meta"]["not_reached"] if g["method"] == "GET"])

    def test_fail_on_gaps_exit_code(self):
        p, _, _ = self.probe("edge", "--only", "/api/orders/", "--fail-on-gaps")
        self.assertEqual(p.returncode, 3)
        p, _, _ = self.probe("edge", "--only", "/api/secure", "--fail-on-gaps",
                             env={"QC_TOKEN": "good"})
        self.assertEqual(p.returncode, 0)

    def test_rejected_token_is_called_out(self):
        _, data, out = self.probe("edge", "--only", "/api/secure", env={"QC_TOKEN": "stale"})
        self.assertTrue(any("token" in w for w in data["meta"]["warnings"]))
        self.assertIn("rejected", self.summarize(out).stdout.split("## Flags")[0])

    def test_required_header_param_is_filled(self):
        _, data, _ = self.probe("edge", "--only", "/api/tenant")
        self.assertEqual(self.rows(data, "/api/tenant", "baseline:valid")[0]["status"], 200)

    def test_meta_records_the_scope_of_the_run(self):
        _, data, _ = self.probe("negative", "--only", "/api/items", "--value", "id=7")
        self.assertEqual((data["meta"]["only"], data["meta"]["values"]), ("/api/items", ["id"]))

    # accept rules

    def test_accept_rule_with_unknown_key_is_refused(self):
        rules = self.json_file("typo.json", [{"flag": "auth-not-enforced", "pth": "/api/health"}])
        p, _, _ = self.probe("security", "--only", "/api/items", "--accept", rules)
        self.assertEqual(p.returncode, 2)
        self.assertIn("pth", p.stderr)

    def test_summary_lists_unused_accept_rules(self):
        rules = self.json_file("stale.json", [
            {"flag": "server-error", "path": "/api/nowhere", "reason": "gone"}])
        _, _, out = self.probe("security", "--only", "/api/secure")
        unused = self.summarize(out, "--accept", rules).stdout.split("## Unused accept rules")[1]
        self.assertIn("/api/nowhere", unused)

    # tokens

    def test_unsigned_token_with_a_future_expiry_is_tried(self):
        _, data, _ = self.probe("security", "--only", "/api/jwt")
        self.assertTrue(self.flagged(data, "/api/jwt", "auth-not-enforced", "authz:forged-unsigned"))

    def test_tampered_variants_of_the_users_jwt(self):
        _, data, _ = self.probe("security", "--only", "/api/jwt", env={"QC_TOKEN": JWT_A})
        for probe in ("authz:tampered-signature", "authz:unsigned-real-claims"):
            self.assertTrue(self.flagged(data, "/api/jwt", "auth-not-enforced", probe), probe)
        _, data, _ = self.probe("security", "--only", "/api/secure", env={"QC_TOKEN": JWT_A})
        self.assertEqual(len(self.rows(data, "/api/secure", "authz:tampered-signature")), 1)
        self.assertFalse(self.flagged(data, "/api/secure", "auth-not-enforced"))

    def test_no_tampered_probes_for_an_opaque_token(self):
        _, data, _ = self.probe("security", "--only", "/api/secure", env={"QC_TOKEN": "good"})
        self.assertFalse(self.rows(data, "/api/secure", "authz:tampered"))
        self.assertFalse(self.rows(data, "/api/secure", "authz:unsigned-real-claims"))

    def test_expired_token_probe(self):
        env = {"QC_TOKEN_EXPIRED": JWT_A_EXPIRED}
        _, data, _ = self.probe("security", "--only", "/api/noexp", env=env)
        self.assertTrue(self.flagged(data, "/api/noexp", "auth-not-enforced", "authz:expired-token"))
        _, data, _ = self.probe("security", "--only", "/api/secure", env=env)
        row = self.rows(data, "/api/secure", "authz:expired-token")[0]
        self.assertEqual((row["status"], row["flags"]), (401, []))

    def test_auth_probes_cover_write_routes_only_with_allow_writes(self):
        _, ro, _ = self.probe("security", "--only", "/api/notes")
        self.assertFalse(self.rows(ro, "/api/notes", "authz:"))
        _, data, _ = self.probe("security", "--allow-writes", "--only", "/api/notes")
        self.assertTrue(self.flagged(data, "/api/notes", "auth-not-enforced", "authz:no-token"))
        _, data, _ = self.probe("security", "--allow-writes", "--only", "/api/orders")
        row = [r for r in self.rows(data, "/api/orders", "authz:no-token")][0]
        self.assertEqual((row["method"], row["status"], row["flags"]), ("POST", 401, []))

    def test_token_never_lands_in_the_results(self):
        _, data, _ = self.probe("security", "--only", "/api/whoami", env={"QC_TOKEN": JWT_A})
        self.assertEqual(self.rows(data, "/api/whoami", "headers:baseline")[0]["status"], 200)
        text = json.dumps(data)
        self.assertNotIn(JWT_A, text)
        self.assertNotIn(JWT_A.split(".")[1], text)

    # scope between users

    def test_scope_with_an_id_user_a_cannot_read_is_inconclusive(self):
        _, data, out = self.probe("scope", "--only", "/api/orders/", "--value", "id=8",
                                  env=TWO_USERS)
        self.assertEqual(data["meta"]["inconclusive"][0]["path"], "/api/orders/{id}")
        self.assertIn("## Inconclusive", self.summarize(out).stdout)

    def test_scope_value_can_be_limited_to_one_route(self):
        _, data, _ = self.probe("scope", "--value", "/api/orders/:id=7", env=TWO_USERS)
        self.assertTrue(self.flagged(data, "/api/orders/{id}", "cross-user-access"))
        self.assertFalse(self.rows(data, "/api/items/{id}"))
        self.assertIn("/api/items/{id}", [s["path"] for s in data["meta"]["skipped"]])

    def test_scope_checks_optional_query_ids(self):
        _, data, _ = self.probe("scope", "--only", "/api/reports", "--value", "userId=a",
                                env=TWO_USERS)
        self.assertTrue(self.flagged(data, "/api/reports", "cross-user-access"))
        _, data, _ = self.probe("scope", "--only", "/api/reports", env=TWO_USERS)
        self.assertEqual(self.rows(data, "/api/reports")[0]["flags"], [])

    def test_scope_write_by_the_other_user_needs_allow_writes(self):
        args = ("scope", "--only", "/api/orders/", "--value", "id=7")
        _, ro, _ = self.probe(*args, env=TWO_USERS)
        self.assertFalse([r for r in ro["results"] if r["method"] == "PATCH"])
        _, data, _ = self.probe(*args, "--allow-writes", env=TWO_USERS)
        self.assertTrue([r for r in data["results"]
                         if r["method"] == "PATCH" and "cross-user-write" in r["flags"]])

    def test_scope_same_data_on_a_public_route_is_not_flagged(self):
        _, data, _ = self.probe("scope", "--only", "/api/search", env=TWO_USERS)
        row = self.rows(data, "/api/search")[0]
        self.assertTrue(row["same_body"])
        self.assertEqual(row["flags"], [])

    def test_scope_forbid_b_flags_privileged_access(self):
        _, data, _ = self.probe("scope", "--only", "/api/admin", "--forbid-b", "/api/admin",
                                env=TWO_USERS)
        self.assertEqual(self.rows(data, "/api/admin/stats")[0]["flags"], ["privileged-access"])

    # security checks

    def test_cors_reflecting_any_origin_with_credentials(self):
        _, data, _ = self.probe("security", "--only", "/api/cors")
        self.assertTrue(self.flagged(data, "/api/cors", "cors-reflects-origin"))
        _, data, _ = self.probe("security", "--only", "/api/lookup")
        self.assertFalse(self.flagged(data, "/api/lookup", "cors-reflects-origin"))

    def test_sensitive_field_is_flagged_and_its_value_withheld(self):
        _, data, _ = self.probe("security", "--only", "/api/profile", env={"QC_TOKEN": "good"})
        self.assertTrue(self.flagged(data, "/api/profile", "sensitive-field"))
        self.assertNotIn("$2b$10$", json.dumps(data))

    def test_extra_endpoints_are_merged_with_the_spec(self):
        extra = self.json_file("extra.json", [
            {"path": "/api/hidden", "method": "GET", "auth": "required"}])
        _, data, _ = self.probe("security", "--extra-endpoints", extra)
        self.assertTrue(self.flagged(data, "/api/hidden", "auth-not-enforced"))
        self.assertTrue(self.rows(data, "/api/items"))

    def test_exposed_internal_file_is_flagged_without_its_content(self):
        _, data, _ = self.probe("security")
        self.assertTrue(self.flagged(data, "/.env", "exposed-internal"))
        self.assertNotIn("hunter2", json.dumps(data))
        self.assertTrue(self.rows(data, "/metrics"))
        self.assertFalse(self.flagged(data, "/metrics", "exposed-internal"))

    def test_exposure_probes_are_skipped_in_a_scoped_run(self):
        _, data, _ = self.probe("security", "--only", "/api/secure")
        self.assertFalse(self.rows(data, "/.env"))

    def test_injection_markers_go_in_path_params_too(self):
        _, data, _ = self.probe("security", "--only", "/api/files")
        self.assertTrue(self.flagged(data, "/api/files/{name}", "server-error",
                                     "security:injection-marker:path.name"))

    def test_template_marker_that_gets_evaluated(self):
        _, data, _ = self.probe("security", "--only", "/api/greet")
        self.assertTrue(self.flagged(data, "/api/greet", "template-evaluated"))
        _, data, _ = self.probe("security", "--only", "/api/lookup")
        self.assertFalse(self.flagged(data, "/api/lookup", "template-evaluated"))

    def test_header_injection_through_a_query_param(self):
        _, data, _ = self.probe("security", "--only", "/api/lang")
        self.assertTrue(self.flagged(data, "/api/lang", "header-injection"))

    def test_open_redirect_on_a_redirect_like_param(self):
        _, data, _ = self.probe("security", "--only", "/api/go")
        self.assertTrue(self.flagged(data, "/api/go", "open-redirect"))

    # schema use

    def test_generic_edge_value_past_the_schema_limit_is_invalid(self):
        _, data, _ = self.probe("edge", "--allow-writes", "--only", "/api/orders",
                                env={"QC_TOKEN": "good"})
        self.assertTrue(self.flagged(data, "/api/orders", "accepted-invalid",
                                     "edge:body:qty=2147483648"))

    def test_nested_body_fields_are_probed(self):
        _, data, _ = self.probe("negative", "--allow-writes", "--only", "/api/notes")
        self.assertTrue(self.flagged(data, "/api/notes", "server-error",
                                     "negative:body-wrong-type:meta.priority"))

    # review findings

    def test_scope_with_a_rejected_token_for_user_b_is_a_gap(self):
        p, data, _ = self.probe("scope", "--value", "/api/orders/:id=7", "--fail-on-gaps",
                                env={"QC_TOKEN": "good", "QC_TOKEN_B": "stale"})
        self.assertTrue(any("QC_TOKEN_B" in w for w in data["meta"]["warnings"]))
        self.assertEqual(p.returncode, 3)

    def test_a_run_that_sent_nothing_is_a_gap(self):
        p, _, _ = self.probe("scope", "--only", "/api/orders/", "--fail-on-gaps", env=TWO_USERS)
        self.assertEqual(p.returncode, 3)

    def test_write_route_on_a_placeholder_id_is_not_reached(self):
        _, data, _ = self.probe("negative", "--allow-writes", "--only", "/api/orders/",
                                env={"QC_TOKEN": "good"})
        gaps = {(g["method"], g["path"]): g for g in data["meta"]["not_reached"]}
        self.assertIn("--value", gaps[("PATCH", "/api/orders/{id}")]["reason"])

    def test_nullable_type_list_does_not_crash_body_probes(self):
        for mode in ("edge", "negative"):
            p, data, _ = self.probe(mode, "--allow-writes", "--only", "/api/notes")
            self.assertEqual(p.returncode, 0, p.stderr[-300:])
        _, data, _ = self.probe("edge", "--allow-writes", "--only", "/api/notes")
        self.assertTrue(self.rows(data, "/api/notes", "edge:body:tag=maxLength+1"))

    def test_edge_query_probes_keep_the_other_required_params(self):
        eps = self.json_file("two-required.json", [{
            "path": "/api/items", "method": "GET", "auth": "public", "params": [
                {"name": "page", "in": "query", "type": "integer", "required": True},
                {"name": "size", "in": "query", "type": "integer", "required": True}]}])
        for mode, probe in (("edge", "edge:query:size"), ("negative", "negative:wrong-type-query")):
            _, data, _ = self.probe(mode, "--endpoints", eps)
            rows = self.rows(data, "/api/items", probe)
            self.assertTrue(rows)
            self.assertTrue(all("page=" in r["url"] and "size=" in r["url"] for r in rows), mode)

    def test_edge_path_probes_vary_the_id_even_when_a_value_is_given(self):
        eps = self.json_file("no-params.json", [{"path": "/api/items/{id}", "method": "GET"}])
        _, data, _ = self.probe("edge", "--endpoints", eps, "--value", "id=7")
        urls = {r["url"] for r in self.rows(data, "/api/items/{id}", "edge:path:")}
        self.assertGreater(len(urls), 3)
        self.assertTrue(any(u.endswith("/api/items/0") for u in urls))

    # summary

    def test_summary_warns_when_the_baseline_had_a_different_scope(self):
        _, _, before = self.probe("negative", "--only", "/api/items")
        _, _, after = self.probe("negative", "--only", "/api/lookup")
        self.assertIn("different scope", self.summarize(after, "--baseline", before).stdout)
        self.assertNotIn("different scope", self.summarize(after, "--baseline", after).stdout)

    def test_summary_ranks_findings_worst_first(self):
        _, _, edge = self.probe("edge", "--allow-writes", "--only", "/api/orders",
                                env={"QC_TOKEN": "good"})
        _, _, scope = self.probe("scope", "--only", "/api/orders/", "--value", "id=7",
                                 env=TWO_USERS)
        found = self.summarize(edge, scope).stdout.split("## Findings")[1]
        self.assertLess(found.index("`cross-user-access`"), found.index("`accepted-invalid`"))

    def test_summary_shows_the_spec_auth_on_auth_findings(self):
        _, _, out = self.probe("security", "--only", "/api/items")
        self.assertIn("spec auth: required", self.summarize(out).stdout)


class WriteSafetyTest(unittest.TestCase):
    """Runs against its own mock, so /_log holds only this test's requests."""

    def setUp(self):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.server = subprocess.Popen([sys.executable, MOCK, str(self.port)])
        wait_up(self.base + "/openapi.json")
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        self.server.terminate()
        self.server.wait()

    def probe(self, mode, *extra, env=None):
        out = os.path.join(self.tmp, f"{mode}.json")
        subprocess.run([sys.executable, PROBE, "--base", self.base, "--mode", mode,
                        "--out", out, *extra], capture_output=True, text=True,
                       env={**CLEAN_ENV, **(env or {})}, check=True)
        with open(out) as f:
            return json.load(f)

    def log(self):
        with urllib.request.urlopen(self.base + "/_log", timeout=3) as r:
            return json.load(r)

    def test_allow_writes_alone_never_sends_a_delete(self):
        for mode in ("negative", "edge", "fuzz", "security"):
            self.probe(mode, "--allow-writes", "--only", "/api/things", env={"QC_TOKEN": "good"})
        self.assertEqual([e for e in self.log() if e["method"] == "DELETE"], [])

    def test_allow_deletes_probes_delete_routes(self):
        data = self.probe("edge", "--allow-deletes", "--only", "/api/things",
                          env={"QC_TOKEN": "good"})
        self.assertTrue([r for r in data["results"] if r["method"] == "DELETE"])
        self.assertTrue(data["meta"]["allow_deletes"])

    def test_wrong_method_probe_skips_methods_the_spec_defines(self):
        data = self.probe("negative", "--allow-writes", "--allow-deletes",
                          env={"QC_TOKEN": "good"})
        sent = {(r["path"], r["method"], r["probe"]) for r in data["results"]}
        self.assertNotIn(("/api/things/{id}", "GET", "negative:wrong-method:DELETE"), sent)
        self.assertIn(("/api/items/{id}", "GET", "negative:wrong-method:DELETE"), sent)

    def test_auth_probes_use_the_configured_header_and_scheme(self):
        self.probe("security", "--only", "/api/secure", "--auth-header", "X-Api-Key",
                   "--auth-scheme", "", env={"QC_TOKEN": "good"})
        keys = [e["api_key"] for e in self.log() if e["api_key"]]
        self.assertTrue(keys)
        self.assertFalse([k for k in keys if k.startswith("Bearer")])


class EngineUnitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = load_module("qc_probe_unit", PROBE)

    def test_refs_resolve_at_any_depth_and_cycles_end(self):
        deep = {"type": "integer", "maximum": 5}
        for name in "abcdefghij":  # ten levels of nesting below the $ref
            deep = {"type": "object", "properties": {name: deep}}
        spec = {"components": {"schemas": {
            "Deep": deep,
            "Node": {"type": "object", "properties": {
                "child": {"$ref": "#/components/schemas/Node"}}}}}}
        node = self.probe.resolve(spec, {"$ref": "#/components/schemas/Deep"})
        for name in "jihgfedcba":
            node = node["properties"][name]
        self.assertEqual(node, {"type": "integer", "maximum": 5})
        cyclic = self.probe.resolve(spec, {"$ref": "#/components/schemas/Node"})
        self.assertEqual(cyclic["properties"]["child"], {})

    def test_schemas_that_all_refer_to_each_other_resolve_quickly(self):
        names = [f"S{i}" for i in range(16)]
        spec = {"components": {"schemas": {
            n: {"type": "object", "properties": {
                m.lower(): {"$ref": f"#/components/schemas/{m}"} for m in names if m != n}}
            for n in names}}}
        t0 = time.time()
        root = self.probe.resolve(spec, {"$ref": "#/components/schemas/S0"})
        self.assertLess(time.time() - t0, 2)
        self.assertIn("properties", root["properties"]["s1"])  # direct children are expanded

    def test_type_lists_are_reduced_to_the_real_type(self):
        out = self.probe.resolve({}, {"type": ["string", "null"], "maxLength": 5,
                                      "properties": {"type": {"type": ["null", "integer"]}}})
        self.assertEqual((out["type"], out["properties"]["type"]["type"]), ("string", "integer"))

    def test_env_signature_ignores_html_catch_all_pages(self):
        hit = self.probe.looks_exposed
        html = {"status": 200, "headers": {"content-type": "text/html"},
                "body": '<!doctype html>\n<meta\n  name="viewport"\n  content="x">\n'
                        "<script>\n__webpack_public_path__ = '/';\n</script>"}
        plain_html = dict(html, headers={})
        dotenv = {"status": 200, "headers": {"content-type": "text/plain"},
                  "body": "# settings\nDB_PASSWORD=hunter2\nAPI_KEY=abc\n"}
        self.assertFalse(hit("/.env", html))
        self.assertFalse(hit("/.env", plain_html))
        self.assertTrue(hit("/.env", dotenv))
        self.assertFalse(hit("/.env", dict(dotenv, status=404)))

    def test_sensitive_field_needs_a_credential_shaped_name(self):
        def flagged(body):
            flags, _ = self.probe.flag({"status": 200, "body": body, "ms": 1}, "x", {})
            return "sensitive-field" in flags
        for body in ('{"passwordHash":"$2b$10$abc"}', '{"password":"hunter2"}',
                     '{"hashed_password":"abc"}', '{"clientSecret":"s3cr3t"}',
                     '{"api_key":"k"}', '{"salt":"abc"}'):
            self.assertTrue(flagged(body), body)
        for body in ('{"passwordMinLength":8}', '{"passwordUpdatedAt":"2024-01-01"}',
                     '{"password_reset_required":"no"}', '{"secretQuestion":"pet?"}',
                     '{"password":null}', '{"password":""}'):
            self.assertFalse(flagged(body), body)

    def test_sql_markers_break_syntax_without_changing_the_query(self):
        for marker in self.probe.SQLI_MARKERS:
            self.assertNotRegex(marker.upper(), r"\bOR\b|\bAND\b|--|;|\bDROP\b", marker)

    def test_marker_reflected_in_plain_text_is_only_a_note(self):
        marker = self.probe.XSS_MARKERS[0]
        resp = {"status": 200, "body": "echo " + marker, "ms": 1,
                "headers": {"Content-Type": "text/plain"}}
        flags, notes = self.probe.flag(resp, "security:injection-marker:q", {}, marker=marker)
        self.assertNotIn("reflected-marker", flags)
        self.assertTrue(notes)

    def test_tls_is_verified_for_remote_hosts_only(self):
        ctx = self.probe.ssl_context
        self.assertEqual(ctx("https://localhost:5001/x", False).verify_mode, ssl.CERT_NONE)
        self.assertEqual(ctx("https://dev.example.invalid/x", False).verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(ctx("https://dev.example.invalid/x", True).verify_mode, ssl.CERT_NONE)

    def test_token_over_plain_http_to_a_remote_host_warns(self):
        warn = self.probe.transport_warnings
        self.assertTrue(warn("http://dev.example.invalid", True))
        self.assertFalse(warn("http://dev.example.invalid", False))
        self.assertFalse(warn("http://localhost:5040", True))
        self.assertFalse(warn("https://dev.example.invalid", True))


class LeakPatternTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("probe", PROBE)
        cls.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.probe)

    def leaks(self, body):
        flags, _ = self.probe.flag({"status": 400, "body": body, "ms": 1}, "x", {})
        return "exception-leak" in flags

    def test_real_traces_are_caught(self):
        self.assertTrue(self.leaks("   at Mosa.Api.Controllers.Foo.Get() in /src/Foo.cs:line 3"))
        self.assertTrue(self.leaks("\tat com.acme.OrderService.find(OrderService.java:42)"))
        self.assertTrue(self.leaks("    at Object.<anonymous> (/app/index.js:3:9)"))
        self.assertTrue(self.leaks("goroutine 7 [running]:\nmain.main()"))
        self.assertTrue(self.leaks("ORA-00942: table or view does not exist"))

    def test_ordinary_text_is_not(self):
        self.assertFalse(self.leaks("Look at company plans at org level"))
        self.assertFalse(self.leaks("Please try again on line 2 of the form"))
        self.assertFalse(self.leaks('{"error":"Internal server error: please retry"}'))


class ServeTest(unittest.TestCase):
    def run_serve(self, *args, env=None):
        return subprocess.run(["bash", SERVE, *args], capture_output=True, text=True,
                              env={**CLEAN_ENV, **(env or {})})

    def test_concurrent_ups_start_one_service_and_down_stops_it(self):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        args = ["bash", SERVE, "up", "--name", f"qcrace{port}", "--url", url,
                "--health", "/openapi.json", "--state-dir", tempfile.mkdtemp(), "--timeout", "30",
                "--start", f"'{sys.executable}' '{MOCK}' {port}"]
        procs = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=CLEAN_ENV) for _ in range(4)]
        outs = [p.communicate()[0] for p in procs]
        try:
            self.assertEqual([p.returncode for p in procs], [0] * 4)
            self.assertTrue(all(f"BASE={url}" in o for o in outs))
            self.assertEqual(sum("STARTED=1" in o for o in outs), 1)
        finally:
            down = self.run_serve("down", "--name", f"qcrace{port}", "--state-dir", args[10])
        self.assertEqual(down.returncode, 0)
        time.sleep(0.5)
        with self.assertRaises(Exception):
            urllib.request.urlopen(url + "/openapi.json", timeout=1)

    def test_down_stops_a_service_whose_launcher_has_exited(self):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        args = ["--name", f"qcgroup{port}", "--state-dir", tempfile.mkdtemp()]
        up = self.run_serve("up", *args, "--url", url, "--health", "/openapi.json",
                            "--timeout", "20",
                            "--start", f"'{sys.executable}' '{MOCK}' {port} & sleep 1")
        self.assertIn("STARTED=1", up.stdout, up.stderr)
        time.sleep(1.5)  # the launcher (bash -c ...) is gone; the service lives on in its group
        again = self.run_serve("up", *args, "--url", url, "--health", "/openapi.json")
        self.assertIn("STARTED=0", again.stdout)
        self.run_serve("down", *args)
        time.sleep(0.5)
        with self.assertRaises(Exception):
            urllib.request.urlopen(url + "/openapi.json", timeout=1)

    def test_lock_left_by_a_dead_process_is_taken_over(self):
        port = free_port()
        state = tempfile.mkdtemp()
        name = f"qcstale{port}"
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        os.makedirs(os.path.join(state, f"qc-serve-{name}.lock"))
        with open(os.path.join(state, f"qc-serve-{name}.lock", "pid"), "w") as f:
            f.write(str(dead.pid))
        up = self.run_serve("up", "--name", name, "--state-dir", state, "--timeout", "20",
                            "--url", f"http://127.0.0.1:{port}", "--health", "/openapi.json",
                            "--start", f"'{sys.executable}' '{MOCK}' {port}")
        try:
            self.assertIn("STARTED=1", up.stdout, up.stderr)
        finally:
            self.run_serve("down", "--name", name, "--state-dir", state)

    def test_waiters_on_a_dead_owners_lock_still_start_one_service(self):
        # Two waiters taking over the same stale lock used to both end up
        # holding it (about one round in seven), so a few rounds are run.
        for _ in range(4):
            port = free_port()
            state = tempfile.mkdtemp()
            name = f"qctake{port}"
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait()
            os.makedirs(os.path.join(state, f"qc-serve-{name}.lock"))
            with open(os.path.join(state, f"qc-serve-{name}.lock", "pid"), "w") as f:
                f.write(str(dead.pid))
            args = ["bash", SERVE, "up", "--name", name, "--state-dir", state, "--timeout", "30",
                    "--url", f"http://127.0.0.1:{port}", "--health", "/openapi.json",
                    "--start", f"'{sys.executable}' '{MOCK}' {port}"]
            procs = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      text=True, env=CLEAN_ENV) for _ in range(8)]
            outs = [p.communicate()[0] for p in procs]
            self.run_serve("down", "--name", name, "--state-dir", state)
            self.assertEqual(sum("STARTED=1" in o for o in outs), 1)

    def test_default_state_dir_is_private_to_the_user(self):
        port = free_port()
        tmp = tempfile.mkdtemp()
        name = f"qcpriv{port}"
        up = self.run_serve("up", "--name", name, "--url", f"http://127.0.0.1:{port}",
                            "--health", "/openapi.json", "--timeout", "20",
                            "--start", f"'{sys.executable}' '{MOCK}' {port}", env={"TMPDIR": tmp})
        try:
            self.assertEqual(up.returncode, 0, up.stderr)
            state_dir = os.path.join(tmp, f"qc-serve-{os.getuid()}")
            self.assertEqual(os.stat(state_dir).st_mode & 0o077, 0)
            self.assertEqual(os.stat(os.path.join(state_dir, f"qc-serve-{name}.log")).st_mode & 0o077, 0)
        finally:
            self.run_serve("down", "--name", name, env={"TMPDIR": tmp})

    def test_starts_then_stops_what_it_started(self):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        name = f"qctest{port}"
        up = self.run_serve("up", "--name", name, "--url", url, "--health", "/openapi.json",
                            "--start", f"'{sys.executable}' '{MOCK}' {{port}}", "--timeout", "20")
        self.assertEqual(up.returncode, 0, up.stderr)
        self.assertIn(f"BASE={url}", up.stdout)
        self.assertIn("STARTED=1", up.stdout)
        self.assertEqual(self.run_serve("down", "--name", name).returncode, 0)
        time.sleep(0.5)
        with self.assertRaises(Exception):
            urllib.request.urlopen(url + "/openapi.json", timeout=1)

    def test_refuses_a_different_program_on_the_port(self):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        other = subprocess.Popen([sys.executable, "-m", "http.server", str(port),
                                  "--bind", "127.0.0.1"], cwd=tempfile.mkdtemp(),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_up(url + "/")
            up = self.run_serve("up", "--name", f"qcother{port}", "--url", url,
                                "--health", "/openapi.json",
                                "--start", f"'{sys.executable}' '{MOCK}' {port}")
            self.assertEqual(up.returncode, 1)
            self.assertNotIn("BASE=", up.stdout)
            self.assertIn("something else answers", up.stderr)

            free = self.run_serve("up", "--name", f"qcfree{port}", "--url", url,
                                  "--health", "/openapi.json", "--free-port", "--timeout", "20",
                                  "--start", f"'{sys.executable}' '{MOCK}' {{port}}")
            self.assertEqual(free.returncode, 0, free.stderr)
            self.assertIn("STARTED=1", free.stdout)
            self.assertNotIn(f"BASE={url}\n", free.stdout)
            self.run_serve("down", "--name", f"qcfree{port}")
        finally:
            other.terminate()
            other.wait()

    def test_reuses_running_service_without_owning_it(self):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        srv = subprocess.Popen([sys.executable, MOCK, str(port)])
        try:
            wait_up(url + "/openapi.json")
            up = self.run_serve("up", "--name", f"qcreuse{port}", "--url", url,
                                "--health", "/openapi.json")
            self.assertIn("STARTED=0", up.stdout)
            self.run_serve("down", "--name", f"qcreuse{port}")
            self.assertIsNone(srv.poll())  # still running
        finally:
            srv.terminate()
            srv.wait()


if __name__ == "__main__":
    unittest.main()
