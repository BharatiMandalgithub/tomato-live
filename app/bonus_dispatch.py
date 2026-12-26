"""Optional routing policy adapter. Never acquires another order's row lock."""
from collections import defaultdict
from itertools import groupby
from sqlalchemy import select
from app.config import settings
from app.models import Offer, Order, OrderStatus, RiderLocation
from app.bonus_policy import RouteOrder, batch_candidate_priority, compatible_batch, shortest_route

ACTIVE = (OrderStatus.READY, OrderStatus.PICKED_UP)


def route_order(order):
    return RouteOrder(order.id, (order.pickup_lat, order.pickup_lng),
                      (order.dropoff_lat, order.dropoff_lng),
                      order.status == OrderStatus.PICKED_UP)


def workloads(db, rider_ids, now, include_pending=True):
    """Assigned orders plus live reservations; DB is authoritative."""
    result = defaultdict(list)
    if not rider_ids:
        return result
    for order in db.scalars(select(Order).where(
        Order.rider_id.in_(rider_ids), Order.status.in_(ACTIVE)
    ).execution_options(populate_existing=True)):
        result[order.rider_id].append(route_order(order))
    if include_pending:
        for rider_id, order in db.execute(select(Offer.rider_id, Order)
            .join(Order, Offer.order_id == Order.id)
            .where(Offer.rider_id.in_(rider_ids), Offer.status == "PENDING",
                   Offer.expires_at > now, Order.status == OrderStatus.READY,
                   Order.rider_id.is_(None))
            .execution_options(populate_existing=True)):
            result[rider_id].append(route_order(order))
    return result


def plan_pair(origin, existing, incoming):
    return compatible_batch(origin, existing, incoming,
                            settings.bonus_batch_max_detour_km,
                            settings.bonus_batch_min_saving_km)


def rank_for_batch(db, order, candidates, now):
    """Candidates are already within radius, online, and have a free slot.
    Filter incompatible occupied riders. Rank eligible riders by pickup
    distance first, then marginal route distance and deterministic rider ID.
    """
    incoming = route_order(order)
    loads = workloads(db, [row[1] for row in candidates], now)
    # Distance is the primary key, so only equal-distance candidates must
    # be scored together. Preserve the route tie-break and deterministic ID
    # while avoiding work on every farther rider after finding a match.
    for _, group in groupby(sorted(candidates, key=lambda row: row[0]),
                            key=lambda row: row[0]):
        ranked = []
        for pickup_distance, rider_id, lat, lng, _ in group:
            owned = loads[rider_id]
            origin = (lat, lng)
            if not owned:
                score = shortest_route(origin, (incoming,)).distance_km
            elif len(owned) == 1:
                plan = plan_pair(origin, owned[0], incoming)
                if plan is None:
                    continue
                score = plan.incremental_km
            else:
                continue
            ranked.append(batch_candidate_priority(pickup_distance, score, rider_id))
        yield from (rid for _, _, rid in sorted(ranked))


def still_compatible(db, order, rider_id, load, now):
    """Recheck after obtaining rider lock, including concurrent reservations."""
    if load == 0:
        return True
    if load != 1:
        return False
    owned = workloads(db, [rider_id], now)[rider_id]
    loc = db.get(RiderLocation, rider_id, populate_existing=True)
    return bool(loc and len(owned) == 1 and
                plan_pair((loc.lat, loc.lng), owned[0], route_order(order)))
