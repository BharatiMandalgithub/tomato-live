# Architecture — Tomato Live v2.1.0

## Overview

Tomato Live is a modular Python/FastAPI backend for the one-city food dispatch problem. The application uses PostgreSQL for authoritative transactional state, Redis for a geographic index, broker and rate limits, a Celery worker and Beat scheduler for asynchronous dispatch, and Server-Sent Events (SSE) for authenticated live tracking. The worker and API share code and data, but run in distinct processes. A same-origin responsive evaluation dashboard exercises the authenticated APIs with synthetic data. It is not a production consumer platform.

The design targets correctness first: neither the creation of an offer nor acceptance occurs without atomic checks, and the HTTP status update never performs dispatch selection itself.

## 1. Component diagram

```mermaid
flowchart LR
    Customer[Customer] -->|REST JWT| API[FastAPI API]
    Restaurant[Restaurant] -->|REST JWT| API
    Rider[Rider] -->|Location and offer API| API
    Provider[Mock payment provider] -->|Signed raw webhook| API
    Admin[Admin] -->|JWT / delay reports| API
    API -->|Transactions and snapshots| PG[(PostgreSQL)]
    API -->|GEO and rate limit| Redis[(Redis)]
    API -->|READY + dispatch job commit| PG
    Beat[Celery Beat] -->|Periodic wakeup| Redis
    Redis -->|Task queue| Worker[Celery dispatch worker]
    Worker -->|Read due jobs, lock order and rider| PG
    Worker -->|Candidate GEO search| Redis
    API -->|Read snapshots| SSE[SSE tracking stream]
    SSE -->|Status, position, ETA| Customer
    API --> Support[Grounded support agent]
    Support -->|fetch_order and classify_delay| PG
```

### Module responsibilities

| Module | Responsibility |
|---|---|
| `app/main.py` | REST and SSE endpoints, exception envelopes, payment handling, state changes and acceptance |
| `app/security.py` | JWT signing, verified user lookup, role and ownership enforcement, request limits |
| `app/schemas.py` | Request validation, aliases for location/order payloads, documented response contracts |
| `app/models.py`, `app/database.py` | SQLAlchemy models, constraints, indexes, transactions, session setup |
| `app/dispatch.py` | Durable dispatch job queue, spatial ranking, rider reservations, offer expiry and retries |
| `app/tasks.py` | Celery Beat and worker sweeps; due jobs are processed outside HTTP requests |
| `app/redis_client.py` | Redis geographic index, fixed-window rate limits, optional event notifications |
| `app/tracking.py` | Authoritative tracking snapshots, freshness and ETA calculation |
| `app/support.py`, `app/support_intent.py`, `app/support_model.py` | Authenticated read tools, offline intent model, optional model tool routing and delay evidence |
| `app/actors.py`, `app/admin.py` | Evaluation actor provision and operator-only actor/admin CLI |
| `scripts/client.py`, `scripts/simulate.py` | Signing helpers and real API traffic simulator |

## 2. Data model

```mermaid
erDiagram
    USERS ||--o| ACTOR_LOCATIONS : has
    USERS ||--o| RIDER_LOCATIONS : reports
    USERS ||--o{ ORDERS : places
    USERS ||--o{ ORDERS : fulfills_as_restaurant
    USERS o|--o{ ORDERS : assigned_rider
    USERS ||--o{ OFFERS : receives
    ORDERS ||--o{ OFFERS : generates
    ORDERS ||--o| DISPATCH_JOBS : queues
    ORDERS ||--o{ PAYMENT_EVENTS : records
    ORDERS ||--o{ DELAY_REPORTS : classified
    USERS {
        string id PK
        string role
        int capacity
        int active_load
        int token_version
        boolean is_active
    }
    ACTOR_LOCATIONS {
        string actor_id PK,FK
        float lat
        float lng
    }
    RIDER_LOCATIONS {
        string rider_id PK,FK
        float lat
        float lng
        datetime updated_at
    }
    ORDERS {
        string id PK
        string customer_id FK
        string restaurant_id FK
        string rider_id FK
        string status
        float total
        boolean paid
        string idempotency_key
        float pickup_lat
        float pickup_lng
        float dropoff_lat
        float dropoff_lng
    }
    OFFERS {
        string id PK
        string order_id FK
        string rider_id FK
        string status
        datetime expires_at
        datetime created_at
    }
    DISPATCH_JOBS {
        string order_id PK,FK
        datetime due_at
    }
    PAYMENT_EVENTS {
        string id PK
        string order_id FK
        datetime processed_at
    }
    DELAY_REPORTS {
        int id PK
        string order_id FK
        string reason
        json evidence
        datetime created_at
    }
```

Key invariants:
- `orders(customer_id, idempotency_key)` is unique. Retries return the same order; conflicting payload reuse returns 409.
- A partial unique index allows only one PENDING offer per order; another allows only one ACCEPTED offer per order.
- A dispatch job is identified by order ID, so duplicate scheduling updates one durable due-time record.
- A payment event ID is a primary key; repeated events cannot mutate an order twice. Order row locks and paid flag also block paying an order a second time.
- A rider location is one latest row per rider; updated_at is indexed. Latitude/longitude and active order/offer lookup indexes narrow searches.
- Rider active_load is a display counter. The worker checks actual active orders and valid pending offers under a rider row lock.

## 3. Order and payment flow

```mermaid
stateDiagram-v2
    [*] --> PLACED: new order, payment pending
    PLACED --> ACCEPTED: restaurant after payment
    ACCEPTED --> READY: restaurant
    READY --> PICKED_UP: assigned rider
    PICKED_UP --> DELIVERED: assigned rider
    PLACED --> CANCELLED
    ACCEPTED --> CANCELLED
    READY --> CANCELLED: restaurant or admin
    DELIVERED --> [*]
    CANCELLED --> [*]
```

Payment is separate from order status. Signed `payment.succeeded` requests validate HMAC-SHA256 over the original raw body and timestamp, a 300-second freshness window, the exact amount in cents and payment event ID. Signature forgery and staleness return 401; conflicting or already-paid events return 409. An identical valid replay returns HTTP 409, with no second payment effect. The original successful payment is unchanged. Real refunds are not included in the mock.

## 4. Dispatch and acceptance sequence

```mermaid
sequenceDiagram
    participant R as Restaurant
    participant A as API
    participant D as PostgreSQL
    participant W as Celery worker
    participant I as Redis GEO
    participant B as Rider
    R->>A: POST status READY
    A->>D: Lock order, update state + dispatch job
    D-->>A: Commit
    A-->>R: READY response
    Note over W,D: Asynchronous Beat sweep wakes worker
    W->>D: Select due job and lock order
    W->>I: GEOSEARCH nearby riders
    W->>D: Indexed freshness, capacity prefilter and distance ranking
    W->>D: Lock eligible rider, recheck capacity, create offer + deadline
    B->>A: GET offers
    A-->>B: Offer ID / order ID
    B->>A: POST accept
    A->>D: Lock order then rider, check offer deadline and capacity
    alt Within deadline, still eligible
        A->>D: Commit assignment, accepted offer, delete job
        A-->>B: Accepted
    else Expired or unavailable
        A-->>B: 409 conflict
        W->>D: Expire earlier offer, attempt next eligible rider
    end
```

**Double-assignment prevention.** PostgreSQL order row locks serialize worker/acceptance operations on the order. Rider row locks serialize concurrent reservations across different orders. Capacity includes READY/PICKED_UP assignments plus still-valid pending offers; acceptance excludes its own pending reservation from the count. The transaction changes the order and offer together. Partial unique indexes provide an additional database guard. The worker skips locked riders rather than blocking long enough to stall other assignments, so it selects the nearest currently eligible and lockable candidate.

**Timeout handling.** A pending offer has an absolute server-time expiry (30 seconds by default). Acceptance rechecks expiry after locking; a late request returns 409 regardless of whether a Celery sweep already marked it expired. Due jobs persist even when riders are unavailable. Recently expired or rejected riders are temporarily excluded from the next attempt.

**Recovery.** READY and the job are committed atomically, so a Redis or worker interruption does not silently lose dispatch. Beat sweeps the persisted PostgreSQL queue every 0.5 seconds after recovery. PostgreSQL is authoritative, including when Redis GEO is temporarily unavailable. One Beat scheduler per environment is expected.

## 5. Location ingestion and live tracking

Rider clients ping every five seconds; synthetic traffic uses the same endpoint. Every ping performs an indexed PostgreSQL UPSERT (only the latest position, with last-seen comparison) and a Redis GEO pipeline update. Redis GEO narrows candidate lookup; the PostgreSQL bounding-box fallback, freshness checks and exact haversine distance preserve correctness. Last-seen ages over 60 seconds make riders ineligible. For 100 riders, the expected steady ping rate is approximately 20 requests per second.

The authorized customer SSE stream reads short-lived PostgreSQL snapshots at 0.5-second intervals, sends changed status/coordinates/ETA and sends periodic heartbeat comments. It closes after delivery/cancellation; terminal snapshots no longer include the rider's location, avoiding access to later journeys. Offline riders have no reliable ETA. Reconnect gives the latest snapshot; event replay is not implemented.

ETA uses haversine distance, an assumed speed around 21 km/h, and pickup handling time when READY. It changes with rider movement and status; ETA is zero at delivery. It is not a route-aware traffic estimate.

## 6. Grounded support and role safety

The support endpoint verifies the authenticated user's access to the order; `fetch_order` reads its current snapshot, and `classify_delay` derives a category using recorded order/payment/online state and ETA versus the demo promised delivery time. Answers are rendered from these facts, not generated guesses. The offline Naive Bayes intent classifier is trained on a small dataset of support utterances. A configured external model may choose a read-only tool, but cannot select an arbitrary order or generate authoritative status. Admin-only `/api/admin/delays` exposes stored evidence.

JWT claims are validated against database actor state and token version. Role and ownership checks block a customer from changing restaurant/rider state, a restaurant from accessing unrelated orders, and a rider from accepting another rider's offer. Uniform JSON errors, Pydantic validation and Redis rate limits apply to protected requests. Evaluation hook and test webhooks are intentionally public with their specified safeguards; keep them on an isolated evaluation deployment, not a real-payment system.

## 7. Trade-offs and capacity

| Choice | Benefit | Limitation / next step |
|---|---|---|
| PostgreSQL authority + Redis GEO | Durable transactional checks and fast geographic lookup | SQL fallback and exact ranking may cost more in dense areas; profile and partition for a larger fleet |
| Durable due-time queue + Celery Beat | Transactional enqueue and restart recovery | 0.5-second sweep and competing workers can add latency; scale worker resources, track queue age and offer latency |
| Row locks and partial unique indexes | Strong assignment/capacity safety | Contention can skip the closest locked rider; use monitoring and load testing |
| Latest-location storage and indexed UPSERT | Bounded location history and straightforward freshness | No historical path retention; add dedicated location storage if required |
| SSE snapshot polling | Simple reliable latest state over one-way stream | Polling creates database reads; event fanout/replay would be needed at higher subscriber scale |
| Haversine ETA | No mapping-provider dependency, easy to test | No traffic or route estimates |
| Offline intent model | Works without external API credentials, grounded answers | Narrow intent scope; optional external provider route requires live verification |
| Fixed-window rate limits | Cross-process Redis counter, inexpensive | Allows bursts at minute boundary; fails open when Redis unavailable |
| Compose deployment + Caddy | Reproducible API/worker/DB/cache, HTTPS with configured DNS | Host availability, TLS, capacity and external access need live validation |

50,000 orders/day corresponds to approximately 0.58 orders/second averaged over a day; bursts and concurrent tracking matter more than the average. Tests demonstrated 300 synthetic orders and 100 riders under the brief's two-minute limit; they do not prove sustained production throughput. The applicant's laptop completed the simulator in 104.32 seconds (READY-to-accept p95 59.345 seconds); the validation environment completed in 28.43 seconds. Both observed zero double assignments and capacity violations. Public functional simulations now cover 5 and 20 orders. The 300-order results above are local, not hosted.

Optional compatible two-order route batching and surge-aware radius expansion are implemented alongside the Redis rate limiter. See BONUS.md, TEST_RESULTS.md and README.md for configuration, evidence and contracts.

## 8. Evaluation deployment and optional dispatch policies

- **Public demo:** Render Docker runs the API, worker and Beat as distinct supervised child processes. Supabase provides PostgreSQL; Render Key Value provides Redis-compatible cache/broker. Local Compose retains separate services.
- **Batching:** app/bonus_policy.py and app/bonus_dispatch.py evaluate compatible two-order routes including pending reservations. Capacity, online status, pickup precedence, detour and minimum mileage savings are checked; compatibility is rechecked under the rider lock. app/bonus_api.py exposes authenticated route recommendations. Geometry is straight-line, not road routing; recommendations do not enforce a global stop sequence.
- **Surge:** normal-radius dispatch first; bounded expansion under nearby demand/free-slot pressure or prolonged wait without normal slots. Neither surge pricing nor forecasting.
- **Flags:** BONUS_BATCHING_ENABLED and BONUS_SURGE_ENABLED default false and were enabled on the hosted demo. Base concurrency regression tests passed in both modes. No database schema change.
- **Dashboard:** app/web/ presents synthetic customer, restaurant and rider workflow and SSE, with mock payments only.
- **Reliability:** scripts/verify_deployment.py checks public HTTP contracts without creating orders. CI tests both dispatch modes. Observed 58–73 second cold starts are an availability limitation; passing smoke checks do not guarantee worker health or continuous availability through 31 January 2027.

## Dispatch priority and explicit replay rejection

With batching enabled, filter incompatible occupied riders first, then sort eligible riders by pickup distance, marginal route distance and rider ID. A farther compatible batch cannot outrank a nearer eligible rider merely on mileage savings. Equal-distance ties can prefer batching; rider and order row locks, reservations and expiry checks remain unchanged. Replay conflict responses preserve the original payment commit.
