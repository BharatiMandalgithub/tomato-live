"""Dependency-free deployment checker regression tests."""
from contextlib import redirect_stdout
from io import StringIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import json
import unittest
from unittest.mock import patch
from urllib.error import URLError
from scripts import verify_deployment as smoke


def json_response(value, status=200):
    return smoke.HTTPResult(status, "application/json", json.dumps(value).encode())


def healthy_contract():
    paths = {path: {method: {}} for path, method in smoke.REQUIRED_OPERATIONS.items()}
    paths["/api/orders"]["post"]["parameters"] = [
        {"in": "header", "name": "Idempotency-Key", "required": True}
    ]
    paths["/api/payments/webhook"]["post"]["parameters"] = [
        {"in": "header", "name": "X-Signature", "required": True}
    ]
    paths["/api/orders/{order_id}/track"]["get"]["responses"] = {
        "200": {"content": {"text/event-stream": {}}}
    }
    return {"openapi": "3.1.0", "paths": paths}


def healthy_fetch(base, path, timeout):
    if path == "/health":
        return json_response({"status": "ok"})
    if path == "/":
        return smoke.HTTPResult(200, "text/html", b'Tomato Live id="order-form" id="stream-state" /ui-assets/style.css /ui-assets/dashboard.js')
    if path == "/docs":
        return smoke.HTTPResult(200, "text/html", b"Swagger UI")
    if path == "/ui-assets/style.css":
        return smoke.HTTPResult(200, "text/css", b"/* css */" * 20)
    if path == "/ui-assets/dashboard.js":
        return smoke.HTTPResult(200, "text/javascript; charset=utf-8", b"text/event-stream")
    if path == "/openapi.json":
        return json_response(healthy_contract())
    return json_response({"error": {"code": 401, "message": "Missing bearer token"}}, 401)


class DeploymentCheckTests(unittest.TestCase):
    def test_healthy_public_contract(self):
        report = smoke.verify("https://example.com/", fetcher=healthy_fetch)
        self.assertEqual(len(report), 10)
        self.assertTrue(all(c.passed for c in report))

    def test_missing_required_endpoint_fails(self):
        doc = healthy_contract()
        del doc["paths"]["/api/riders/{rider_id}/route"]
        with self.assertRaisesRegex(ValueError, "Missing operations"):
            smoke.check_openapi(json_response(doc))

    def test_required_idempotency_header(self):
        doc = healthy_contract()
        doc["paths"]["/api/orders"]["post"]["parameters"][0]["required"] = False
        with self.assertRaisesRegex(ValueError, "Idempotency-Key"):
            smoke.check_openapi(json_response(doc))

    def test_required_webhook_signature_header(self):
        doc = healthy_contract()
        params = doc["paths"]["/api/payments/webhook"]["post"]["parameters"]
        params[0]["required"] = False
        with self.assertRaisesRegex(ValueError, "X-Signature"):
            smoke.check_openapi(json_response(doc))
        params[0]["required"] = True
        params.append(dict(params[0]))
        with self.assertRaisesRegex(ValueError, "X-Signature"):
            smoke.check_openapi(json_response(doc))

    def test_sse_media_type_required(self):
        doc = healthy_contract()
        doc["paths"]["/api/orders/{order_id}/track"]["get"]["responses"]["200"]["content"] = {}
        with self.assertRaisesRegex(ValueError, "SSE"):
            smoke.check_openapi(json_response(doc))

    def test_wrong_auth_status_fails(self):
        with self.assertRaisesRegex(ValueError, "401"):
            smoke.check_unauthenticated(json_response({"status": "ok"}))

    def test_missing_asset_does_not_stop_other_checks(self):
        def fetch(*args):
            if args[1] == "/ui-assets/style.css":
                return smoke.HTTPResult(404, "text/plain", b"not found")
            return healthy_fetch(*args)
        result = smoke.verify("http://localhost:8000", fetcher=fetch)
        failures = [c.name for c in result if not c.passed]
        self.assertEqual(failures, ["stylesheet"])

    def test_health_retries_and_then_continues(self):
        attempted = []
        def fetch(*args):
            attempted.append(args[1])
            if len(attempted) == 1:
                raise URLError("cold start")
            return healthy_fetch(*args)
        results = smoke.verify("https://example.com", fetcher=fetch, sleeper=lambda _: None)
        self.assertEqual(attempted[:2], ["/health", "/health"])
        self.assertTrue(all(c.passed for c in results))

    def test_startup_failure_stops_probes(self):
        attempted = []
        def fetch(*args):
            attempted.append(args[1])
            return json_response({"status": "not ready"}, 503)
        report = smoke.verify("https://example.com", health_attempts=2, fetcher=fetch, sleeper=lambda _: None)
        self.assertEqual(attempted, ["/health", "/health"])
        self.assertEqual(len(report), 1)
        self.assertFalse(report[0].passed)

    def test_invalid_origins_rejected(self):
        for origin in ("file:///tmp/a", "https://user:secret@example.com", "https://example.com/docs",
                       "https://example.com?key=x", "https://example.com#test"):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                smoke.normalize_base(origin)

    def test_http_transport_preserves_auth_error_and_rejects_redirect(self):
        hits = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                hits.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    self.end_headers()
                else:
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":{"code":401}}')
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                denied = smoke.fetch(base, "/protected", 2)
                self.assertEqual(denied.status, 401)
                self.assertEqual(smoke.check_unauthenticated(denied), "Unauthenticated request rejected")
                self.assertEqual(smoke.fetch(base, "/redirect", 2).status, 302)
                self.assertEqual(hits, ["/protected", "/redirect"])
            finally:
                server.shutdown()
                thread.join(timeout=2)

    def test_cli_exit_code_and_report(self):
        for passed in (True, False):
            checks = smoke.verify("https://example.com", fetcher=healthy_fetch)
            if not passed:
                checks = checks[:1]
            with patch.object(smoke, "verify", return_value=checks), redirect_stdout(StringIO()) as output:
                code = smoke.main(["--url", "https://example.com"])
            self.assertEqual(code, 0 if passed else 1)
            self.assertEqual(json.loads(output.getvalue())["status"], "passed" if passed else "failed")


if __name__ == "__main__":
    unittest.main()
