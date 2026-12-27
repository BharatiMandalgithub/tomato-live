# Final evaluator hardening — 26 December 2026

> **Historical candidate report:** See [FINAL_VALIDATION.md](FINAL_VALIDATION.md) for the later tested, merged and hosted revisions and their results. Candidate-era pending statements below are historical.

The exact assignment requires nearest available rider, 30-second offer expiry,
strict capacity and exclusivity, grounded support, signed payments with replay
rejection, and the evaluator's 100-rider/300-order two-minute workload.
The changes below are limited to those evaluation details. Required paths,
request payloads, database schema, deployment URLs, JWT and mock key are
unchanged. No secrets or infrastructure changes are included.

## Changes and rationale

- The bonus adapter keeps geographic proximity as the primary ranking
  criterion. Incompatible occupied riders are excluded; equally close eligible
  riders can prefer a compatible lower-cost route. This preserves mandatory
  nearest-rider behavior while allowing two-order batching.
- Duplicate signed payment event IDs return HTTP 409 in the standard error
  envelope, with the original paid order unchanged. Forged, stale or missing
  signatures return 401. This favors the explicit replay-rejection grading
  language over the previous 200 duplicate acknowledgment (the brief does
  not prescribe a replay response status). Existing payment event uniqueness
  and order locks remain in place.
- OpenAPI explicitly documents one required X-Signature header while raw-body
  verification remains unchanged. The smoke checker validates the declaration.
- The dashboard recovers from a payment replay conflict only if a fresh
  authenticated lookup confirms the order is paid.
- Live regressions now include nearer idle vs farther compatible rider,
  concurrent payment replay (one success and five conflicts) and decreasing
  ETA while moving closer to the drop-off.
- The simulator's race mode issues concurrent duplicate accepts, rejects a
  mixed success/conflict result, ignores unrelated order offers, and measures
  the first successful acceptance. The overall timeout includes actor creation and final verification. P50 is the median; P95 is nearest-rank
  (ceil(0.95*N)). Historical reports are preserved rather than recomputed
  without the raw observations.

## Validation

Development workspace: 11 policy, 12 smoke checker and 6 simulator tests
passed; two Node mock runs passed (normal signed payment and 409 recovery).
Python compilation and JavaScript syntax checks passed. The development
workspace lacks the Docker/PostgreSQL/Redis/Celery dependencies. Actual
backend integration/CI and hosted verification of this candidate are pending.

Keep the existing main and Render deployment unchanged until both CI modes
and local integration tests succeed. On Windows start Docker Desktop, create
a separate worktree and compose project, use a fresh sample .env (never
copy public-host credentials). In the clean candidate worktree:

    Copy-Item .env.example .env
    Add-Content .env "BONUS_BATCHING_ENABLED=true"
    Add-Content .env "BONUS_SURGE_ENABLED=true"
    docker compose -p tomato-live-hardening up -d --build
    docker compose -p tomato-live-hardening exec api python -m pytest -q tests/test_api.py tests/test_render_start.py tests/test_dashboard.py tests/test_bonus_policy.py tests/test_verify_deployment.py tests/test_simulator_metrics.py
    docker compose -p tomato-live-hardening exec -e RUN_LIVE_BONUS_TESTS=true api python -m pytest -v tests/test_live_bonus.py
    docker compose -p tomato-live-hardening exec -e RUN_LIVE_TESTS=true api python -m pytest -v tests/test_live_dispatch.py
    docker compose -p tomato-live-hardening exec api python -m scripts.simulate --orders 300 --riders 100 --race --timeout 120 --lat 22.75 --lng 79.25

Ensure both bonus flag modes pass in GitHub Actions before merging. The
public demo must then be verified after Render auto-deploys. Warm it manually
with the read-only checker before the isolated synthetic workload:

    python -m scripts.verify_deployment --url https://tomato-live-9tcp.onrender.com --timeout 90
    docker compose -p tomato-live-hardening exec api python -m scripts.simulate --url https://tomato-live-9tcp.onrender.com --orders 300 --riders 100 --race --timeout 120 --concurrency 32 --lat 22.75 --lng 79.25

The hosted simulation creates synthetic records; run only on your isolated
evaluation host when no other evaluator/demos are using this test region.
A timeout or partial completion is a failed benchmark, not a passing result.
Do not retry immediately into the same region after failure; preserve evidence,
let riders expire and investigate the cause first. Report actual counts,
elapsed time and latency; the official evaluator has not been run.

Do not use down -v on existing stacks. Stop only the isolated local project:
    docker compose -p tomato-live-hardening down

## Hosting gate and disclosure

Render Free inactivity and resource limits remain; current successful warm
requests do not establish continuous availability through 31 January 2027.
The 300/100 target must be validated on the hosted configuration; local tests
are not a substitute. A host with verified availability or explicit organizer
acceptance of free-tier behavior is required before locking the submission link.
No keepalive circumvention or paid upgrade has been performed.

ChatGPT assisted in reviewing the exact brief, preparing these code,
documentation and regression test changes and running the lightweight tests
above. The applicant should run the candidate tests, inspect and understand the
changes, and truthfully disclose development assistance and actual results.

## Local hardening validation - 26 December 2026

- Automated tests: 41 passed, 5 subtests passed.
- Bonus integration tests: 4 passed in 7.62 seconds.
- Regression with bonuses enabled: 6 passed in 98.32 seconds.
- Regression with bonuses disabled: 6 passed in 97.58 seconds.
- Total: 57 successful test executions, excluding subtests.
- Orders created, assigned and delivered: 300/300.
- Riders: 100.
- Double assignments: 0.
- Capacity violations: 0.
- Maximum observed rider load: 2.
- P50 ready-to-accept latency: 15.754 seconds.
- P95 ready-to-accept latency: 28.784 seconds.
- Total simulation duration: 51.16 seconds.
- Evaluation workload time limit: 120 seconds.
- All local hardening validation completed successfully.
- Hosted hardening validation and expanded CI remain pending.

These results describe local Docker validation, not hosted
performance or official evaluator certification.
