# Tomato Live — final submission validation and known limitations

**Evidence date:** 27 December 2026 (IST)  
**Validated application revision:** `3304ad9` (Prevent database pool exhaustion with bounded async admission)  
**Repository:** https://github.com/BharatiMandalgithub/tomato-live  
**Hosted API and dashboard:** https://tomato-live-9tcp.onrender.com  
**Swagger:** https://tomato-live-9tcp.onrender.com/docs  
**Health:** https://tomato-live-9tcp.onrender.com/health

This document consolidates actual applicant-run evidence. It supersedes the
status summaries in dated development reports; those reports are retained as
historical records. The official evaluator has not been run, and no score,
production SLA or full hosted load pass is asserted.

## Submission status at the time of validation

- GitHub `main` was fast-forwarded to revision `3304ad9`; Render reported
  that revision Live at 12:12 AM IST on 27 December.
- Render Free, Supabase Free and the existing Redis service are retained.
  No paid hosting upgrade was made.
- Dashboard, OpenAPI, authentication, live dispatch, payment replay, concurrency,
  tracking, batching, surge and rate limiting passed the recorded relevant
  tests. The full hosted 300-order/100-rider, 120-second target **did not pass**.
- The submission links are intended to remain unchanged. Free-service cold
  starts, inactivity behavior, quotas and intermittent resource contention
  remain availability risks. Continuous service through 31 January 2027 has
  not been established; the documented free-tier limitations are not waived.

## Evidence for the validated application revision

| Verification | Result | Scope |
|---|---:|---|
| API, policy, supervisor, dashboard, deployment checker, simulator, dispatch performance and admission tests | 62 passed, 5 additional subtests passed | Applicant's local Docker |
| Live bonus tests | 4/4 passed (10.76 s) | Local PostgreSQL, Redis, worker |
| Live core dispatch tests | 6/6 passed (98.22 s) | Local PostgreSQL, Redis, worker |
| GitHub Actions | Run 14 green, 2m52s | `pool-admission`, commit `3304ad9`, bonus flag matrix |
| Hosted public deployment checker | 10/10 passed | Public read-only HTTP contract; not worker certification |
| Hosted live bonus tests | 4/4 passed (36.08 s) | Actual hosted worker and API |
| Hosted live dispatch tests | 6/6 passed (129.99 s) | Actual hosted concurrency, webhook, SSE, offline rider and rate-limit paths |
| Hosted /health after interrupted load test | HTTP success, `status: ok` | Later health checks; not a continuous-availability guarantee |

The local total is 72 passing tests (62 + 4 + 6), plus five subtests. The
hosted total is 20 passing checks/tests (10 + 4 + 6). These counts are
different scopes, not a single 92-test suite. A Starlette TestClient
deprecation warning was reported; it did not cause failures.

### What was tested

- JWT and role/ownership enforcement, invalid requests and idempotency.
- PLACED/paid/restaurant progression, legal status transitions and HMAC
  webhook verification. Valid payment replay is rejected with HTTP 409
  without applying payment twice; forged or stale requests fail.
- Durable dispatch jobs created transactionally on READY, processed
  asynchronously by the separate worker, with nearest eligible rider,
  capacity checks, locking and offer expiration.
- Concurrency: duplicate acceptance, one accepted rider per order, capacity
  reservation/release, and late acceptance rejection.
- Fresh/stale rider locations, SSE status/ETA updates and grounded order
  support tools. ETA is an estimate, not live road-traffic navigation.
- Compatible multi-order batching, incompatible route exclusion,
  surge-aware search expansion and nearest-eligible priority.
- Redis rate limiting, dashboard assets and documented evaluation hooks.

No claims are made about the official grader, every possible workload,
paid-model availability, or real-world 50,000-orders/day production traffic.

## Full local workload: passed

Local benchmark on `3304ad9` used a temporary API container at database pool
size 6 and overflow 2, with the normal local worker and PostgreSQL/Redis
services. Eight API DB connections match the configured hosted API pool
size, but local CPU and network do not match Render.

| Metric | Actual |
|---|---:|
| Orders / riders | 300 / 100 |
| HTTP request concurrency | 64 |
| Race mode | enabled |
| Orders created / assigned / delivered | 300 / 300 / 300 |
| Max observed concurrent orders per rider | 2 |
| Double assignments | 0 |
| Capacity violations | 0 |
| READY to acceptance p50 | 8.445 s |
| READY to acceptance p95 | 12.989 s |
| Total wall elapsed | 101.02 s |
| Deadline | 120 s |

This is a passing **local** end-to-end simulation with final API record
verification, not a hosted throughput claim. The previous revision
`1a60b40` also completed an ordinary local 300/100 race in 51.46 s with
zero observed double assignments and capacity violations. Different
resource configurations should not be interpreted as a controlled speedup.

## Hosted large-load results: incomplete

The following are measured partial client observations, not completed
benchmarks. The target remained 300 orders, 100 riders, race mode and
120 seconds in each run; no result was reclassified as a pass.

| Hosted revision / test | Concurrency | Creation responses | Acceptance responses | Delivery responses | Elapsed / outcome |
|---|---:|---:|---:|---:|---|
| Simulator-fairness stage | 32 | 115 | 92 | 76 | 120.07 s, timeout |
| `1a60b40` | 32 | 123 | 89 | 75 | 120.06 s, timeout |
| `1a60b40` | 64 | 21 | 0 | 0 | 36.42 s, HTTP read timeout; repeated QueuePool timeouts observed |
| `3304ad9` | 32 | 37 | 11 | 1 | 34.38 s, server disconnected without response |

A read-only database audit following the latest run found 40 orders, 15
assigned and two delivered, including requests whose responses were not
received. The 25 scoped, unassigned synthetic orders were cancelled and
their dispatch jobs removed; the remaining queue count was verified as
zero. Assigned or delivered records were not overwritten. Previous
interrupted runs were likewise audited and scoped test jobs cleaned up.
This does not constitute completion of the requested 300 deliveries.

The bounded async admission update prevents excess synchronous request
threads from competing unnecessarily for DB connections and reserves a
health-check slot. The later hosted disconnect does not establish an
identical cause, nor does the update establish a full hosted stress pass.

## Free-host resource model and separate experimental worker

Render's dashboard displayed a limit of 0.15 CPU and 512 MB. Detailed
hosted CPU/memory metrics were unavailable on the free plan. To isolate
resource pressure, the applicant ran a local container with these combined
limits for API and worker processes. PostgreSQL and Redis were separate
local services, so this is an approximation, not a hosted replica.

| Local constrained runtime | Stable application (Celery + Beat) | Experimental lightweight queue worker |
|---|---:|---:|
| Public contract checks | 10/10 | 10/10 |
| CPU cap | 0.15 | 0.15 |
| Memory cap | 512 MiB | 512 MiB |
| CPU final snapshot | 14.93% | 14.72% |
| Memory final snapshot | 295.1 MiB | 196.7 MiB |
| Creation responses | 40 | 40 |
| Acceptance responses | 2 | 4 |
| Delivery responses | 0 | 0 |
| Deadline outcome | Incomplete, 120.04 s | Incomplete, 120.04 s |
| Container state at measurement | Running, OOMKilled=false | Running, OOMKilled=false |

The experimental worker eliminated the separate periodic Celery-message
scheduler while consuming the same durable SQL queue, decreasing observed
memory by 98.4 MiB (approximately 33.3%). Its local suite passed 68
regression tests, five subtests, all four live bonus tests and all six
live core tests. However, it did not establish the required constrained
throughput, so it was kept separate from the validated hosted application.
The memory snapshots are not peak-memory measurements. CPU utilization
near the cap in the local tests supports resource contention as a concern,
not proof of the reason for every hosted error.

## Reproduce the validated checks

Start the local Compose stack with its sample configuration (do not copy
production credentials into the repository). For bonus mode, enable
BONUS_BATCHING_ENABLED and BONUS_SURGE_ENABLED before rebuilding.

```powershell
docker compose up -d --build
docker compose exec api python -m pytest -q tests/test_api.py tests/test_render_start.py tests/test_dashboard.py tests/test_bonus_policy.py tests/test_verify_deployment.py tests/test_simulator_metrics.py tests/test_dispatch_performance.py tests/test_db_admission.py
docker compose exec -e RUN_LIVE_BONUS_TESTS=true api python -m pytest -v tests/test_live_bonus.py
docker compose exec -e RUN_LIVE_TESTS=true api python -m pytest -v tests/test_live_dispatch.py
docker compose exec api python -m scripts.simulate --orders 300 --riders 100 --race --timeout 120
```

The final command is a local load test using default simulator concurrency;
the recorded constrained local run above used the same benchmark with
`--concurrency 64` and a separately restricted API pool (6 + 2 overflow).
Results vary with CPU, network, existing test data and configuration.
Do not run a destructive reset on a shared database.

Warm hosted verification (read-only; safe for shared demos):

```powershell
python -m scripts.verify_deployment --url https://tomato-live-9tcp.onrender.com --timeout 90
```

Live hosted integration and load tests create synthetic data. Run them only
when no evaluation/demo is in progress, use an isolated test coordinate,
preserve incomplete results, and never bulk-delete shared order records.

## Submission and disclosure

- Public repository and HTTPS links: listed above. The applicant should verify
  visibility signed out, check the final GitHub Actions run after any doc-only
  update, allow a natural cold start, and submit the unchanged links.
- No database URLs with credentials, private JWT signing keys, production
  tokens or actual customer records should be committed. The required mock
  evaluation webhook secret is a test fixture, not a production key.
- The previously verified commit remains the runtime reference for any
  documentation-only follow-up. A new documentation commit is not evidence of
  another runtime benchmark.
- ChatGPT assisted with architecture/code generation, review, debugging,
  update installers, regression tests, UI and documentation. The applicant
  ran Docker, GitHub Actions, Render, Supabase and simulation commands and
  supplied the reported outputs/screenshots. Lightweight tests also ran in
  the assistant's development workspace. Runtime order status and ETA are
  obtained through authorized application tools; optional model routing is
  distinct from development assistance.
- Final limitation: the full hosted deadline and uninterrupted free-tier
  availability are not established. The official evaluator has not run.
  Any rubric item depending on those observations must remain unverified.
  No paid-service change, concealed timeout adjustment, or benchmark shortcut
  has been used to turn an incomplete run into a claimed pass.
