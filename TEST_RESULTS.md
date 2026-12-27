# Final validation — Tomato Live v2.1.0 — 22 December 2026

> **Current results:** [FINAL_VALIDATION.md](FINAL_VALIDATION.md) consolidates the final 27 December validation, including the passing local restricted-pool benchmark, hosted functional checks, and incomplete hosted stress benchmark. Earlier figures below are historical results, not the final hosted workload.

Final source was tested using actual PostgreSQL 16.2, Redis 6.2.14, Python 3.12, FastAPI/Uvicorn and Celery 5.7.0 (four concurrent worker processes with Beat). A fresh PostgreSQL database and Redis instance were used. No Docker daemon or public host was available for this test. 

## Automated tests

- Eight unit/API tests passed in 1.64 seconds.
- Six real HTTP integration tests passed in 95.63 seconds, including real 30-second and 60-second waits:
  - Parallel READY dispatch, capacity reservations, duplicate acceptance and dispatch after release.
  - Nearest rider, 30-second offer expiration, late-accept conflict and reassignment.
  - Concurrent signed payment replay and forged/stale signature rejection.
  - SSE arrival, rider movement, ETA, grounded support and no location leak after delivery.
  - Offline nearest rider exclusion after 60 seconds.
  - Concurrent idempotent order creation and actual Redis-backed support rate limit.
- Unit tests additionally cover the exact initial PLACED state, separate payment status and unpaid acceptance rejection; legal cancellation; admin delay reports; offline intent classifier; optional model protocol with a mocked HTTP response.
- Swagger /docs returned HTTP 200; all ten required operations, required headers, SSE content type and explicit order response schema were checked against generated OpenAPI.
- A Starlette TestClient dependency deprecation warning was observed. It did not cause a failure.

## Evaluation-scale load test

Command: `python -m scripts.simulate --orders 300 --riders 100 --race --timeout 120` against the local test API.

| Metric | Observed |
|---|---:|
| Riders | 100 |
| Orders created | 300 |
| Orders assigned | 300 |
| Orders delivered | 300 |
| Maximum observed active orders per rider | 2 |
| Double assignments | 0 |
| Capacity violations | 0 |
| Ready-to-accept p50 | 7.655 seconds |
| Ready-to-accept p95 | 13.463 seconds |
| Simulator elapsed time | 28.43 seconds |

The synthetic burst workload completed within the 120-second evaluation target. The ready-to-accept measure includes queuing, simulated rider polling, and acceptance; it is not just nearest-rider search time. Simulated completion is not a claim about real physical delivery time or sustained production capacity.

## Independent PostgreSQL audit

- Orders with more than one accepted offer: 0.
- Riders with active assigned orders above capacity: 0.
- Delivered records: 306 (300 simulated deliveries plus six integration-test deliveries).

Raw simulator result: load-results.json.

## Submission limitations

At the 22 December baseline, no public repository or host was available in the validation environment. Later hosted evidence is recorded below; the official evaluator has not been run. The optional hosted model routing was protocol-tested with a mocked provider, not a live API key; the offline supervised intent model and grounded status/ETA were tested. At this baseline only rate limiting was implemented; batching and surge features were added and tested on 24 December. See EVALUATION_CHECKLIST.md for a line-by-line review.


## Additional Windows Docker verification — 22 December 2026

The applicant's terminal output from the extracted v2.1.0 project showed all four services running (API, PostgreSQL and Redis healthy; Celery worker started). Health returned OK. The initial port-8000 conflict was resolved before testing.

| Metric | Applicant's actual laptop result |
|---|---:|
| Unit/API tests | 8 passed in 4.98 seconds |
| Live integration tests | 6 passed in 99.82 seconds |
| Riders | 100 |
| Orders created / assigned / delivered | 300 / 300 / 300 |
| Peak observed active orders per rider | 2 |
| Double assignments | 0 |
| Capacity violations | 0 |
| READY-to-accept p50 | 33.401 seconds |
| READY-to-accept p95 | 59.345 seconds |
| Simulator total | 104.32 seconds |
| Evaluation time target | 120 seconds |

The recorded laptop run meets the specified synthetic throughput target with 15.68 seconds to spare. The high READY-to-accept tail includes the simulated queue and acceptance wait; it does not prove that all individual offers or assignments occur within seconds. Results should be re-measured on the actual public deployment. No official evaluator score is claimed.

## Consolidated validation — 23–26 December 2026

Sources: applicant's reported terminal output, browser screenshots and CI results. These extend the dated baseline; repeated test runs are not counts of unique tests.

### Hosted dispatch simulations

| Metric | 23 Dec small | 23 Dec larger | 24 Dec bonuses enabled |
|---|---:|---:|---:|
| Orders created / assigned / delivered | 5 / 5 / 5 | 20 / 20 / 20 | 5 / 5 / 5 |
| Riders | 5 | 10 | 5 |
| Maximum active orders per rider | 2 | 2 | 2 |
| Double assignments | 0 | 0 | 0 |
| Capacity violations | 0 | 0 | 0 |
| READY-to-accept p50 (s) | 2.177 | 8.799 | 2.299 |
| READY-to-accept p95 (s) | 2.379 | 12.976 | 2.532 |
| Elapsed (s) | 8.12 | 23.95 | 7.98 |

The 20-order run used concurrency 8; all three used race mode. These are hosted functional tests, not 300-order hosted or production-scale benchmarks.

### Dashboard and bonuses — 24 December

- Local and hosted incognito desktop workflow completed; local support returned delivered state and retry returned the same order. Original dashboard/API/supervisor suite: 12 passed.
- Local API, supervisor, dashboard and policy tests: 21 passed; bonus integration tests: 3 passed in 8.58 s; base integration: 6 passed with bonuses enabled, 6 passed with bonuses disabled (36 successful executions across these four runs).
- Hosted bonus integration: 3 passed in 22.11 s; hosted concurrent idempotency and rate limit: 1 passed in 6.55 s. Hosted simulator as above. See BONUS.md.

### Reliability — 25–26 December

- Dependency-free checker: 11 passed; expanded Docker suite: 32 passed, 5 subtests passed. Local and hosted contract checks: 10/10 on 25 December.
- GitHub Actions run #7 (commit 814f8e9, reliability-checks): both integration matrix jobs succeeded in 2m 45s. Two Node action-runtime deprecation warnings, not failures. Documentation merged to main at eb3a753.
- Fresh 26 December hosted checker: 10/10 (health, dashboard, CSS, JavaScript, Swagger, 12-operation contract and four expected 401 responses). Initial health 58.188 s; subsequent requests 203–468 ms. Prior cold health response 72.875 s. These are an availability risk.
- The checker is read-only; it does not verify delivery, worker health, payments or continuous uptime. See RELIABILITY.md.

### Scope

No official evaluator score is claimed. Original 300-order/100-rider tests were local. No sustained 50,000-order/day benchmark, real traffic routing, independent security audit or live external LLM provider test. Free hosting has resource and inactivity limits; successful health checks do not certify continuous availability through 31 January 2027. Evaluation hook and mock payment key are for synthetic evaluation only.

## Final hardening — 26 December 2026

A previous five-order p95 used a lower rank; previous measurements are retained as historical observations. Current simulator reports the conventional median and nearest-rank p95, and race mode sends both acceptance requests concurrently. The updated webhook rejects replay with 409 rather than the former idempotent 200 acknowledgment. Development workspace: 11 route policy, 12 smoke-check and 6 simulator tests passed (29 total), plus both normal and replay-recovery JavaScript mock runs. Python and JavaScript syntax checks passed. PostgreSQL/Redis/Celery, candidate CI and hosted validation remain pending until actually executed; see FINAL_HARDENING.md.
