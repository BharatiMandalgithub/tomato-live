"""Read-only HTTP smoke checks for the public Tomato Live evaluation deployment.

No tokens, payment secrets, actor creation, order writes or load testing.
Exit 0 only when all public surface checks pass. Use the separate simulator
and live tests to verify dispatch, worker, Redis, and end-to-end behavior.
"""
import argparse
from dataclasses import asdict, dataclass
import http.client
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_BODY_BYTES = 1024 * 1024
REQUIRED_OPERATIONS = {
    "/health": "get",
    "/api/eval/actors": "post",
    "/api/orders": "post",
    "/api/orders/{order_id}": "get",
    "/api/orders/{order_id}/status": "post",
    "/api/orders/{order_id}/track": "get",
    "/api/payments/webhook": "post",
    "/api/riders/{rider_id}/location": "post",
    "/api/riders/{rider_id}/offers": "get",
    "/api/riders/{rider_id}/offers/{offer_id}/accept": "post",
    "/api/riders/{rider_id}/route": "get",
    "/api/support/ask": "post",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize_base(value):
    """Require an explicit service origin; do not accept embedded credentials."""
    url = urlsplit(value.strip())
    if (url.scheme not in ("http", "https") or not url.hostname
            or url.username is not None or url.password is not None
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Use an HTTP(S) origin without credentials, path, query or fragment")
    # Also validate the optional port syntax.
    _ = url.port
    return f"{url.scheme}://{url.netloc}"


@dataclass(frozen=True)
class HTTPResult:
    status: int
    content_type: str
    body: bytes

    def text(self):
        return self.body.decode("utf-8", errors="replace")


@dataclass(frozen=True)
class Check:
    name: str
    path: str
    passed: bool
    status: int | None
    elapsed_ms: int
    detail: str


def fetch(base, path, timeout):
    req = Request(base + path, headers={
        "User-Agent": "TomatoLiveDeploymentCheck/1.0",
        "Accept": "*/*",
    }, method="GET")
    opener = build_opener(NoRedirect())
    try:
        response = opener.open(req, timeout=timeout)
    except HTTPError as exc:
        response = exc
    with response:
        body = response.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            raise ValueError("response exceeds smoke-check size limit")
        return HTTPResult(response.code, response.headers.get("Content-Type", ""), body)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def expect_status(result, status):
    require(result.status == status, f"Expected HTTP {status}")


def media(result, value):
    return result.content_type.split(";", 1)[0].strip().lower() == value


def json_object(result):
    require(media(result, "application/json"), "Expected JSON content type")
    try:
        parsed = json.loads(result.body)
    except (ValueError, UnicodeError):
        raise ValueError("Invalid JSON response") from None
    require(isinstance(parsed, dict), "Expected a JSON object")
    return parsed


def check_health(result):
    expect_status(result, 200)
    require(json_object(result).get("status") == "ok", "Health status is not ok")
    return "Health endpoint returned ok"


def check_dashboard(result):
    expect_status(result, 200)
    require(media(result, "text/html"), "Expected dashboard HTML")
    require(all(marker in result.text() for marker in (
        "Tomato Live", 'id="order-form"', 'id="stream-state"',
        "/ui-assets/style.css", "/ui-assets/dashboard.js",
    )), "Dashboard markers or asset links missing")
    return "Dashboard page and asset links present"


def check_css(result):
    expect_status(result, 200)
    require(media(result, "text/css") and len(result.body) > 100,
            "Expected nonempty dashboard CSS")
    return "Dashboard stylesheet available"


def check_javascript(result):
    expect_status(result, 200)
    require(result.content_type.split(";", 1)[0].strip().lower()
            in ("text/javascript", "application/javascript"),
            "Expected JavaScript content type")
    require("text/event-stream" in result.text(), "Tracking client missing")
    return "Dashboard tracking client available"


def check_docs(result):
    expect_status(result, 200)
    require(media(result, "text/html") and "swagger" in result.text().lower(),
            "Expected Swagger UI HTML")
    return "Swagger UI document available"


def check_openapi(result):
    expect_status(result, 200)
    doc = json_object(result)
    require(isinstance(doc.get("openapi"), str), "Missing OpenAPI version")
    paths = doc.get("paths")
    require(isinstance(paths, dict), "Missing OpenAPI paths")
    missing = []
    for path, method in REQUIRED_OPERATIONS.items():
        operation = paths.get(path, {})
        if not isinstance(operation, dict) or not isinstance(operation.get(method), dict):
            missing.append(f"{method.upper()} {path}")
    require(not missing, "Missing operations: " + ", ".join(missing))
    order_params = paths["/api/orders"]["post"].get("parameters", [])
    require(isinstance(order_params, list) and any(
        isinstance(p, dict) and p.get("in") == "header"
        and str(p.get("name", "")).lower() == "idempotency-key"
        and p.get("required") is True for p in order_params
    ), "Required Idempotency-Key header not documented")
    signature = [p for p in paths["/api/payments/webhook"]["post"].get("parameters", [])
                 if isinstance(p, dict) and p.get("in") == "header"
                 and str(p.get("name", "")).lower() == "x-signature"]
    require(len(signature) == 1 and signature[0].get("required") is True,
            "Required X-Signature header not documented exactly once")
    track = paths["/api/orders/{order_id}/track"]["get"]
    require("text/event-stream" in track.get("responses", {}).get("200", {}).get("content", {}),
            "SSE media type not documented")
    return f"{len(REQUIRED_OPERATIONS)} operations, idempotency, webhook signature and SSE documented"


def check_unauthenticated(result):
    expect_status(result, 401)
    require(json_object(result).get("error", {}).get("code") == 401,
            "Expected structured authentication error")
    return "Unauthenticated request rejected"


PROBES = (
    ("health", "/health", check_health),
    ("dashboard", "/", check_dashboard),
    ("stylesheet", "/ui-assets/style.css", check_css),
    ("javascript", "/ui-assets/dashboard.js", check_javascript),
    ("swagger", "/docs", check_docs),
    ("openapi_contract", "/openapi.json", check_openapi),
    ("order_auth", "/api/orders/smoke-check-not-an-order", check_unauthenticated),
    ("tracking_auth", "/api/orders/smoke-check-not-an-order/track", check_unauthenticated),
    ("offers_auth", "/api/riders/smoke-check-not-a-rider/offers", check_unauthenticated),
    ("route_auth", "/api/riders/smoke-check-not-a-rider/route", check_unauthenticated),
)


def verify(base, timeout=20.0, health_attempts=3, fetcher=fetch, sleeper=time.sleep):
    """Return final check results; retry initial health only for a cold start."""
    base = normalize_base(base)
    if timeout <= 0 or health_attempts < 1:
        raise ValueError("timeout and health attempts must be positive")
    report = []
    for name, path, checker in PROBES:
        attempts = health_attempts if name == "health" else 1
        start = time.monotonic()
        for attempt in range(attempts):
            status = None
            try:
                result = fetcher(base, path, timeout)
                status = result.status
                detail = checker(result)
                passed = True
            except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                passed, detail = False, f"Request failed ({type(exc).__name__})"
            except ValueError as exc:
                passed, detail = False, str(exc)
            except (TypeError, AttributeError, KeyError):
                passed, detail = False, "Unexpected response structure"
            if passed or attempt == attempts - 1:
                break
            sleeper(2)
        report.append(Check(name, path, passed, status,
                            round((time.monotonic()-start)*1000), detail))
        # Stop on startup failure; avoid requesting nine more pages of a dead service.
        if name == "health" and not passed:
            break
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="HTTP(S) service origin")
    parser.add_argument("--timeout", type=float, default=20.0, help="Per-request timeout (seconds)")
    parser.add_argument("--health-attempts", type=int, default=3)
    args = parser.parse_args(argv)
    try:
        base = normalize_base(args.url)
        checks = verify(base, args.timeout, args.health_attempts)
    except ValueError as exc:
        parser.error(str(exc))
    passed = sum(c.passed for c in checks)
    ok = len(checks) == len(PROBES) and passed == len(PROBES)
    print(json.dumps({
        "url": base, "status": "passed" if ok else "failed",
        "passed": passed, "total": len(PROBES), "executed": len(checks),
        "checks": [asdict(c) for c in checks],
        "scope": "Read-only public HTTP contract; not worker or delivery certification",
    }, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
