# Final validation — Tomato Live v2.1.0 — 22 December 2026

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

Public repository, public host and the official evaluator were not available here. The provided Docker Compose and HTTPS templates need to be run on the submitter's infrastructure. The optional hosted model routing was protocol-tested with a mocked provider, not a live API key; the offline supervised intent model and grounded status/ETA were tested. Rate limiting is the implemented bonus. Route-optimized batching and surge-aware dispatch are not claimed. See EVALUATION_CHECKLIST.md for a line-by-line review.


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
