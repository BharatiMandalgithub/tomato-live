"""Read-only rider route recommendations, authenticated like existing rider APIs."""
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.bonus_dispatch import workloads, plan_pair
from app.bonus_policy import shortest_route
from app.config import settings
from app.database import get_db
from app.dispatch import as_utc, now_utc
from app.models import RiderLocation, User
from app.security import require_roles

router = APIRouter()


@router.get("/api/riders/{rider_id}/route", tags=["Bonus dispatch"])
def rider_route(rider_id: str, user: User = Depends(require_roles("rider")),
                db: Session = Depends(get_db)):
    if not settings.bonus_batching_enabled:
        raise HTTPException(404, "Batch routing disabled")
    if user.id != rider_id:
        raise HTTPException(403, "Not allowed")
    now = now_utc()
    loc = db.get(RiderLocation, rider_id)
    if not loc or as_utc(loc.updated_at) <= now - timedelta(seconds=settings.location_offline_seconds):
        raise HTTPException(409, "Fresh rider location required")
    orders = tuple(workloads(db, [rider_id], now, include_pending=False)[rider_id])
    if len(orders) > 2:
        raise HTTPException(409, "Route planning supports at most two active orders")
    if not orders:
        return {"rider_id": rider_id, "batch_size": 0, "distance_km": 0, "stops": [],
                "distance_kind": "straight_line_estimate"}
    origin = (loc.lat, loc.lng)
    route = shortest_route(origin, orders)
    # Replan for current position. Prefer a pair meeting the detour policy
    # when both orders still need pickup; after pickup, precedence remains.
    if len(orders) == 2 and not all(o.picked_up for o in orders):
        pair = sorted(orders, key=lambda o: not o.picked_up)
        plan = plan_pair(origin, pair[0], pair[1])
        if plan:
            route = plan.route
    return {"rider_id": rider_id, "batch_size": len(orders),
            "distance_km": round(route.distance_km, 3),
            "distance_kind": "straight_line_estimate",
            "stops": [{"order_id": s.order_id, "kind": s.kind,
                       "lat": s.point[0], "lng": s.point[1],
                       "arrival_km": round(km, 3)}
                      for s, km in zip(route.stops, route.arrival_km)]}
