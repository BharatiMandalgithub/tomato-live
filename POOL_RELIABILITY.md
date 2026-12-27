# Database admission under hosted load

> **Post-deployment outcome:** [FINAL_VALIDATION.md](FINAL_VALIDATION.md) records revision 3304ad9's actual local and hosted tests, interrupted hosted load run, scoped database cleanup, and CPU-constrained comparisons. The full hosted target was not met.

## Evidence (26 December 2026)

Commit `1a60b40` completed 300 orders with 100 riders locally in 51.46 s,
with zero observed duplicate assignments and capacity violations. Its hosted
public-contract (10/10), live bonus (4/4), and live dispatch (6/6) checks
passed. The hosted 300/100 race at the same 120-second deadline did not
complete: 123 creation responses, 89 acceptance responses and 75 delivery
responses. A separate 64-concurrency run failed after 36.42 s, with 21
creation responses and no delivered responses. Render logs contained repeated
SQLAlchemy QueuePool timeouts (size 6, overflow 2, wait 30 s). These are
partial client observations, not a final database audit.

## Change and rationale

- Admission happens asynchronously before synchronous database dependencies
  run; connection waiters cannot consume all sync execution threads.
- The existing Render API pool stays at 6 + 2; up to seven API requests
  enter the application, with one separately reserved health-check slot.
  Other PostgreSQL configurations derive admission from their pool capacity
  (capped at 40); single-connection configurations share one slot.
- A regular request retains its permit through its dependency cleanup. The
  tracking route already closes its initial database session before streaming;
  the middleware releases its permit at the successful SSE response start.
  Each fresh snapshot borrows a separate permit and returns it before yielding
  a tracking event. Webhook and snapshot synchronous work use AnyIO's worker
  threads with its default non-abandon-on-cancel behavior.
- SQLAlchemy pool exhaustion is reported as a structured HTTP 503 with
  Retry-After, not an unexplained 500. No automatic mutation retries are added.
- No change to the worker, pool sizes, hosted configuration, API contract,
  evaluation hook, simulator, order/rider semantics, pricing, or test deadline.

The logs establish local API pool exhaustion, not the exact reason each
connection was occupied. Excessive synchronous waiters are a plausible
contributor. This bounded design cannot guarantee 300/100 hosted throughput;
database lock waits, CPU, network and free-service limits may still matter.

## Verification

Run the new admission regression tests and the existing API, bonus, dispatch,
SSE and simulator suites. Confirm all 300 orders in the local race complete
in the unchanged 120-second limit. Only then merge and deploy, rerun the
hosted checks and measure the same hosted workload. Record actual results;
an incomplete hosted run must remain documented as incomplete.

## Local validation - 27 December 2026

- API and regression tests: 62 passed, 5 subtests passed.
- Live bonus tests: 4 passed.
- Live dispatch tests: 6 passed.
- Database pool size: 6, maximum overflow: 2.
- Simulator: 300 orders, 100 riders, concurrency 64, race enabled.
- Orders created, assigned and delivered: 300 each.
- Double assignments: 0.
- Capacity violations: 0.
- Maximum observed orders per rider: 2.
- Ready-to-accept p50: 8.445 seconds.
- Ready-to-accept p95: 12.989 seconds.
- Total elapsed: 101.02 seconds, within the 120-second deadline.
- Hosted stress validation remains pending.
