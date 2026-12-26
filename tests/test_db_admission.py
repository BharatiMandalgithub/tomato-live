"""Admission regressions: no connection-limit increases or workload changes."""
import asyncio
import threading
import time

import pytest

from app.db_admission import DatabaseAdmission, DatabaseAdmissionMiddleware


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def scope(path="/api/orders", method="GET"):
    return {"type": "http", "path": path, "method": method}


async def unused(*args):
    pass


def test_64_requests_wait_asynchronously_health_and_static_remain_available():
    async def scenario():
        admission = DatabaseAdmission(8)
        unblock = asyncio.Event()
        entered = asyncio.Event()
        peak = active = completed = 0
        health = static = False

        async def endpoint(s, receive, send):
            nonlocal peak, active, completed, health, static
            if s["path"] == "/health":
                health = True
                return
            if s["path"] == "/docs":
                static = True
                return
            active += 1
            peak = max(peak, active)
            if active == 7:
                entered.set()
            try:
                await unblock.wait()
                completed += 1
            finally:
                active -= 1

        app = DatabaseAdmissionMiddleware(endpoint, admission)
        requests = [asyncio.create_task(app(scope(), unused, unused)) for _ in range(64)]
        await entered.wait()
        await app(scope("/health"), unused, unused)
        await app(scope("/docs"), unused, unused)
        assert health and static and active == 7
        unblock.set()
        await asyncio.gather(*requests)
        assert (peak, completed, active) == (7, 64, 0)
    run(scenario())


def test_single_connection_health_shares_same_permit():
    async def scenario():
        admission = DatabaseAdmission(1)
        regular, health = admission.slots()
        assert regular is health
        assert regular is admission.slots()[0]
        async with regular:
            assert health.locked()
        assert not health.locked()
    run(scenario())


def test_request_permit_survives_response_start_until_cleanup():
    async def scenario():
        admission = DatabaseAdmission(2)
        sent = asyncio.Event()
        cleaned = asyncio.Event()
        next_entered = asyncio.Event()

        async def endpoint(s, receive, send):
            if s["path"] == "/api/next":
                next_entered.set()
                return
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json")]})
            sent.set()
            await cleaned.wait()

        app = DatabaseAdmissionMiddleware(endpoint, admission)
        first = asyncio.create_task(app(scope(), unused, unused))
        await sent.wait()
        second = asyncio.create_task(app(scope("/api/next"), unused, unused))
        await asyncio.sleep(0)
        assert not next_entered.is_set()
        cleaned.set()
        await asyncio.gather(first, second)
        assert next_entered.is_set()
    run(scenario())


def test_sse_releases_initial_slot_snapshot_is_bounded_and_stream_stays_open():
    async def scenario():
        admission = DatabaseAdmission(2)
        snapshot_started = asyncio.Event()
        snapshot_finished = asyncio.Event()
        finish = asyncio.Event()
        other_entered = asyncio.Event()

        async def endpoint(s, receive, send):
            if s["path"] == "/api/other":
                other_entered.set()
                return
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream; charset=utf-8")]})
            async with admission.snapshot_slot():
                snapshot_started.set()
                await snapshot_finished.wait()
            await finish.wait()

        app = DatabaseAdmissionMiddleware(endpoint, admission)
        stream = asyncio.create_task(app(scope("/api/orders/123/track"), unused, unused))
        await snapshot_started.wait()
        other = asyncio.create_task(app(scope("/api/other"), unused, unused))
        await asyncio.sleep(0)
        assert not other_entered.is_set()
        snapshot_finished.set()
        await other
        assert other_entered.is_set() and not stream.done()
        finish.set()
        await stream
        regular, _ = admission.slots()
        async with regular:
            assert regular.locked()
    run(scenario())


@pytest.mark.parametrize("status,content_type", [(401, b"text/event-stream"), (200, b"application/json")])
def test_failed_or_non_stream_tracking_response_does_not_release_early(status, content_type):
    async def scenario():
        admission = DatabaseAdmission(2)

        async def endpoint(s, receive, send):
            await send({"type": "http.response.start", "status": status,
                        "headers": [(b"content-type", content_type)]})
            assert admission.slots()[0].locked()

        await DatabaseAdmissionMiddleware(endpoint, admission)(
            scope("/api/orders/123/track"), unused, unused)
        assert not admission.slots()[0].locked()
    run(scenario())


def test_exception_active_cancellation_and_waiting_cancellation_return_permit():
    async def scenario():
        admission = DatabaseAdmission(2)
        entered = asyncio.Event()

        async def endpoint(s, receive, send):
            if s["path"] == "/api/error":
                raise ValueError("failure")
            entered.set()
            await asyncio.Event().wait()

        app = DatabaseAdmissionMiddleware(endpoint, admission)
        with pytest.raises(ValueError):
            await app(scope("/api/error"), unused, unused)
        active = asyncio.create_task(app(scope(), unused, unused))
        await entered.wait()
        waiting = asyncio.create_task(app(scope(), unused, unused))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert admission.slots()[0].locked()
        active.cancel()
        with pytest.raises(asyncio.CancelledError):
            await active
        assert not admission.slots()[0].locked()
    run(scenario())


def test_real_fastapi_sync_dependencies_complete_with_tiny_pool_and_64_requests():
    """Model auth retaining its connection across dependency/handler threads."""
    from anyio import to_thread
    from fastapi import Depends, FastAPI
    from httpx import ASGITransport, AsyncClient

    async def scenario():
        limiter = to_thread.current_default_thread_limiter()
        previous = limiter.total_tokens
        limiter.total_tokens = 4
        pool = threading.BoundedSemaphore(3)
        lock = threading.Lock()
        active = peak = 0
        app = FastAPI()
        app.add_middleware(DatabaseAdmissionMiddleware, admission=DatabaseAdmission(3))

        def db():
            nonlocal active, peak
            # A regression must fail rather than hang indefinitely.
            assert pool.acquire(timeout=1), "admitted request waited for a connection"
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                yield object()
            finally:
                with lock:
                    active -= 1
                pool.release()

        def auth(session=Depends(db)):
            time.sleep(.003)
            return session

        @app.get("/api/check")
        def check(user=Depends(auth), session=Depends(db)):
            assert user is session
            time.sleep(.003)
            return {"ok": True}

        @app.get("/health")
        def health(session=Depends(db)):
            return {"ok": True}

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                responses = await asyncio.gather(
                    *(client.get("/api/check") for _ in range(64)), client.get("/health"))
            assert all(r.status_code == 200 and r.json() == {"ok": True} for r in responses)
            assert 1 <= peak <= 3
            assert active == 0
        finally:
            limiter.total_tokens = previous
    run(scenario())


def test_actual_api_pool_timeout_returns_retryable_error(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import TimeoutError
    from app.main import app
    from app.database import get_db

    def exhausted():
        raise TimeoutError("private connection details")

    monkeypatch.setitem(app.dependency_overrides, get_db, exhausted)
    response = TestClient(app).get("/health")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert response.json() == {"error": {"code": 503, "message": "Temporary database error; retry"}}
