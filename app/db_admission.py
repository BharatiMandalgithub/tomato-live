"""Bound database-consuming HTTP requests before they enter sync dependencies.

One permit corresponds to at most one checked-out connection. Auth and route
dependencies share a Session; the webhook and each SSE snapshot own a Session.
The worker has a separate process and pool.
"""
import asyncio
import threading
from contextlib import asynccontextmanager
from weakref import WeakKeyDictionary


class DatabaseAdmission:
    def __init__(self, capacity: int):
        if capacity < 1:
            raise ValueError("Database admission capacity must be positive")
        self.capacity = capacity
        self._slots = WeakKeyDictionary()
        self._lock = threading.Lock()

    def slots(self):
        # Uvicorn uses one loop per process. TestClient can create new loops.
        loop = asyncio.get_running_loop()
        with self._lock:
            slots = self._slots.get(loop)
            if slots is None:
                regular = asyncio.BoundedSemaphore(max(1, self.capacity - 1))
                health = asyncio.BoundedSemaphore(1) if self.capacity > 1 else regular
                slots = (regular, health)
                self._slots[loop] = slots
            return slots

    @asynccontextmanager
    async def snapshot_slot(self):
        regular, _ = self.slots()
        async with regular:
            yield


class DatabaseAdmissionMiddleware:
    """Pure ASGI: retain admission until dependency cleanup, except SSE.

    The tracking handler explicitly closes its authentication Session before
    returning the stream. Subsequent snapshots independently borrow permits.
    """

    def __init__(self, app, admission: DatabaseAdmission):
        self.app = app
        self.admission = admission

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        # Include slash redirects, trailing slashes and mounted API roots.
        if path.rstrip("/") != "/health" and not (
            path == "/api" or path.startswith("/api/")
        ):
            return await self.app(scope, receive, send)

        regular, health = self.admission.slots()
        permit = health if path.rstrip("/") == "/health" else regular
        track = (
            scope.get("method") == "GET"
            and path.startswith("/api/orders/")
            and path.endswith("/track")
            and len(path.split("/")) == 5
        )
        await permit.acquire()
        held = True

        def release():
            nonlocal held
            if held:
                held = False
                permit.release()

        async def send_message(message):
            if track and message["type"] == "http.response.start" and message["status"] == 200:
                if any(
                    name.lower() == b"content-type"
                    and value.split(b";", 1)[0].strip().lower() == b"text/event-stream"
                    for name, value in message.get("headers", [])
                ):
                    # The tracking route closed its initial Session already.
                    release()
            await send(message)

        try:
            await self.app(scope, receive, send_message)
        finally:
            release()
