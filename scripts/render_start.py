"""Run independent API, queue worker and scheduler processes on one small host."""
import os
import signal
import subprocess
import sys
import time


def supervise(commands):
    """If any child exits unexpectedly, stop siblings and fail the service."""
    children = []
    shutting_down = False

    def stop_requested(signum, frame):
        nonlocal shutting_down
        shutting_down = True

    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.signal(sig, stop_requested)
    try:
        for name, args, env in commands:
            if shutting_down:
                return 0
            print(f"Starting {name}", flush=True)
            children.append((name, subprocess.Popen(args, env=env)))
        while not shutting_down:
            for name, process in children:
                code = process.poll()
                if code is not None:
                    print(f"{name} exited unexpectedly ({code})", file=sys.stderr, flush=True)
                    return 1
            time.sleep(0.2)
        return 0
    finally:
        for _, process in children:
            if process.poll() is None:
                process.terminate()
        deadline = time.monotonic() + 8
        for _, process in children:
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    # Set smaller defaults only for this deployment path, never for local Compose.
    os.environ.setdefault("DB_POOL_SIZE", "6")
    os.environ.setdefault("DB_MAX_OVERFLOW", "2")
    os.environ.setdefault("REDIS_MAX_CONNECTIONS", "12")
    os.environ.setdefault("CELERY_BROKER_POOL_LIMIT", "3")
    os.environ.setdefault("DISPATCH_POLL_SECONDS", "1")
    os.environ.setdefault("DISPATCH_SWEEP_WORKERS", "2")

    from app.config import settings
    from app.database import engine, initialize_database

    # Fail early if required external infrastructure is unavailable.
    initialize_database()
    engine.dispose()
    from app.redis_client import get_redis
    client = get_redis()
    try:
        client.ping()
    finally:
        client.connection_pool.disconnect()

    base = os.environ.copy()
    worker_env = {**base, "DB_POOL_SIZE": "2", "DB_MAX_OVERFLOW": "0",
                  "REDIS_MAX_CONNECTIONS": "4"}
    beat_env = {**base, "DB_POOL_SIZE": "1", "DB_MAX_OVERFLOW": "0",
                "REDIS_MAX_CONNECTIONS": "2"}
    celery = [sys.executable, "-m", "celery", "-A", "app.tasks.celery"]
    return supervise([
        ("dispatch worker", celery + ["worker", "--pool=solo", "--concurrency=1",
                                     "--loglevel=INFO", "-Q", settings.dispatch_queue_name],
         worker_env),
        ("dispatch scheduler", celery + ["beat", "--loglevel=WARNING",
                                         "--schedule=/tmp/tomato-render-beat"], beat_env),
        ("API", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0",
                 "--port", os.environ.get("PORT", "8000"), "--workers", "1"], base),
    ])


if __name__ == "__main__":
    raise SystemExit(main())
