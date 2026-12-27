# Tomato Live — PostgreSQL / Redis / Celery backend (submission revision 2.1)

> **Final validation (27 December 2026):** See [FINAL_VALIDATION.md](FINAL_VALIDATION.md) for the validated deployment revision, actual local and hosted results, current submission links, AI-assistance disclosure, and unresolved limitations. The local 300-order/100-rider workload passed in 101.02 seconds at an eight-connection API pool; the hosted functional suite passed, but the full hosted 120-second workload remained incomplete.

Order dispatch and live tracking API for a city-scale food-delivery system. This revision preserves the tested endpoints and payment flow of the original project, corrects dispatch races and stranded orders, adds actual live concurrency tests, and provides a complete 200-order simulator (300-order evaluation mode).

**Swagger:** `/docs` · **Health:** `/health` · **OpenAPI:** `/openapi.json`

See [ARCHITECTURE.md](ARCHITECTURE.md) for the component diagram, data model, concurrency design, and trade-offs. See [TEST_RESULTS.md](TEST_RESULTS.md) for both validation environments.

## 1. Run on Windows (Docker Desktop)

If upgrading an older copy, keep its folder and database. In the old project's terminal run `docker compose down` **without `-v`** to stop its containers without deleting its volume. Extract this ZIP into the new `tomato-live-submission` folder. Open that folder in VS Code.

```powershell
Copy-Item .env.example .env
$secret = python -c "import secrets; print(secrets.token_hex(32))"
(Get-Content .env) -replace '^JWT_SECRET=.*$', "JWT_SECRET=$secret" | Set-Content -Encoding ascii .env
docker compose up -d --build
docker compose ps
```

The new folder creates a separate Compose project and test database. Do not reuse old demo tokens; `JWT_SECRET` was rotated. Docker automatically starts PostgreSQL, Redis, the API, and a Celery worker with an embedded Beat scheduler. Wait for the health check:

```powershell
Invoke-RestMethod http://localhost:8000/health
```

Open **http://localhost:8000/docs**. It should show version 2.1.0. If startup fails:

```powershell
docker compose logs api worker --tail 100
```

Linux/macOS equivalent:

```bash
cp .env.example .env
# Replace JWT_SECRET in .env with a random secret.
python -c 'import secrets; print(secrets.token_hex(32))'
docker compose up -d --build
```

No local Python virtual environment is needed for Docker operation. For non-Docker development, install `requirements.txt`, run PostgreSQL and Redis, set DATABASE_URL and REDIS_URL to their reachable addresses, then use separate terminals:

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
celery -A app.tasks.celery worker --beat --schedule=/tmp/tomato-beat --loglevel=INFO --concurrency=4 -Q tomato.dispatch
```

Use a Linux worker host (the provided Docker image is Linux); one Beat scheduler is required. Multiple workers can share the same SQL queue and Redis broker, but only one should run Beat.

## 2. Architecture

```mermaid
flowchart LR
    C[Customer] --> API[FastAPI / JWT]
    Rest[Restaurant] --> API
    R[Rider] --> API
    P[Signed mock payment] --> API
    API --> DB[(PostgreSQL)]
    DB --> Q[Durable dispatch_jobs queue]
    B[Celery Beat] --> Redis[(Redis broker + GEO)]
    Redis --> W[Celery dispatch worker]
    W --> Q
    W --> Redis
    W --> DB
    API --> SSE[SSE tracking gateway]
    SSE --> C
    API --> S[Support intent agent]
    S -->|Fetch order and classify delay| DB
```

- PostgreSQL is authoritative for orders, payment events, pending offers, actor credentials, latest pings and dispatch due times.
- Redis GEO accelerates spatial queries; SQL checks address location freshness and supplements the cache if it is missing data. A computed bounding box plus exact haversine ranking gives a sensible nearest-rider search within the configured 5 km radius.
- Redis is also the Celery broker. The worker processes a SQL due-time queue, with a periodic Beat wakeup every 0.5 seconds. Queue insertion commits atomically with READY, so a temporarily unavailable broker does not lose an order.
- SSE sends a snapshot and changed order/location/ETA payloads every 0.5 seconds, without holding a database connection for the lifetime of the stream. Reconnect receives a fresh snapshot; historical event replay is not implemented in this version.
- Support uses registered read-only order and delay tools. An optional OpenAI Responses API model selects an allowlisted tool; a small offline trained intent classifier works without a key. Only database-derived facts are used in answer text.

## 3. Exact evaluation endpoints

All protected calls use `Authorization: Bearer <JWT>`. The hook and signed mock provider webhook intentionally do not use JWT.

| Method | Endpoint | Access |
|---|---|---|
| POST | `/api/eval/actors` | EVAL_ENABLED=true only |
| POST | `/api/orders` | Customer; Idempotency-Key header |
| POST | `/api/orders/{id}/status` | Authorized owner/assigned rider/admin |
| POST | `/api/riders/{id}/location` | Matching rider |
| GET | `/api/riders/{id}/offers` | Matching rider |
| POST | `/api/riders/{id}/offers/{offerId}/accept` | Matching rider |
| GET | `/api/orders/{id}` | Order participant or admin |
| GET | `/api/orders/{id}/track` | Order participant or admin (SSE) |
| POST | `/api/payments/webhook` | Valid signed webhook |
| POST | `/api/support/ask` | Order participant or admin |
| GET | `/api/admin/delays` | Admin only; optional order_id and limit |

Swagger uses descriptive path parameter names `order_id`, `rider_id` and `offer_id`, and the actual URL paths match the evaluator contract.

### Actor hook

```json
{
  "riders": 100,
  "restaurants": 10,
  "customers": 100,
  "near": {"lat": 18.5204,"lng": 73.8567},
  "rider_capacity": 2
}
```

Returns `{"riders":[{"id":"uuid","token":"jwt","capacity":2}],"restaurants":[{"id":"uuid","token":"jwt"}],"customers":[{"id":"uuid","token":"jwt"}]}` (example shortened). Seeded riders start with fresh location data. Restaurant/customer locations are stored as defaults. Offset riders with pings for nearest-rider tests.

### Test logins and demo access

The evaluation deployment intentionally enables `EVAL_ENABLED=true`. There are no shared passwords or pre-generated JWTs in source control. Obtain a fresh customer, restaurant and rider test login from the required evaluation hook. The exact IDs and JWTs are returned at runtime, so this works with any deployed test instance.

In Windows PowerShell, replace the base URL with the live API URL when testing remotely:

```powershell
$api = "http://localhost:8000"
$actors = Invoke-RestMethod -Method Post -Uri "$api/api/eval/actors" -ContentType "application/json" -Body (@{
    riders = 1; restaurants = 1; customers = 1
    near = @{lat = 18.5204; lng = 73.8567}
    rider_capacity = 2
} | ConvertTo-Json -Depth 5)

$customer = $actors.customers[0]
$restaurant = $actors.restaurants[0]
$rider = $actors.riders[0]
$customerHeaders = @{Authorization = "Bearer $($customer.token)"}
$restaurantHeaders = @{Authorization = "Bearer $($restaurant.token)"}
$riderHeaders = @{Authorization = "Bearer $($rider.token)"}
```

| Test identity | How to obtain it | Main use |
|---|---|---|
| Customer | `$actors.customers[0]` | Place orders, read and track owned orders, ask support |
| Restaurant | `$actors.restaurants[0]` | Accept paid orders and mark food READY |
| Rider | `$actors.riders[0]` | Send location, inspect/accept offers and update pickup/delivery |
| Admin | Operator-only provisioning below | Inspect order and delay evidence |

In Swagger at `/docs`, choose **Authorize** and paste only the appropriate JWT token value (not the literal word Bearer). Switch tokens as the customer, restaurant and rider act. The Idempotency-Key header is a separate required field on order creation. Use the signed webhook helper in `scripts/client.py` or the simulator for payment. Never publish real JWTs or admin access tokens in a repository or screenshots.

To provision actors outside the unauthenticated evaluation hook, use the operator CLI against the same deployment environment:

```bash
docker compose exec api python -m app.admin --role admin
docker compose exec api python -m app.admin --role rider --lat 18.52 --lng 73.85 --capacity 2
```

### Order creation

`POST /api/orders` using customer JWT and `Idempotency-Key: order-001`.

```json
{
  "restaurant_id": "<restaurant id>",
  "total": 250,
  "pickup_lat": 18.5204,
  "pickup_lng": 73.8567,
  "dropoff_lat": 18.531,
  "dropoff_lng": 73.861
}
```

Nested `pickup` and `dropoff` coordinates with `lat` and `lng` also work, as do `pickup_location` and `delivery_location`. Coordinates may be omitted for actors who have defaults. A total may be supplied or calculated from priced items. Amounts are validated to two decimal places; comparisons use cents.

Returns 201 with `id`, `status`, `total` and `rider_id`. The order starts in PLACED exactly as in the brief, with a separate payment_status of PENDING. A signed successful payment changes payment_status to PAID without advancing the order state. Only then can the restaurant accept it. Legacy PAYMENT_PENDING records are supported for migration, but new orders never use that state. An identical retried idempotency key is 201 with the same ID and an Idempotent-Replay header; conflicting content is 409. Keys are scoped to customer.

### Payment webhook

`POST /api/payments/webhook`, raw bytes:

```json
{"id":"evt-001","type":"payment.succeeded","data":{"order_id":"<order id>","amount":250}}
```

Header: `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`.

**Evaluation secret:** `whsec_aiopen_r2_test`.

The raw bytes, timestamp, exact amount and payment/order state are checked. The timestamp must be within 300 seconds of server time. A repeated event with the same order/amount returns HTTP 409 with the consistent error envelope; the original committed payment remains paid and is not applied again. Conflicting event IDs, a second payment, forged/stale signatures and wrong amounts fail. Success records payment_status=PAID; restaurant acceptance is separate. A repeated signed event is explicitly rejected as a replay; stale/forged or missing signatures return HTTP 401. The OpenAPI document declares X-Signature required.

The helper in `scripts/client.py` signs exactly the bytes it sends.

### State machine

```mermaid
stateDiagram-v2
    [*] --> PLACED: payment pending
    PLACED --> ACCEPTED: restaurant after signed payment
    ACCEPTED --> READY: restaurant
    READY --> PICKED_UP: assigned rider
    PICKED_UP --> DELIVERED: assigned rider
    PLACED --> CANCELLED
    ACCEPTED --> CANCELLED
    READY --> CANCELLED: restaurant or admin
```

Customers can cancel before READY; restaurants/admins can cancel before pickup. Only legal transitions are allowed; holding an order lock makes repeated authorized transitions idempotent. Delivery/cancellation releases capacity in the same transaction. Real refunds are outside this mock provider.

### Rider location, offers, accept

`POST /api/riders/{id}/location` (rider token):

```json
{"lat":18.52,"lng":73.85}
```

Send every 5 seconds. Online status is determined from the server's last-seen time; a rider silent for 60 seconds is ineligible. The SQL UPSERT and Redis GEO cache store only the latest position.

`GET /api/riders/{id}/offers` returns exactly `{"offers":[{"offer_id":"uuid","order_id":"uuid"}]}`.

`POST /api/riders/{id}/offers/{offerId}/accept` (no body) validates the owner, expiry, current order state, rider freshness, and capacity. A retry of a successful accept is safe. Expired/rejected offers return 409. The rider assignment does not advance the order past READY.

### Tracking SSE

```bash
curl -N -H "Authorization: Bearer CUSTOMER_JWT" http://localhost:8000/api/orders/ORDER_ID/track
```

Windows PowerShell uses `curl.exe`. The event name is `tracking`. The payload includes `status`, `rider_id`, `lat`, `lng`, `rider_location`, `rider_online`, `eta_minutes`, and `eta_seconds`. The gateway sends the initial snapshot followed by changes; heartbeat comments keep connections alive. The ETA calculation uses haversine distance, an assumed speed around 21 km/h and pickup handling time, not traffic-aware routing. When rider is offline or not yet assigned, ETA is null; delivered ETA is zero. Delivered/cancelled orders no longer expose rider coordinates and the SSE connection closes after sending the terminal snapshot.

### Support / operations

```json
{"order_id":"<order id>","question":"Why is my order late?"}
```

Also supports "Where is my order?". The system calls `fetch_order` and `classify_delay`, returning `answer`, actual `status`, `rider_location`, `eta_minutes`, `delay_reason`, `delay` flags and `tool_calls`. Delay reports are stored with evidence for operations. The demo promise is 30 minutes from creation. Actual lateness and projected lateness are distinguished; category is a likely operational explanation, not a confirmed root cause. Admin actor can inspect any order. Admins can query `GET /api/admin/delays?order_id=ORDER_ID&limit=100` to inspect stored reasons and evidence for operations. The agent works without a hosted model by using a small supervised Naive Bayes intent classifier trained on 32 example questions; it selects the relevant read-only tool. The two exact supported question types also have explicit safeguards. This offline model is intentionally narrow, not a general-purpose LLM. A customer may omit order_id to query their most recently created order; other roles must specify it.

**Optional model-driven support (M7):** set OPENAI_API_KEY privately in the runtime environment and SUPPORT_MODEL to a Responses API model that supports function calling (default gpt-4.1-mini). The model receives the user question, selects either fetch_order or classify_delay via a strict function-call schema and never supplies the order ID, status, ETA, or prose rendered to the user. The app binds tools to the authenticated order, refreshes data after routing, and assembles factual answers itself. Do not put a personal API key in Git or screenshots; model calls are opt-in, may incur API charges, and send the question text to the provider. No database data or credentials are appended. Without a key or if the model provider fails, the offline intent model keeps both support questions functional. The response includes support_mode, selected_tool and model_selected_tool for visibility. Model protocol tests mock the provider; an actual provider call requires your own API key.

### Errors and limits

Consistent response envelope:

```json
{"error":{"code":409,"message":"Offer expired or already resolved"}}
```

JWT, ownership checks, Pydantic input validation, consistent 401/403/404/409/422 errors, and Redis per-actor fixed-window rate limits (429). Rate limits are shared across processes and fail open if Redis is unavailable. Configure RATE_LIMIT_PER_MINUTE and SUPPORT_RATE_LIMIT_PER_MINUTE; 0 disables a limit.

## 4. Walkthrough questions

**How do you prevent double assignment?** The worker and acceptance handler take the PostgreSQL order lock first. Unique partial indexes allow only one pending and one accepted offer per order. A candidate rider row is also locked before counting active orders and valid pending offers. Acceptance converts a reservation into an active assignment under the same locks; expiry/state/capacity are rechecked. The order update, offer status and job deletion commit together. Competing workers cannot observe and commit the same unreserved capacity.

**What happens when a rider accepts after the timeout?** Acceptance compares server time against expires_at after obtaining locks. It returns 409, independently of whether the periodic worker has run. The due-time job expires the old offer and attempts the next rider. That offer has its own 30-second deadline; if nobody is available, the queue persists and retries. Recently expired/rejected riders are temporarily skipped, permitting the next nearest eligible rider.

**How do location writes scale?** One indexed PostgreSQL UPSERT and Redis GEO pipeline update per ping (latest location only). The nearest lookup first narrows the search spatially, checks last-seen and capacity, and then ranks exact distances. With 100 riders sending every 5 seconds, about 20 location updates per second are expected. SSE streams short SQL snapshot reads without holding open database transactions.

**What happens after a crash?** READY and queue insertion share one SQL transaction. The periodic worker reclaims due jobs after restart; future offer deadlines and unassigned jobs remain persisted. SQL uniqueness and row locks enforce concurrency. The worker's Redis notification is not the source of truth.

## 5. Tests

Run the 8 lightweight tests (the SQLite file they create is isolated from the running PostgreSQL database):

```powershell
docker compose exec api python -m pytest -q tests/test_api.py
```

Run the full **live PostgreSQL / Redis / Celery** suite (allow approximately two minutes for actual 30- and 60-second timing tests):

```powershell
docker compose exec -e RUN_LIVE_TESTS=true api python -m pytest -v tests/test_live_dispatch.py
```

Live tests check:
1. Parallel READY dispatch and simultaneous acceptance retries (one reservation per capacity slot, and queued order assigned after capacity is freed).
2. Nearest rider, expiry, rejection of a late accept concurrent with next-rider acceptance.
3. Parallel signed payment retries, forged/stale signatures, duplicate payments.
4. Real network SSE status/location/ETA events and grounded support.
5. Offline nearest rider excluded after 60 seconds without a ping.
6. Concurrent idempotent creation and live Redis support rate limiting.

The PostgreSQL concurrency tests must run against a live Docker stack or another PostgreSQL deployment, not SQLite. The SQLite unit tests intentionally only cover API validation and order/payment behavior.

### Full simulator (G2)

Default: 200 orders and 100 moving riders. The simulator creates real API orders, signs payments, makes food READY, pings locations every 5 seconds, polls/accepts offers and delivers orders. It asserts observed capacity and unique assignments and independently checks final records through the real API.

```powershell
docker compose exec api python -m scripts.simulate
docker compose exec api python -m scripts.simulate --orders 300 --riders 100 --race --timeout 120
```

The simulator is for evaluation test deployments. It creates synthetic actors and orders. Use a fresh or isolated stack when benchmarking. A remote server can be tested by using `--url https://YOUR_API_HOST` and `--secret whsec_aiopen_r2_test`.

## 6. GitHub submission

Create a **new public repository** in your GitHub account after the brief unlocks. Do not initialize it with a README. From the final project directory:

```bash
git init
git add .
git status
git check-ignore .env
git commit -m "Complete Tomato Live order dispatch and live tracking backend"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/tomato-live.git
git push -u origin main
```

Check that `.env`, tokens, database files, and build artifacts are not staged. Publish `.env.example` only. The literal assignment-only webhook secret in that example is deliberately public; it is not a real payment-provider credential. Review staged content and the commit history before pushing. If a genuine secret was ever committed, rotate it and remove it from history before publication. The submission calls for genuine commits across the five days; commit real work as it is completed, not backdated or empty commits. If Git asks for identity, configure your own name and email rather than using another person's credentials. CI runs both the unit tests and live dispatch tests on pushes/PRs.

## 7. Public evaluation deployment (not a local URL)

### Verified Render demo

- Live API: https://tomato-live-9tcp.onrender.com
- Swagger documentation: https://tomato-live-9tcp.onrender.com/docs
- Health check: https://tomato-live-9tcp.onrender.com/health

Live simulation results (23 December 2026):

| Metric | Test 1 | Test 2 |
|---|---:|---:|
| Orders created | 5 | 20 |
| Riders | 5 | 10 |
| Orders assigned | 5 | 20 |
| Orders delivered | 5 | 20 |
| Double assignments | 0 | 0 |
| Capacity violations | 0 | 0 |
| Maximum rider capacity observed | 2 | 2 |
| P50 assignment time | 2.177 s | 8.799 s |
| P95 assignment time | 2.379 s | 12.976 s |
| Total execution time | 8.12 s | 23.95 s |

Both live simulations passed. These are small-scale functional
tests, not production-scale benchmarks. Render Free may sleep
during inactivity and does not guarantee continuous availability.


The evaluator needs an externally reachable URL, not localhost. The Dockerfile and `deploy/compose.yaml` prepare an HTTPS deployment on a Docker-capable Linux VM. Hosting an API, Celery worker, PostgreSQL and Redis requires those services or equivalent managed instances.

1. Provision accessible VM/hosting and a domain DNS record pointing to the VM.
2. Install Docker and Compose, allow inbound web ports 80 and 443, clone your public repository.
3. Create a private `.env` from .env.example; generate independent long random credentials. For the deploy-specific stack add PUBLIC_DOMAIN and POSTGRES_PASSWORD and put the same password into DATABASE_URL. Use a hex PostgreSQL password to avoid URI encoding problems.
4. Set:

| Variable | Evaluation setting |
|---|---|
| DATABASE_URL | postgresql+psycopg://tomato:YOUR_RANDOM_DB_PASSWORD@db:5432/tomato |
| POSTGRES_PASSWORD | same random DB password |
| REDIS_URL | redis://redis:6379/0 |
| JWT_SECRET | securely generated stable random secret |
| EVAL_ENABLED | true |
| WEBHOOK_SECRET | whsec_aiopen_r2_test |
| PUBLIC_DOMAIN | your real DNS hostname |
| OFFER_TIMEOUT_SECONDS | 30 |
| LOCATION_OFFLINE_SECONDS | 60 |
| DISPATCH_RADIUS_KM | 5 |

```bash
docker compose --env-file .env -f deploy/compose.yaml up -d --build
docker compose --env-file .env -f deploy/compose.yaml ps
```

Caddy terminates HTTPS and proxies SSE without buffering; its certificates require a properly configured hostname and reachable ports. The DB and Redis are private to the Compose network and not published publicly. Check `https://YOUR_DOMAIN/health` and `https://YOUR_DOMAIN/docs`, then run the simulator against the live URL from your local computer. Submit the public repository URL and deployed API URL. The assignment says links lock on submission, so test the live URL from an incognito window first. Use an always-on host independent of the development laptop and keep API, worker, database, Redis, and DNS/TLS available until 31 January 2027. Do not rely on a temporary laptop tunnel, a service that sleeps during evaluation, or an unverified free trial. Confirm hosting expiry and resource availability before submission.

The deploy template assumes VM access and working DNS. Do not expose this mock evaluation system to real customers: the evaluation hook issues test credentials and the payment secret is deliberately public per assignment. Disable the hook, rotate secrets, integrate a real provider and real refunds before genuine use.

### Alternative: free-tier Render demo

For a zero-budget evaluation demo, a Render Free Docker web service can run the API,
an independent Celery solo worker and a separate Celery Beat scheduler under
`python -m scripts.render_start`. Dispatch is still queue-driven, outside HTTP
requests. PostgreSQL remains external, and the Redis broker and location index
remain external. The local Docker Compose configuration is unchanged.

1. Provision free Supabase PostgreSQL and a Render Free Key Value instance in
   Singapore. Keep the Redis instance private and set its eviction policy to
   `noeviction`. Use Supabase's shared **Session pooler** URI (port 5432, IPv4
   compatible), with the database password URL-encoded if necessary.
2. Create a Render **Web Service** from this repository, branch `main`, Docker
   runtime, region Singapore, Free compute. Use the root Dockerfile. Under
   advanced settings set Docker Command to `python -m scripts.render_start`
   and Health Check Path to `/health`.
3. Set the following environment variables privately in the Render dashboard:

| Variable | Value |
|---|---|
| DATABASE_URL | `postgresql+psycopg://postgres.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres?sslmode=require&connect_timeout=10` (use the actual Supabase session connection URI) |
| REDIS_URL | Render Key Value internal Redis URL |
| JWT_SECRET | private, persistent random secret |
| EVAL_ENABLED | true |
| WEBHOOK_SECRET | whsec_aiopen_r2_test |
| DB_POOL_SIZE | 6 |
| DB_MAX_OVERFLOW | 2 |
| REDIS_MAX_CONNECTIONS | 12 |
| CELERY_BROKER_POOL_LIMIT | 3 |

   Render provides PORT automatically. Keep the default 30-second offer timeout and
   60-second offline threshold. No external AI API key is required; the offline
   grounded support tool remains active. Never commit real secrets.

4. Deploy, check logs for all three processes, and open the public service /health
   and /docs endpoints in incognito. /health checks PostgreSQL, not dispatch
   readiness: exercise the full paid order lifecycle and remote simulator before
   submission. See section 5. The startup supervisor exits if a child process
   unexpectedly exits so the host can restart the service.

This is a constrained demo topology, not an always-on deployment. Render Free
web services sleep after 15 minutes without inbound traffic (the API, worker and
scheduler all stop), Redis Free has no persistence, and Supabase can pause inactive
Free databases. Cold starts, resource limits, provider downtime and the 750-hour
workspace monthly allowance may affect evaluation. No guarantee is made of
continuous availability through Jan 31 or of reproducing local load results on
this small host. Use an always-on hosting option if strict uninterrupted
availability is required, or confirm these limitations are acceptable to the
organizer before locking the submission URL. See official
[Render Free limits](https://render.com/docs/free),
[Supabase database connectivity](https://supabase.com/docs/guides/database/connecting-to-postgres)
and [Supabase free project pausing](https://supabase.com/docs/guides/platform/free-project-pausing).

The new supervisor's two process tests and syntax checks passed in isolation.
The hosted API/worker was validated in 5- and 20-order simulations on 23 December and a 5-order simulation with bonuses enabled on 24 December. These are functional tests, not a hosted 300-order benchmark.

## 8. Requirements matrix

See EVALUATION_CHECKLIST.md for a line-by-line audit of the exact original brief.

| Requirement | Implementation |
|---|---|
| M1 | JWT, role/ownership checks, admin operator CLI, validation, uniform error response |
| M2 | Prepayment/paid state gate, legal transitions, conflicting-key rejection and unique idempotency keys |
| M3 | SQL UPSERT, Redis GEO and 60-second last-seen filter |
| M4 | Durable queue + Celery, two partial unique indexes, transactional reservations and expiry/retry |
| M5 | Authenticated SSE, changing location/status/ETA, offline handling |
| M6 | Raw HMAC, timestamp window, amount check and idempotent payment events |
| M7 | Read-only tool-grounded order agent, offline ML intent classification, optional LLM function routing, and admin delay reports |
| G1 | Live HTTP integration tests against PostgreSQL and Celery |
| G2 | 200-order/100-rider simulator, configurable 300-order evaluation run |
| Bonus | Redis-backed rate limits, compatible two-order route batching and surge-aware rider assignment; see BONUS.md |

### Scope and limitations

A single city demo: PostgreSQL-backed coordination and SQL snapshot streaming are straightforward and observable. For production, add schema migrations (the development app uses create_all and index creation), durable event history / reconnect replay, metrics and alerting, road-network routing, secure real payment/refund processing, a hashed request representation if adding non-price order metadata, and stronger secret management. Optional compatible two-order route planning and surge-aware radius expansion are implemented and tested; neither is production traffic routing or pricing. The PostgreSQL validation results are in TEST_RESULTS.md and load-results.json. The alternative Docker/HTTPS VM template has not been independently deployed; the Render HTTPS demo has been exercised.


## 9. AI usage log

This is an AI-assisted implementation. The log records the observed development and validation work honestly; it is not a claim that all source code was authored without AI. The applicant should review the code and be able to explain the design, tests and trade-offs before certifying the submission.

| Date (IST) | Tool | Assistance and verification |
|---|---|---|
| 21 December 2026 | ChatGPT | Discussed the brief, initial FastAPI backend approach and assistance with local setup. |
| 22 December 2026 | ChatGPT | Reviewed the supplied PostgreSQL/Redis/Celery project; generated and refactored substantial backend code, concurrency/timeout handling, payment verification, tracking, support tools, test suites, simulator, CI configuration and deployment documentation. Ran validation against real PostgreSQL, Redis and Celery services. |
| 22 December 2026 | Applicant, with ChatGPT guidance | Installed and ran the Docker stack on Windows, exercised the order lifecycle and tracking via Swagger/PowerShell, and ran the final version's API tests, live integration tests and 300-order simulator. The final local run reported 14 passing tests, 300 deliveries, zero double assignments and zero capacity violations in 104.32 seconds. |
| 23 December 2026 | ChatGPT | Rechecked the full brief, source archive, and test output; prepared the separate architectural documentation, test-login instructions, submission requirements and this disclosure. |
| 23 December 2026 | ChatGPT | Prepared the optional low-cost Render deployment supervisor, configurable PostgreSQL/Redis pools and two process-management regression tests; both process tests passed. Hosted health, Swagger documentation and 5-order and 20-order simulations were subsequently verified successfully. |
| 24 December 2026 | ChatGPT and applicant | Added dashboard, route batching, surge-aware dispatch and tests; applicant ran local and hosted tests. See FRONTEND.md and BONUS.md. |
| 25 December 2026 | ChatGPT and applicant | Expanded CI to both dispatch modes and generated read-only verification and tests; applicant verified both CI jobs and local/hosted checks. See RELIABILITY.md. |
| 26 December 2026 | ChatGPT and applicant | Reviewed submission evidence, reconciled stale documentation and recorded a fresh hosted 10/10 check. No runtime application changes. |

Runtime AI in the project is distinct from development assistance: a local supervised intent classifier routes narrow support questions to authenticated read-only tools; optional OpenAI model function routing is disabled unless an API key is provided. The actual answers use recorded status, location and ETA; no model-generated status is trusted. The external model path was protocol-tested using a mock, not a live provider call. Any further AI-assisted changes, deployment debugging, or tests should be recorded here as they occur.

## 10. Final submission checks

- [ ] Create the public GitHub repository after 21 December 2026, 12:00 AM IST; preserve truthful, real work history across the submission days.
- [ ] Confirm README.md, ARCHITECTURE.md, .env.example, tests and simulator appear in the repository.
- [ ] Review staged files and commit history for private secrets. The public mock webhook secret is intentionally specified by the evaluator.
- [x] Deploy the test API with EVAL_ENABLED=true and the required mock secret.
- [x] Verify public dashboard in incognito, health/docs and remote simulator. Repeat final verification before submission.
- [ ] Arrange hosting to remain online through 31 January 2027.
- [ ] Confirm the organizer permits the disclosed AI assistance, and only make the authorship/understanding declaration if it is accurate.
- [ ] Submit the public repository link, verified live link, and honest three-line description by 27 December 2026, 11:59 PM IST.

Public hosting has been accessed and functionally tested by the applicant; the official evaluator has not been run. Render Free does not guarantee uninterrupted availability. Links are locked after submission.

## Evaluation dashboard - 24 December 2026

The responsive frontend provides order creation, mock payments,
restaurant operations, rider assignment, live tracking and support.

Local validation: 12 automated tests passed. The desktop browser
workflow completed successfully, including delivery, support
responses and idempotent order retries.

See [FRONTEND.md](FRONTEND.md) for usage, limitations and AI assistance disclosure.


## Bonus features

- Compatible two-order route batching.
- Surge-aware rider assignment.
- Redis-backed rate limiting.
- Authenticated rider route recommendations.

Local integration and backward compatibility tests passed.
See [BONUS.md](BONUS.md) for implementation, configuration,
test results, limitations and AI assistance disclosure.


## Deployment reliability

A read-only deployment checker and expanded CI workflow verify
the public API contract, dashboard, authentication and both bonus modes.
See [RELIABILITY.md](RELIABILITY.md) for instructions and test results.

## Final evaluator hardening — 26 December 2026

The nearest eligible rider takes priority even with route batching enabled. Replayed mock payment events return 409 without a second payment effect. The simulator now races two accepts and reports median and nearest-rank p95; the public checker verifies the mandatory signature header. See [FINAL_HARDENING.md](FINAL_HARDENING.md) for changes, validation scope and remaining hosting/load gates. ChatGPT assisted with these source, regression test and documentation changes; deployment and integration results must be recorded after actual execution.
