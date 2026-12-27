# Tomato Live — exact brief compliance review (v2.1.0)

> **Current evidence and scope:** [FINAL_VALIDATION.md](FINAL_VALIDATION.md) is the latest validation record (27 December 2026). Treat older status statements as historical; hosted full-load throughput and continued free-tier availability remain unverified. The official evaluator has not run.

This is a self-audit, not an official evaluator result or a claim of awarded points.

| Area | Evidence in this project |
|---|---|
| API design and auth (10) | All four JWT roles, role/ownership checks, Pydantic constraints, documented uniform error responses, explicit response schemas, /docs and /openapi.json. |
| State machine and idempotency (15) | New orders start PLACED with payment_status=PENDING; payment makes them eligible for restaurant ACCEPTED. Legal state transitions only. Unique customer + idempotency key and conflict handling under parallel creation. |
| Location store (10) | Redis GEO spatial index plus indexed PostgreSQL last-location UPSERT. Freshness tested against true 60-second silence. |
| Dispatch under concurrency (20) | READY commits a durable dispatch job. Celery workers select riders asynchronously using row locks, capacity reservations and unique partial offer indexes. Real 30-second offer expiry and late acceptance rejection. No assignment inside the order HTTP request. |
| Realtime tracking and ETA (15) | Authenticated SSE stream: initial snapshot, changed location, status, ETA, heartbeat. Offline ETA null; delivered ETA zero. Terminal orders no longer expose later rider locations. ETA is distance/speed estimate, not traffic routing. |
| Payment webhook (10) | HMAC-SHA256 over timestamp and exact raw body, timestamp window, amount/state checks, unique event ID. Valid duplicate deliveries return HTTP 409 and cannot apply payment again; invalid/stale signatures return HTTP 401. |
| AI support (10) | Offline supervised intent classification, real authorized fetch_order and classify_delay tools, verified status/ETA from DB, optional external model selects allowlisted tool via function calling. Admin-only /api/admin/delays exposes persisted reasons and evidence. No invented status. No paid model key required for local mode. |
| Engineering (10) | Separate modules, Docker Compose, non-root worker, GitHub Actions CI, README, regression tests, synthetic simulator, HTTPS deployment template and test report. Public repo and hosted demo verified; expanded two-mode CI passed. Read-only hosted checks passed 10/10 on 26 December. |
| Bonus (+30 possible) | Redis rate limiting, compatible two-order route batching and surge-aware radius expansion implemented. Local and hosted integration tests passed (see BONUS.md); route geometry is approximate and surge is not pricing. |

## Exact automated hooks

- POST /api/eval/actors — exact request and response shapes, enabled by EVAL_ENABLED=true.
- GET /api/riders/{rider_id}/offers — exact offers list with offer_id and order_id.
- POST /api/payments/webhook — body id, type=payment.succeeded, data.order_id, data.amount; X-Signature: t=...,v1=...; expected evaluation secret whsec_aiopen_r2_test.
- POST /api/orders — Idempotency-Key mandatory; order JSON contains id, status, total.
- POST /api/orders/{order_id}/status.
- POST /api/riders/{rider_id}/location.
- POST /api/riders/{rider_id}/offers/{offer_id}/accept.
- GET /api/orders/{order_id}.
- GET /api/orders/{order_id}/track — authenticated SSE, documented.
- POST /api/support/ask.
- GET /docs — Swagger UI.

The path parameter names in OpenAPI are descriptive but URL shapes match the brief.

## GitHub/public deployment handoff

1. Create a fresh public repository after the brief's unlock time.
2. Push this source, not a ZIP containing real test data, tokens or .env.
3. Build and start the provided Compose stack. Deploy to a Docker-capable Linux host or equivalent public hosting service with PostgreSQL and Redis.
4. Configure EVAL_ENABLED=true, WEBHOOK_SECRET=whsec_aiopen_r2_test, a private random JWT_SECRET, and the deployment-specific DB credentials. Keep only the mock test secret in the example file.
5. Verify public HTTPS /health, /docs and the actor hook, then run the simulator against the public API.
6. Submit the repository URL and externally reachable API URL. Localhost cannot be accessed by evaluators.

## Important scope

The load test is synthetic, not proof of production throughput for every traffic pattern. The official evaluator has not been run. The optional external model integration has mocked protocol tests; a live provider request requires an API key. The offline classifier only covers the requested order-status and delay intents. Public demo is deployed and tested; continuous or production-scale hosting is not guaranteed.


## Full submission instructions supplied on 23 December 2026

| Submission requirement | Current evidence / action |
|---|---|
| Public repo created after 21 Dec, 12 AM IST | Repository created and pushed on 23 December; confirm creation date and public visibility before submission. |
| Commits across five days | Main history confirmed real commits on 23, 24 and 25 December. This review will be the fourth day when committed; complete genuine fifth-day work on 27 December. Do not fabricate dates. |
| No secrets in repo or history | Archive excludes .env, database, tokens and cache; verify staged files and actual GitHub history before publishing. Public evaluator mock secret is not a production credential. |
| README: setup, .env.example, test logins, feature status, AI usage log | Included in updated documentation. |
| ARCHITECTURE.md: diagram, data model, trade-offs | Included as a separate file. |
| Exact endpoint paths and tool names | Preserved in the tested backend. |
| Public live URL works without applicant / incognito | Passed: hosted dashboard opened in incognito; health/docs and simulated deliveries verified. |
| Live URL stays up through 31 Jan 2027 | UNRESOLVED: Render Free sleeps; free provider limits and pausing can disrupt evaluation. Arrange verified hosting or confirm organizer acceptance before locking the URL. |
| Three-line project description, links locked on submission | Draft below; confirm final links and required fields before submission. |
| Authorship and understanding declaration | AI-generated and refactored code is disclosed. Confirm permitted AI use and make the declaration only if truthful. |
| Deadline 27 Dec 2026, 11:59 PM IST | Plan remaining real work and submit before deadline. |

## Current submission links and evidence

- Repository: https://github.com/BharatiMandalgithub/tomato-live
- Public dashboard and API base: https://tomato-live-9tcp.onrender.com
- Swagger: https://tomato-live-9tcp.onrender.com/docs
- Health: https://tomato-live-9tcp.onrender.com/health
- OpenAPI: https://tomato-live-9tcp.onrender.com/openapi.json
- Evidence: TEST_RESULTS.md, FRONTEND.md, BONUS.md, RELIABILITY.md, load-results.json.
- 26 December hosted smoke check: 10/10 passed. First health response 58.188 s; subsequent checks 203–468 ms. Consistent with an idle-host cold start. No official evaluator result is claimed.

### Evaluator walkthrough

Open the dashboard in a fresh browser, allow for a possible cold start, create demo actors, place an order, retry with the same key, simulate mock payment, accept and mark ready as restaurant, accept the rider offer before expiry, confirm pickup, simulate movement, ask support and mark delivered. This exercises the actual async worker and backend. Inspect /docs and use the documented actor hook for fresh tokens. See BONUS.md for authenticated route and surge tests. Complete or cancel the demo before closing.

Read-only check:

    python -m scripts.verify_deployment --url https://tomato-live-9tcp.onrender.com --timeout 90

### Draft three-line description

Tomato Live is a FastAPI order dispatch and live tracking backend with a responsive evaluation dashboard.
PostgreSQL transactions, Redis GEO and asynchronous Celery workers coordinate rider capacity, offers, payment and concurrent assignment; SSE and grounded support provide customer updates.
Optional route batching, surge-aware dispatch and rate limits were tested locally and on the public demo; synthetic load tests do not establish production-scale capacity.

### Remaining submission gates

Confirm repository visibility and creation date, inspect actual tracked files and history for private credentials, record real fourth- and fifth-day work and confirm permitted AI use and personal understanding. Perform a final hosted functional check. Resolve hosting availability through 31 January 2027 before locking the submission URL, and submit by 27 December 2026, 11:59 PM IST (per the supplied instructions).

## Final hardening validation gates

See FINAL_HARDENING.md. The code adds nearest-rider/batching regression coverage, explicit payment replay rejection, ETA trend coverage and corrected simulator metrics. Full integration, hosted 300-order/100-rider performance, continuous availability and the official evaluator remain separate validation gates. Do not treat source changes alone as passing results.
