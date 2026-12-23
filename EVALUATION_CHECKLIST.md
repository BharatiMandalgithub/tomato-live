# Tomato Live — exact brief compliance review (v2.1.0)

This is a self-audit, not an official evaluator result or a claim of awarded points.

| Area | Evidence in this project |
|---|---|
| API design and auth (10) | All four JWT roles, role/ownership checks, Pydantic constraints, documented uniform error responses, explicit response schemas, /docs and /openapi.json. |
| State machine and idempotency (15) | New orders start PLACED with payment_status=PENDING; payment makes them eligible for restaurant ACCEPTED. Legal state transitions only. Unique customer + idempotency key and conflict handling under parallel creation. |
| Location store (10) | Redis GEO spatial index plus indexed PostgreSQL last-location UPSERT. Freshness tested against true 60-second silence. |
| Dispatch under concurrency (20) | READY commits a durable dispatch job. Celery workers select riders asynchronously using row locks, capacity reservations and unique partial offer indexes. Real 30-second offer expiry and late acceptance rejection. No assignment inside the order HTTP request. |
| Realtime tracking and ETA (15) | Authenticated SSE stream: initial snapshot, changed location, status, ETA, heartbeat. Offline ETA null; delivered ETA zero. Terminal orders no longer expose later rider locations. ETA is distance/speed estimate, not traffic routing. |
| Payment webhook (10) | HMAC-SHA256 over timestamp and exact raw body, timestamp window, amount/state checks, unique event ID. Valid duplicate deliveries are acknowledged but cannot apply payment again; invalid/stale signatures rejected. |
| AI support (10) | Offline supervised intent classification, real authorized fetch_order and classify_delay tools, verified status/ETA from DB, optional external model selects allowlisted tool via function calling. Admin-only /api/admin/delays exposes persisted reasons and evidence. No invented status. No paid model key required for local mode. |
| Engineering (10) | Separate modules, Docker Compose, non-root worker, GitHub Actions CI, README, regression tests, synthetic simulator, HTTPS deployment template and test report. GitHub and a public hosting service still need the applicant's accounts. |
| Bonus (+30 possible) | Redis-backed rate limiter is implemented and tested. Rider capacity permits two orders but no route-optimized batching or surge-aware algorithm is claimed. |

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

The load test is synthetic, not proof of production throughput for every traffic pattern. The official evaluator has not been run. The optional external model integration has mocked protocol tests; a live provider request requires an API key. The offline classifier only covers the requested order-status and delay intents. Deployment files are supplied, not a claim that a public server has been provisioned.


## Full submission instructions supplied on 23 December 2026

| Submission requirement | Current evidence / action |
|---|---|
| Public repo created after 21 Dec, 12 AM IST | Pending — applicant must create new public repository. |
| Commits across five days | Pending — record genuine work, deployment and validation commits; do not fabricate old history. |
| No secrets in repo or history | Archive excludes .env, database, tokens and cache; verify staged files and actual GitHub history before publishing. Public evaluator mock secret is not a production credential. |
| README: setup, .env.example, test logins, feature status, AI usage log | Included in updated documentation. |
| ARCHITECTURE.md: diagram, data model, trade-offs | Included as a separate file. |
| Exact endpoint paths and tool names | Preserved in the tested backend. |
| Public live URL works without applicant / incognito | Pending — deploy and verify. |
| Live URL stays up through 31 Jan 2027 | Pending — confirm hosting availability and persistence. |
| Three-line project description, links locked on submission | Prepare only after live validation. |
| Authorship and understanding declaration | AI-generated and refactored code is disclosed. Confirm permitted AI use and make the declaration only if truthful. |
| Deadline 27 Dec 2026, 11:59 PM IST | Plan remaining real work and submit before deadline. |
