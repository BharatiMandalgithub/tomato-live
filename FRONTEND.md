# Tomato Live evaluation dashboard

The homepage (`/`) serves a responsive, same-origin demo console. `/docs`, `/health`, and the existing `/api/*` paths are unchanged. The Dockerfile already copies `app/`, so no infrastructure, build command, environment variable, or package changes are needed.

## Run locally

From the repository root (using the existing `.env` and Docker Desktop):

```powershell
docker compose up -d --build
Invoke-RestMethod http://localhost:8000/health
docker compose exec api python -m pytest -q tests/test_api.py tests/test_render_start.py tests/test_dashboard.py
```

Open `http://localhost:8000/` in a browser. For the live deployment, open `https://tomato-live-9tcp.onrender.com/` after Render deploys the new commit.

## Demonstrate the order lifecycle

1. Click **Create demo actors**. The existing evaluation hook creates one synthetic customer, restaurant and rider (capacity 2). This requires `EVAL_ENABLED=true`.
2. Choose an order total and click **Create order**. The dashboard generates an idempotency key. **Retry same order** checks that repeating the original request returns the same order ID.
3. Click **Simulate payment**. This signs the mock webhook first using browser Web Crypto and the public assignment test key (`whsec_aiopen_r2_test`). No actual payment is made. It works only on HTTPS or localhost and with the matching evaluation key.
4. Click **Accept order**, then **Mark ready**. The restaurant's JWT authorizes these requests. The actual dispatch worker creates an offer asynchronously.
5. Wait for an offer, then click **Accept offer** before it expires. The dashboard only accepts an offer for its own current order. If the order goes to another online evaluation rider, the interface reports that assignment instead of impersonating that rider; cancel and retry if necessary.
6. Click **Confirm pickup**, **Simulate movement** (each press advances a synthetic coordinate by 25%), and **Mark delivered**. While the order is active, the dashboard sends periodic rider pings. The live tracking panel consumes authenticated SSE using fetch and displays backend state, location, and ETA. The schematic coordinate plot is not a real road map or navigation system.
7. Ask the support assistant `Where is my order?` or `Why is it late?`. Responses are the existing backend's grounded support results.
8. After delivery or cancellation, reset starts a new demo. Reset does not delete database records. Closing/reloading the page clears the in-memory JWTs and stops dashboard activity; complete or cancel an active demo before leaving.

Only the initial page/asset serving routes were added to the backend. This is an evaluation-only single-order dashboard, not a production multi-user consumer website. It does not store tokens in browser storage, add login bypasses, expose private configuration, or change assignment API routes. The test payment key is intentionally public for the evaluation system, not a production credential. Keep real webhook secrets server-side. Use an isolated environment for benchmarking; concurrent evaluation users may compete for riders.

## Validation

- Python syntax compilation and JavaScript syntax check passed on 24 December 2026.
- `node tests/frontend_mock.cjs` (Node 18+; built-in modules only) passed against a local mock HTTP API with a minimal DOM fixture: actor creation, order placement, signed webhook, idempotency, worker-offer response, authenticated SSE, state transitions, location update, support, terminal delivery and reset. This exercises the JavaScript requests and state, not a real browser or production worker.
- `tests/test_dashboard.py` checks the static routes, unchanged required OpenAPI paths and unauthenticated request protection. Run it with the API and Render-start tests using Docker as above.
- Subsequent applicant validation on 24 December completed the desktop browser workflow both locally and in a hosted incognito session, including delivery; local support and idempotency checks passed. The 12-test API/supervisor/dashboard suite passed. This is desktop functional validation, not exhaustive device/browser coverage. The free deployment still cannot guarantee always-on availability or large-scale performance.

## AI assistance disclosure — 24 December 2026

ChatGPT generated the evaluation dashboard HTML, CSS and JavaScript, same-origin serving routes, documentation and frontend regression tests. It executed the syntax checks and mock HTTP workflow test described above. This is development assistance, distinct from the runtime support classifier. The submitter should review, test, understand and accurately disclose this work, and confirm the assignment permits the extent of AI assistance.

## Payment replay recovery

The payment endpoint rejects duplicate events with 409. If a response is lost and the user retries, the dashboard refreshes the authenticated order and only treats the conflict as success when its actual payment status is PAID. The normal successful payment path is unchanged.
