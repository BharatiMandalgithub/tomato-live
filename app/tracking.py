"""Read-only authoritative snapshots for SSE and the support tool."""
from datetime import timedelta
from app.config import settings
from app.database import SessionLocal
from app.dispatch import as_utc, distance_km, now_utc
from app.models import Order, OrderStatus, RiderLocation


def project(db, order, now=None):
    now = now or now_utc()
    status = order.status.value
    # A former customer must not receive a rider's location on later deliveries.
    terminal = order.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED)
    loc = db.get(RiderLocation, order.rider_id) if order.rider_id and not terminal else None
    online = bool(loc and as_utc(loc.updated_at) > now-timedelta(seconds=settings.location_offline_seconds))
    eta = None
    if order.status == OrderStatus.DELIVERED:
        eta = 0
    elif online and order.status == OrderStatus.PICKED_UP:
        eta = max(1, round(distance_km(loc.lat, loc.lng, order.dropoff_lat, order.dropoff_lng)/0.35))
    elif online and order.status == OrderStatus.READY:
        km = distance_km(loc.lat, loc.lng, order.pickup_lat, order.pickup_lng)
        km += distance_km(order.pickup_lat, order.pickup_lng, order.dropoff_lat, order.dropoff_lng)
        eta = max(1, round(km/0.35 + 1.5))
    return {
        "id": order.id, "order_id": order.id, "status": status, "total": order.total,
        "payment_status": "PAID" if order.paid else "PENDING",
        "rider_id": order.rider_id, "rider_online": online if order.rider_id and not terminal else None,
        "lat": loc.lat if loc else None, "lng": loc.lng if loc else None,
        "rider_location": {"lat": loc.lat, "lng": loc.lng,
                           "last_seen": as_utc(loc.updated_at).isoformat()} if loc else None,
        "eta_minutes": eta, "eta_seconds": eta*60 if eta is not None else None,
        "pickup": {"lat": order.pickup_lat, "lng": order.pickup_lng},
        "dropoff": {"lat": order.dropoff_lat, "lng": order.dropoff_lng},
        "created_at": as_utc(order.created_at).isoformat(),
        "promised_at": (as_utc(order.created_at)+timedelta(minutes=30)).isoformat(),
    }


def fresh_snapshot(order_id):
    with SessionLocal() as db:
        order = db.get(Order, order_id)
        return project(db, order) if order else None
