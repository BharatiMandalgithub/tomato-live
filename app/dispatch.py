"""Order->rider locking, pending capacity reservations, and durable retry queue.

PostgreSQL is authoritative; Redis GEO is an acceleration index only.
All dispatch selection occurs in a Celery worker, never an HTTP request.
"""
import math
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from app.config import settings
from app.database import SessionLocal
from app.models import DispatchJob, Offer, Order, OrderStatus, RiderLocation, Role, User
from app.redis_client import get_redis, publish_order_event
import redis
from app.bonus_dispatch import rank_for_batch, still_compatible
from app.bonus_policy import surge_decision

logger = logging.getLogger(__name__)

ACTIVE = (OrderStatus.READY, OrderStatus.PICKED_UP)


def now_utc():
    return datetime.now(timezone.utc)


def as_utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def distance_km(a_lat, a_lng, b_lat, b_lng):
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = math.radians(b_lat-a_lat), math.radians(b_lng-a_lng)
    x = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2 * 6371.0088 * math.asin(min(1, math.sqrt(max(0, x))))


def lock_order(db, order_id):
    return db.execute(select(Order).where(Order.id == order_id).with_for_update()
                      .execution_options(populate_existing=True)).scalar_one_or_none()


def lock_rider(db, rider_id, skip_locked=False):
    return db.execute(select(User).where(User.id == rider_id, User.role == Role.rider)
                      .with_for_update(skip_locked=skip_locked)
                      .execution_options(populate_existing=True)).scalar_one_or_none()


def queue_order(db, order_id, due_at):
    # Caller holds order row lock (or is inserting a new order).
    job = db.get(DispatchJob, order_id)
    if job is None:
        db.add(DispatchJob(order_id=order_id, due_at=due_at))
    else:
        job.due_at = due_at


def drop_job(db, order_id):
    job = db.get(DispatchJob, order_id)
    if job is not None:
        db.delete(job)


def count_assigned(db, rider_id):
    return db.scalar(select(func.count()).select_from(Order)
                     .where(Order.rider_id == rider_id, Order.status.in_(ACTIVE))) or 0


def rider_load(db, rider_id, now, excluding=None):
    # A single SQL round trip and statement snapshot. Callers still hold
    # the rider row lock before relying on these authoritative counts.
    assigned = select(func.count()).select_from(Order).where(
        Order.rider_id == rider_id, Order.status.in_(ACTIVE))
    pending = select(func.count()).select_from(Offer).where(
        Offer.rider_id == rider_id, Offer.status == "PENDING", Offer.expires_at > now)
    if excluding is not None:
        pending = pending.where(Offer.id != excluding)
    active, reserved = db.execute(select(assigned.scalar_subquery(),
                                         pending.scalar_subquery())).one()
    return active, active + reserved


def is_online(db, rider_id, now):
    loc = db.get(RiderLocation, rider_id, populate_existing=True)
    return bool(loc and as_utc(loc.updated_at) > now - timedelta(seconds=settings.location_offline_seconds))


def spatial_bbox(lat_col, lng_col, lat, lng, radius):
    dlat = math.degrees(radius / 6371.0088)
    lo_lat, hi_lat = max(-90, lat-dlat), min(90, lat+dlat)
    box = [lat_col >= lo_lat, lat_col <= hi_lat]
    if lo_lat > -90 and hi_lat < 90:
        dlng = math.degrees(math.asin(min(1, math.sin(radius/6371.0088)/max(1e-12, math.cos(math.radians(lat))))))
        lo, hi = lng-dlng, lng+dlng
        if lo < -180:
            box.append(or_(lng_col >= lo+360, lng_col <= hi))
        elif hi > 180:
            box.append(or_(lng_col >= lo, lng_col <= hi-360))
        else:
            box.extend((lng_col >= lo, lng_col <= hi))
    return and_(*box)


def candidate_riders(db, order, now, radius=None, details=False):
    lat, lng = order.pickup_lat, order.pickup_lng
    radius = settings.dispatch_radius_km if radius is None else radius
    cutoff = now - timedelta(seconds=settings.location_offline_seconds)
    # GEO supplies close candidates. The indexed SQL bounding box also catches
    # a stale/missing cache entry, so a Redis restart cannot hide the nearest rider.
    try:
        geo_ids = set(get_redis().geosearch("tomato:riders", longitude=lng, latitude=lat,
                                         radius=radius, unit="km", sort="ASC"))
    except redis.RedisError:
        geo_ids = set()
    spatial = spatial_bbox(RiderLocation.lat, RiderLocation.lng, lat, lng, radius)
    if geo_ids:
        spatial = or_(spatial, RiderLocation.rider_id.in_(geo_ids))
    # Pre-filter busy riders without taking row locks. The authoritative
    # capacity check still runs after acquiring the candidate rider lock.
    assigned_count = select(func.count()).select_from(Order).where(
        Order.rider_id == User.id, Order.status.in_(ACTIVE)).correlate(User).scalar_subquery()
    reserved_count = select(func.count()).select_from(Offer).where(
        Offer.rider_id == User.id, Offer.status == "PENDING",
        Offer.expires_at > now).correlate(User).scalar_subquery()
    columns = [RiderLocation.rider_id, RiderLocation.lat, RiderLocation.lng]
    if details:
        columns.append((User.capacity - assigned_count - reserved_count).label("free_slots"))
    rows = db.execute(select(*columns)
                      .join(User, User.id == RiderLocation.rider_id)
                      .where(User.role == Role.rider, User.is_active.is_(True),
                             User.capacity > assigned_count + reserved_count, RiderLocation.updated_at > cutoff,
                             spatial)).all()
    if not rows:
        return []
    recent = set(db.scalars(select(Offer.rider_id).where(
        Offer.order_id == order.id, Offer.status.in_(("EXPIRED", "REJECTED", "CANCELLED")),
        Offer.created_at > now - timedelta(seconds=max(60, settings.offer_timeout_seconds * 2)))).all())
    ranked = []
    for row in rows:
        if row.rider_id in recent:
            continue
        d = distance_km(lat, lng, row.lat, row.lng)
        if d <= radius:
            ranked.append((d, row.rider_id, row.lat, row.lng, row.free_slots) if details else (d, row.rider_id))
    if details:
        return sorted(ranked)
    return [rider_id for _, rider_id in sorted(ranked)]


def nearby_backlog(db, order):
    # Limit the advisory pressure scan; no additional locks or schema changes.
    lat, lng, radius = order.pickup_lat, order.pickup_lng, settings.dispatch_radius_km
    rows = db.execute(select(Order.pickup_lat, Order.pickup_lng).where(
        Order.status == OrderStatus.READY, Order.rider_id.is_(None),
        spatial_bbox(Order.pickup_lat, Order.pickup_lng, lat, lng, radius)
    ).limit(2000))
    return sum(distance_km(lat, lng, p_lat, p_lng) <= radius for p_lat, p_lng in rows)


def candidate_passes(db, order, now):
    """Normal search first. Only expand when the normal pass cannot offer."""
    if not (settings.bonus_batching_enabled or settings.bonus_surge_enabled):
        yield candidate_riders(db, order, now)
        return
    normal = candidate_riders(db, order, now, details=True)

    def rank(rows):
        return (rank_for_batch(db, order, rows, now) if settings.bonus_batching_enabled
                else [row[1] for row in rows])

    # Ranking is lazy: record only candidates actually tried. If the
    # normal pass succeeds, do not score farther, unused routes.
    initial = set()

    def normal_candidates():
        for rider_id in rank(normal):
            initial.add(rider_id)
            yield rider_id

    yield normal_candidates()
    if not settings.bonus_surge_enabled:
        return
    decision = surge_decision(
        nearby_backlog(db, order), sum(row[4] for row in normal),
        settings.dispatch_radius_km,
        min_orders=settings.bonus_surge_min_orders,
        min_ratio=settings.bonus_surge_min_ratio,
        multiplier=settings.bonus_surge_radius_multiplier,
        max_radius_km=settings.bonus_surge_max_radius_km,
        waiting_seconds=max(0.0, (now - as_utc(order.updated_at)).total_seconds()),
        max_wait_seconds=settings.bonus_surge_max_wait_seconds,
    )
    if decision.active and decision.search_radius_km > settings.dispatch_radius_km:
        expanded = candidate_riders(db, order, now, decision.search_radius_km, details=True)
        # Exclude previously attempted candidates. Still enforce normal constraints.
        extra = [row for row in expanded if row[1] not in initial]
        if extra:
            logger.info("Surge search order=%s reason=%s pressure=%.2f radius_km=%.2f",
                        order.id, decision.reason, decision.pressure_ratio, decision.search_radius_km)
            yield rank(extra)


def create_next_offer(db: Session, order_id: str):
    """Process one due order. Order lock prevents competing workers/accepts."""
    order = lock_order(db, order_id)
    if not order or order.status != OrderStatus.READY or order.rider_id:
        drop_job(db, order_id)
        db.commit()
        return None
    now = now_utc()
    job = db.get(DispatchJob, order_id, populate_existing=True)
    if not job or as_utc(job.due_at) > now:
        db.commit()
        return None
    pending = db.scalar(select(Offer).where(Offer.order_id == order.id, Offer.status == "PENDING"))
    if pending:
        if as_utc(pending.expires_at) > now:
            queue_order(db, order.id, pending.expires_at)
            db.commit()
            return None
        pending.status = "EXPIRED"
        db.flush()

    for rider_ids in candidate_passes(db, order, now):
        for rider_id in rider_ids:
            # SKIP LOCKED avoids blocking on a candidate being assigned concurrently.
            rider = lock_rider(db, rider_id, skip_locked=True)
            candidate_now = now_utc()
            if rider is None or not rider.is_active or not is_online(db, rider_id, candidate_now):
                continue
            active, load = rider_load(db, rider_id, candidate_now)
            rider.active_load = active  # display counter, authoritative count is queried under lock
            if load >= rider.capacity:
                continue
            if settings.bonus_batching_enabled and not still_compatible(db, order, rider_id, load, candidate_now):
                continue
            # Start the offer window at issuance, not before the candidate
            # search. The accept endpoint still enforces the exact expiry.
            issued_at = now_utc()
            offer = Offer(id=str(uuid4()), order_id=order.id, rider_id=rider.id,
                          status="PENDING", created_at=issued_at,
                          expires_at=issued_at + timedelta(seconds=settings.offer_timeout_seconds))
            db.add(offer)
            queue_order(db, order.id, offer.expires_at)
            db.commit()
            publish_order_event(order.id, {"type": "offer_created", "offer_id": offer.id})
            return offer
    # No available rider? Keep the durable job, don't drop the order.
    queue_order(db, order.id, now_utc() + timedelta(seconds=settings.dispatch_retry_seconds))
    db.commit()
    return None


def dispatch_order(order_id):
    with SessionLocal() as db:
        return create_next_offer(db, order_id)


def due_jobs(limit=100):
    with SessionLocal() as db:
        return list(db.scalars(select(DispatchJob.order_id).where(DispatchJob.due_at <= now_utc())
                               .order_by(DispatchJob.due_at).limit(limit)).all())
