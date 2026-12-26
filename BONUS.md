# Optional dispatch bonuses

This update is additive to the deployed frontend/backend revision (ba747f9).
It does not change payment verification, existing endpoint contracts, the
dashboard, the database schema, or deployment supervisor. Keep both flags
disabled until local regression and live bonus tests pass. Both flags default
to false; the original nearest-rider selection is used when both are false.

## Features

| Bonus | Behavior |
| --- | --- |
| Route batching | Compare remaining single-order mileage with feasible two-order routes; consider pending reservations as well as assigned orders. Filter for capacity, radius, online status and route compatibility (pickup precedence, detour, savings). Select the nearest eligible rider first; incremental distance breaks equal-distance ties. |
| Surge-aware assignment | First attempt the normal dispatch radius. If no offer can be made, measure nearby READY unassigned demand versus eligible free capacity (including reservations). Increase search radius only under pressure or a prolonged wait with no nearby free slots. |
| Rate limiting | The existing Redis-backed authenticated API and support limits remain unchanged, returning HTTP 429 and Retry-After when exceeded. |

### Defaults and configuration

Set these environment variables on **both API and Celery worker** when ready.
For Render's single-container supervisor, both processes inherit the service
environment. No new service, paid provider, API key or migration is required.

| Environment variable | Default | Meaning |
| --- | ---: | --- |
| BONUS_BATCHING_ENABLED | false | Enable two-order compatible route selection and rider route endpoint |
| BONUS_BATCH_MAX_DETOUR_KM | 0.75 | Maximum extra cumulative distance to any remaining stop vs that order alone |
| BONUS_BATCH_MIN_SAVING_KM | 0.10 | Minimum total geographic route savings vs serving separately from current location |
| BONUS_SURGE_ENABLED | false | Enable pressure-sensitive second pass |
| BONUS_SURGE_MIN_ORDERS | 2 | Minimum nearby unassigned READY orders for demand pressure |
| BONUS_SURGE_MIN_RATIO | 1.5 | Backlog / max(1, eligible free slots) threshold |
| BONUS_SURGE_RADIUS_MULTIPLIER | 1.5 | Second-pass radius multiplier |
| BONUS_SURGE_MAX_RADIUS_KM | 8.0 | Cap expansion (never reduce configured normal radius) |
| BONUS_SURGE_MAX_WAIT_SECONDS | 30 | Allow a prolonged-wait second pass when no eligible normal slots exist |

The existing normal radius defaults to 5 km; the second pass defaults to at
most 7.5 km at this setting. The pressure sample is local to the pickup and
bounded to 2,000 bounding-box READY rows; it is an advisory, potentially
under-counted signal, not a citywide demand forecast. Eligible slots exclude
offline/full/recently rejected or expired riders for the current order, and
deduct active assignments/reservations. The algorithm is not surge pricing.

### Rider route endpoint

`GET /api/riders/{rider_id}/route` (Bearer rider token for the same rider).

Returns batch_size, ordered remaining PICKUP/DROPOFF stops with order IDs,
coordinates and cumulative arrival_km, and distance_km. Only accepted active
orders appear; pending offers are planning inputs but are not shown as duties.
A completed workload returns an empty route. A stale rider location or more
than two legacy active orders returns HTTP 409. A disabled feature returns
404 for an authenticated rider. Other roles and other riders cannot see it.
See Swagger /docs.

Routes use great-circle geographical distances. They are recommendations
recomputed at the rider's current location, not turn-by-turn navigation,
traffic ETA, or hard enforced delivery sequencing. The existing order status
machine still prevents drop-off before that order's pickup. Existing order
ETA/tracking remains unchanged. Batch compatibility is rechecked while
holding the rider lock before creating an offer. Accepted/pending work still
counts toward rider capacity; the established order → rider locking, unique
offer indexes, expiry handling and durable retries remain authoritative.
A rider may have fewer than two orders, and when enabled the batching feature
will not add a third even if the configured rider capacity is higher.

## Local isolated validation (Windows PowerShell)

Run from the stable repository root with Docker Desktop open. Ensure main is
clean. Stop the original local stack if running so port 8000 is available.
Never use `down -v`. The separate Compose project has its own volumes, DB,
Redis and workers. Use the sample local configuration instead of copying any
Supabase or Render secrets.

    git status --short
    docker compose down
    git worktree add -b bonus-dispatch "..\tomato-live-bonus" main
    cd "..\tomato-live-bonus"
    Copy-Item .env.example .env
    Expand-Archive -LiteralPath "$HOME\Downloads\tomato-live-bonus-update.zip" -DestinationPath "." -Force
    Add-Content .env "BONUS_BATCHING_ENABLED=true"
    Add-Content .env "BONUS_SURGE_ENABLED=true"
    docker compose -p tomato-live-bonus up -d --build
    docker compose -p tomato-live-bonus ps
    Invoke-RestMethod http://localhost:8000/health

The sample credentials in .env.example are only for isolated local Docker
tests. Do not commit .env or use its development JWT secret on a public host.

First canonical API, dashboard and process tests plus policy tests:

    docker compose -p tomato-live-bonus exec api python -m pytest -q tests/test_api.py tests/test_render_start.py tests/test_dashboard.py tests/test_bonus_policy.py

Then the real HTTP bonus tests using the default local settings:

    docker compose -p tomato-live-bonus exec -e RUN_LIVE_BONUS_TESTS=true api python -m pytest -q tests/test_live_bonus.py

Then the existing real concurrency, timeout, tracking, payment, idempotency
and rate-limit suite:

    docker compose -p tomato-live-bonus exec -e RUN_LIVE_TESTS=true api python -m pytest -q tests/test_live_dispatch.py

Run again with both bonus flags false (recreate API and worker after updating
.env) before merging; the suite should still pass. Keep the original deployed
commit ba747f9 untouched until results are reviewed. Do not deploy from the
experimental branch or change Render settings before review. Once validated,
merge to main normally and enable flags on Render only when ready to run a
separate hosted smoke test. Disabling both flags and restarting restores the
original dispatch policy; the already accepted assignments remain valid.

Stop the experimental stack without destroying data:

    docker compose -p tomato-live-bonus down
    cd "..\tomato-live-submission"

## Evidence and development AI disclosure

On 24 December 2026, ChatGPT prepared the optional two-order route policy,
the surge rule, the SQL/dispatch integration, authenticated rider-route API,
tests and documentation. Nine dependency-free policy tests passed in the
build workspace; Python source compilation passed. The workspace was missing
the required Docker/SQLAlchemy/PostgreSQL/Redis/Celery environment, so the
integration tests and production-scale benchmark have not been run here.
Record actual local and hosted test results after executing them. No new
production deployment or availability guarantee is claimed. The features
must be validated on the candidate branch before submission.

## Local validation - 24 December 2026

- API, dashboard and policy tests: 21 passed.
- Bonus integration tests: 3 passed.
- Backend regression tests with bonuses enabled: 6 passed.
- Backend regression tests with bonuses disabled: 6 passed.
- Total: 36 successful test executions.
- Hosted bonus validation completed successfully.


## Hosted validation - 24 December 2026

- Bonus integration tests: 3 passed in 22.11 seconds.
- Hosted idempotency and rate-limit test: passed in 6.55 seconds.
- Orders created, assigned and delivered: 5/5.
- Double assignments: 0.
- Capacity violations: 0.
- Maximum observed rider load: 2.
- P50 assignment latency: 2.299 seconds.
- P95 assignment latency: 2.532 seconds.
- Simulation duration: 7.98 seconds.

All three bonus features verified on the live evaluation server.
These are small-scale functional tests, not production-scale benchmarks.


