# Deployment verification and continuous integration

Added on 25 December 2026, after the hosted bonus validation.

## Why this update?

The original CI workflow ran core API and dispatch tests but did not yet
include the dashboard, deployment supervisor or bonus integration suites.
This update expands CI coverage and introduces a lightweight, read-only
HTTP smoke checker. No runtime application code, database schema, credentials,
Render service settings or existing API contracts are changed.

## Read-only deployment checker

From the repository root, run Python 3.10 or newer:

    python -m scripts.verify_deployment --url https://tomato-live-9tcp.onrender.com --timeout 90

The checker requires only the Python standard library. It sends ten bounded
GET requests, including checks of:

- /health (JSON status ok, with bounded retries to tolerate cold starts);
- dashboard HTML, stylesheet and tracking JavaScript;
- Swagger UI and the OpenAPI contract (12 operations, the mandatory
  Idempotency-Key header and documented SSE response media type);
- unauthenticated access rejection for order details, tracking, rider offers
  and rider route recommendations.

The initial health request is retried up to three times by default; the other
checks are attempted once. An unavailable health endpoint ends the run early.
Redirects do not count as success. Output is JSON, with individual HTTP status,
duration, result and diagnostic reason. Exit status 0 means every check
passed; status 1 means at least one check did not pass. Invalid arguments
produce a usage error. No actor, order, payment or location data is created.
It uses no tokens or secrets and doesn't print response bodies.

This is a smoke check, not a full dispatch test. A passing report does not
prove that Redis, Celery, payment handling or delivery latency are healthy;
continue to use the simulator and the live integration tests for that.
It also does not prove that both bonus flags are enabled. The authenticated
bonus integration tests separately verify their behavior.

The free Render instance can sleep; cold starts may take longer than ordinary
requests. This tool does not keep a service continuously awake or guarantee
availability. Run it manually before the evaluation or after changes.

## Automated coverage

The GitHub Actions workflow now runs two isolated Compose jobs:

| Suite | Bonuses disabled | Bonuses enabled |
| --- | --- | --- |
| Public HTTP smoke check | Yes | Yes |
| API, supervisor, dashboard and policy tests | Yes | Yes |
| New smoke-check unit tests | Yes | Yes |
| Live concurrency, tracking, expiry, payment and rate-limit tests | Yes | Yes |
| Live bonus integration tests | No | Yes |
| Dashboard JavaScript mock HTTP test | No | Yes |

The two CI jobs use fresh local PostgreSQL and Redis volumes and distinct
hosted runners, with no production secrets. On completion, CI deletes only its
own ephemeral volumes. The CI workflow never targets Render or Supabase.

Run the dependency-free checker unit tests locally:

    python -m unittest discover -s tests -p test_verify_deployment.py -v

Run the full unit suite in an isolated local Docker stack:

    docker compose exec api python -m pytest -q tests/test_api.py tests/test_render_start.py tests/test_dashboard.py tests/test_bonus_policy.py tests/test_verify_deployment.py

See the README, BONUS.md and FRONTEND.md for the complete integration suites,
bonus flags and hosted test procedure.

## Development AI disclosure and initial validation

On 25 December 2026, ChatGPT reviewed the existing CI and delivered an
expanded workflow, the read-only deployment verification script, eleven
automated checker tests and this documentation. The checker tests passed in
the development workspace, including a real local HTTP transport test; the
existing frontend JavaScript mock HTTP test also passed. The workflow YAML
was parsed and its two-mode matrix checked. The GitHub Actions workflow
itself and the actual hosted check must be verified after installing the
update. Record observed results, not assumed outcomes.

## Validation - 25 December 2026

- Dependency-free checker tests: 11 passed.
- Expanded Docker test suite: 32 passed, 5 subtests passed.
- Local deployment checks: 10/10 passed.
- Hosted deployment checks: 10/10 passed.
- Initial hosted health response: 72.875 seconds.
- Subsequent hosted checks: 328-610 milliseconds.
- No runtime application changes were required.
- Expanded GitHub Actions validation passed in both bonus modes (2m 45s).

## Hardened public contract

The checker still performs ten read-only requests. The OpenAPI check additionally requires exactly one required X-Signature header on the payment webhook. Existing smoke reports predate this stricter schema check.
