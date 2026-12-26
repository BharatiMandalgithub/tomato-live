"""Regression checks for reduced SQL work and bounded sweep concurrency."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app import bonus_dispatch, dispatch, tasks
from app.database import Base
from app.models import DispatchJob, Offer, Order, OrderStatus, RiderLocation, Role, User

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        session.add_all([
            User(id="customer", role=Role.customer),
            User(id="restaurant", role=Role.restaurant),
            User(id="rider", role=Role.rider, capacity=2),
            User(id="other", role=Role.rider, capacity=2),
        ])
        session.commit()
        yield session
    engine.dispose()


def make_order(order_id, state=OrderStatus.READY, rider_id=None):
    return Order(id=order_id, customer_id="customer", restaurant_id="restaurant",
                 status=state, total=100, pickup_lat=18.52, pickup_lng=73.85,
                 dropoff_lat=18.53, dropoff_lng=73.86, rider_id=rider_id,
                 idempotency_key=order_id, paid=True, created_at=NOW, updated_at=NOW)


def make_offer(offer_id, order_id, expiry, status="PENDING", rider_id="rider"):
    return Offer(id=offer_id, order_id=order_id, rider_id=rider_id,
                 status=status, created_at=NOW-timedelta(seconds=30),
                 expires_at=expiry)


def test_authoritative_load_is_one_select_including_expiry_and_exclusion(db):
    db.add_all([
        make_order("ready", rider_id="rider"),
        make_order("picked", OrderStatus.PICKED_UP, "rider"),
        make_order("delivered", OrderStatus.DELIVERED, "rider"),
        make_order("cancelled", OrderStatus.CANCELLED, "rider"),
        make_order("other-order", OrderStatus.READY, "other"),
        *(make_order(k) for k in ("new", "expired", "at-deadline", "rejected", "other-reservation")),
    ])
    db.commit()
    db.add_all([
        make_offer("live", "new", NOW+timedelta(seconds=10)),
        make_offer("expired", "expired", NOW-timedelta(seconds=1)),
        make_offer("deadline", "at-deadline", NOW),
        make_offer("rejected", "rejected", NOW+timedelta(seconds=5), "REJECTED"),
        make_offer("other", "other-reservation", NOW+timedelta(seconds=5), rider_id="other"),
    ])
    db.commit()
    statements = []
    def count_statement(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(db.bind, "before_cursor_execute", count_statement)
    try:
        assert dispatch.rider_load(db, "rider", NOW) == (2, 3)
        assert len(statements) == 1
        statements.clear()
        assert dispatch.rider_load(db, "rider", NOW, excluding="live") == (2, 2)
        assert len(statements) == 1
    finally:
        event.remove(db.bind, "before_cursor_execute", count_statement)


def test_lazy_batch_rating_skips_farther_routes_and_keeps_ties(monkeypatch):
    candidates = [(1., "z", 18.52, 73.85, 1), (1., "a", 18.52, 73.85, 1),
                  (2., "far", 18.53, 73.86, 1)]
    monkeypatch.setattr(bonus_dispatch, "workloads",
                        lambda *args: defaultdict(list))
    visited = []
    def shortest(origin, orders):
        visited.append(origin)
        return SimpleNamespace(distance_km=1.)
    monkeypatch.setattr(bonus_dispatch, "shortest_route", shortest)
    ranked = bonus_dispatch.rank_for_batch(None, make_order("incoming"), candidates, NOW)
    assert next(ranked) == "a"
    assert next(ranked) == "z"
    assert len(visited) == 2
    assert list(ranked) == ["far"]
    assert len(visited) == 3


def test_lazy_batch_skips_incompatible_nearer_rider(monkeypatch):
    candidates = [(1., "near", 18.52, 73.85, 1), (2., "far", 18.53, 73.86, 2)]
    owned = defaultdict(list)
    owned["near"].append(bonus_dispatch.route_order(make_order("owned")))
    monkeypatch.setattr(bonus_dispatch, "workloads", lambda *args: owned)
    monkeypatch.setattr(bonus_dispatch, "plan_pair", lambda *args: None)
    assert list(bonus_dispatch.rank_for_batch(None, make_order("incoming"), candidates, NOW)) == ["far"]


def test_surge_pass_excludes_attempted_normal_riders(monkeypatch):
    monkeypatch.setattr(dispatch.settings, "bonus_batching_enabled", True)
    monkeypatch.setattr(dispatch.settings, "bonus_surge_enabled", True)
    monkeypatch.setattr(dispatch.settings, "dispatch_radius_km", 5)
    monkeypatch.setattr(dispatch.settings, "bonus_surge_min_orders", 2)
    monkeypatch.setattr(dispatch.settings, "bonus_surge_min_ratio", 1.5)
    monkeypatch.setattr(dispatch.settings, "bonus_surge_radius_multiplier", 1.5)
    monkeypatch.setattr(dispatch.settings, "bonus_surge_max_radius_km", 8)
    near = (1., "near", 18.52, 73.85, 1)
    far = (6., "far", 18.56, 73.89, 1)
    monkeypatch.setattr(dispatch, "candidate_riders",
                        lambda db, order, now, radius=None, details=False:
                            [near] if radius is None else [near, far])
    monkeypatch.setattr(dispatch, "nearby_backlog", lambda *args: 10)
    monkeypatch.setattr(dispatch, "rank_for_batch",
                        lambda db, order, rows, now: (row[1] for row in rows))
    passes = dispatch.candidate_passes(None, make_order("incoming"), NOW)
    assert list(next(passes)) == ["near"]
    assert list(next(passes)) == ["far"]
    assert list(passes) == []


def test_offer_window_starts_at_actual_issuance(db, monkeypatch):
    monkeypatch.setattr(dispatch.settings, "bonus_batching_enabled", False)
    monkeypatch.setattr(dispatch.settings, "bonus_surge_enabled", False)
    monkeypatch.setattr(dispatch.settings, "offer_timeout_seconds", 30)
    monkeypatch.setattr(dispatch.settings, "location_offline_seconds", 60)
    clock = iter([NOW, NOW+timedelta(seconds=10), NOW+timedelta(seconds=12)])
    monkeypatch.setattr(dispatch, "now_utc", lambda: next(clock))
    monkeypatch.setattr(dispatch, "candidate_riders", lambda *args, **kwargs: ["rider"])
    monkeypatch.setattr(dispatch, "publish_order_event", lambda *args: None)
    db.add_all([make_order("waiting"), RiderLocation(rider_id="rider", lat=18.52,
                                                   lng=73.85, updated_at=NOW)])
    db.commit()
    db.add(DispatchJob(order_id="waiting", due_at=NOW))
    db.commit()
    offer = dispatch.create_next_offer(db, "waiting")
    assert dispatch.as_utc(offer.created_at) == NOW+timedelta(seconds=12)
    assert offer.expires_at-offer.created_at == timedelta(seconds=30)
    assert dispatch.as_utc(db.get(DispatchJob, "waiting").due_at) == dispatch.as_utc(offer.expires_at)


def test_sweep_parallelism_bounded_by_sql_pool_and_failures_isolated(monkeypatch):
    monkeypatch.setattr(tasks.settings, "dispatch_sweep_workers", 4)
    monkeypatch.setattr(tasks.settings, "db_pool_size", 2)
    monkeypatch.setattr(tasks, "due_jobs", lambda limit: ["a", "b", "c", "d"])
    monkeypatch.setattr(tasks, "get_redis", lambda: None)
    barrier = Barrier(2)
    lock = Lock()
    calls = []
    running = peak = 0
    def process(oid):
        nonlocal running, peak
        with lock:
            calls.append(oid)
            running += 1
            peak = max(peak, running)
        try:
            barrier.wait(timeout=3)
            if oid == "b":
                raise RuntimeError("transient DB failure")
        finally:
            with lock:
                running -= 1
    monkeypatch.setattr(tasks, "dispatch_order", process)
    assert tasks.sweep_dispatch.run() == 3
    assert sorted(calls) == ["a", "b", "c", "d"]
    assert peak == 2


def test_empty_and_single_job_sweeps_do_not_start_pool(monkeypatch):
    monkeypatch.setattr(tasks.settings, "dispatch_sweep_workers", 2)
    monkeypatch.setattr(tasks, "get_redis", lambda: pytest.fail("Unexpected pool startup"))
    monkeypatch.setattr(tasks, "due_jobs", lambda limit: [])
    assert tasks.sweep_dispatch.run() == 0
    monkeypatch.setattr(tasks, "due_jobs", lambda limit: ["one"])
    called = []
    monkeypatch.setattr(tasks, "dispatch_order", called.append)
    assert tasks.sweep_dispatch.run() == 1
    assert called == ["one"]


def test_bulk_actor_provision_preserves_records_and_tokens(db):
    from sqlalchemy import select
    from jose import jwt
    from app.actors import add_actors

    flushed = []
    def before_flush(*args):
        flushed.append(True)
    event.listen(db, "before_flush", before_flush)
    try:
        actors = add_actors(db, Role.rider, 100, 2, 18.52, 73.85)
        # Users flushed together, not once per actor.
        assert len(flushed) == 1
        db.commit()
    finally:
        event.remove(db, "before_flush", before_flush)
    ids = [actor["id"] for actor in actors]
    assert len(set(ids)) == 100
    assert all(actor["capacity"] == 2 for actor in actors)
    assert len(db.scalars(select(RiderLocation).where(RiderLocation.rider_id.in_(ids))).all()) == 100
    for actor in actors:
        claims = jwt.decode(actor["token"], dispatch.settings.jwt_secret,
                            algorithms=[dispatch.settings.jwt_algorithm])
        assert claims["sub"] == actor["id"]
        assert claims["role"] == "rider"
        assert claims["ver"] == 1


def test_bulk_cache_pipeline_is_bounded_and_preserves_each_location(monkeypatch):
    from unittest.mock import MagicMock
    from app import redis_client
    pipe = MagicMock()
    redis = MagicMock()
    redis.pipeline.return_value.__enter__.return_value = pipe
    monkeypatch.setattr(redis_client, "get_redis", lambda: redis)
    ids = [f"r{i}" for i in range(205)]
    redis_client.index_locations(ids, 18.52, 73.85, 100.)
    assert redis.pipeline.call_count == 3
    assert pipe.execute.call_count == 3
    assert pipe.geoadd.call_count == len(ids)
    assert pipe.set.call_count == len(ids)
    assert pipe.geoadd.call_args.args == ("tomato:riders", (73.85, 18.52, "r204"))
    assert pipe.set.call_args.args == ("tomato:rider:r204:last_seen", 100.)
