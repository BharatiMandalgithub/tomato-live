# Render Free performance candidate — 26 December 2026

> **Historical performance investigation:** [FINAL_VALIDATION.md](FINAL_VALIDATION.md) records the later admission-control revision, hosted failures, and controlled resource-profile evidence. No full hosted 120-second pass is claimed.

## Observed evidence before this change

Commit 26de02a passed GitHub Actions in both bonus modes and the hosted
four bonus and six core integration tests. The original 20-order/10-rider
hosted simulation succeeded in 24.99 seconds. The original local 300/100
workload succeeded in 51.16 seconds. These are historical measurements, not
predictions for this candidate.

Two hosted 300/100 attempts exceeded the 120-second deadline. In the first,
the database showed 300 created, zero assigned and 298 queued jobs. The
guarded cleanup cancelled only the abandoned synthetic cohort. The second
attempt used the client-side fairness change, which bounded producer, poll
and ping traffic independently. It produced 115 create, 92 assignment and
76 delivery responses in 120.07 seconds. A subsequent read-only database
query observed 120 created, 95 assigned, 78 delivered, and 17 queued jobs.
The guarded cleanup targeted only 25 unassigned test orders; a further
query returned zero remaining dispatch jobs. The 78 delivered and 17
assigned unfinished orders were preserved. No hosted full-scale pass or
capacity certification is claimed.

The fairness simulator completed locally in 105.02 seconds, with 300/300
delivered, zero double assignments, zero capacity violations, max rider
load 2, P50 7.129s and P95 10.905s. Different client pacing means this
cannot be directly compared as a backend speed benchmark to the 51.16s run.

Render Free's dashboard showed 0.15 CPU and 512 MB memory. A dispatch sweep
of 100 jobs took approximately 10–12 seconds during the previous test, and
logs showed many expired sweeps. A manual restart restored public health
following an unexpected connection closure. CPU, SQL/Redis latency and
client traffic all remain possible bottlenecks.

## Changes

- Bulk provision actor rows per role, flush each role together, then commit
  as before. Initial Redis locations use bounded pipelines of up to 100
  riders. Every actor still has its own JWT, database row and location.
- Count authoritative assigned orders and live reservations in one SQL
  statement rather than two; retain rider and order row locks and the
  accepted/pending offer uniqueness indexes. No SQL schema changes.
- Lazily score candidate routes one equal-distance group at a time.
  Nearest eligible first and route-cost/ID tie-breaks are unchanged; the
  compatible-batch recheck under the rider row lock remains.
- Let a sweep process different orders on a bounded number of worker threads
  with independent database sessions. Default is one; Render defaults to two,
  bounded by its existing two-connection worker pool. Existing lock order and
  SKIP LOCKED rider selection remain. A failed job remains durable.
- Render's default sweep interval becomes one second instead of 0.5 seconds
  to reduce redundant expired wakeups. Explicit environment values override
  defaults. No queue processing is moved inside an HTTP request.
- Timestamp offers immediately before insertion, retain the configured
  30-second expiry, and use the end of an unsuccessful search as the retry
  base. The 60-second location-offline threshold and late-accept rejection
  remain unchanged.
- CI exercises both bonus modes with two sweep threads. The full 300/100
  workload, race mode, deadline and final verification are not relaxed.

The candidate can be rolled back to serial sweeps by setting
DISPATCH_SWEEP_WORKERS=1; the valid setting range is 1–4. Actual threading is
also capped at the configured worker DB pool size. Remain on the existing
public URL and Free plan until testing establishes whether changes help.

## Validation gates

Development workspace: 53 tests and 5 subtests passed with flags disabled;
53 tests and 5 subtests passed with flags enabled. These tests use SQLite,
mocked services and pure functions, not a live PostgreSQL/Redis stack. Python
compilation passed. The Docker integration tests, both CI modes, full local
and hosted benchmarks must be run against the new candidate before claiming
those results. Do not report old tests as tests of the candidate.

Set DISPATCH_SWEEP_WORKERS=2 in the ignored local Compose .env for integration.
Verify core live tests in both modes and the live bonus tests with flags
enabled. Run 300 orders/100 riders with --race --timeout 120. Use a fresh
synthetic location to isolate each test; never include real orders or retry
a failed benchmark without checking and resolving its remaining queue.

## Availability and cost

No paid account or upgrade is authorized. Render Free still sleeps when idle,
and free infrastructure may pause or hit quotas; the code changes do not
promise continuous availability through January 31, 2027 or a hosted pass.
No artificial keepalive or weakened performance threshold is introduced.
Check the service and database regions and provider limits. If the free
deployment still fails the full benchmark or the uninterrupted availability
requirement cannot be met, disclose the limitation rather than misrepresenting
results or submitting a false certification.

ChatGPT assisted in performance diagnosis, proposing and testing the changes,
and preparing documentation. Review the code and disclose such assistance
according to the evaluation rules.

## Local Docker candidate validation

- Automated tests: 53 passed, 5 subtests passed.
- Bonus integration tests: 4 passed in 8.21 seconds.
- Core integration tests: 6 passed in 97.36 seconds.
- Orders created, assigned and delivered: 300/300.
- Riders: 100.
- Double assignments: 0.
- Capacity violations: 0.
- Maximum rider load: 2.
- P50 assignment latency: 3.617 seconds.
- P95 assignment latency: 5.670 seconds.
- Total execution time: 51.46 seconds.
- Local validation passed. Candidate CI and hosted validation pending.
