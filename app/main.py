import asyncio
import hashlib
import hmac
import json
import logging
import time
from uuid import uuid4
from pathlib import Path

from anyio import to_thread

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError, TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.actors import add_actors
from app.bonus_api import router as bonus_router
from app.config import settings
from app.database import SessionLocal, get_db, initialize_database, is_sqlite
from app.db_admission import DatabaseAdmission, DatabaseAdmissionMiddleware
from app.dispatch import (as_utc, count_assigned, drop_job, is_online, lock_order,
                          lock_rider, now_utc, queue_order, rider_load)
from app.models import (ActorLocation, DelayReport, Offer, Order, OrderStatus, PaymentEvent,
                        RiderLocation, Role, User)
from app.redis_client import index_location, index_locations, publish_order_event
from app.schemas import (ActorsRequest, LocationPing, OrderCreate, PaymentWebhook, StatusUpdate, SupportAsk,
                         ActorsResponse, OrderSummary, OffersResponse, PaymentResult,
                         OrderSnapshot, AcceptResult, ErrorResponse)
from app.security import authorize_order, current_user, require_roles
from app.support import ask
from app.tracking import fresh_snapshot, project

logger = logging.getLogger(__name__)
app = FastAPI(title="Tomato Live API", version="2.1.0",
              description="Food order dispatch, rider location, payments and live tracking.",
              responses={code: {"model":ErrorResponse} for code in (401,403,404,409,422,429,503)})
initialize_database()
# Do not let sync HTTP dependencies queue for pooled connections on the worker
# threads needed to finish admitted requests. Keep a slot available to /health.
# File-backed SQLite uses its own default SQLAlchemy pool; serialize DB work
# conservatively there rather than applying the PostgreSQL pool settings.
database_admission = DatabaseAdmission(
    1 if is_sqlite else min(40, settings.db_pool_size + settings.db_max_overflow)
)
app.add_middleware(DatabaseAdmissionMiddleware, admission=database_admission)
app.include_router(bonus_router)

# The evaluation dashboard is served from the API's own origin. No CORS,
# database credentials, new API permissions or separate web service needed.
WEB_DIR = Path(__file__).resolve().parent / "web"
app.mount("/ui-assets", StaticFiles(directory=WEB_DIR), name="ui-assets")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"error": {"code": exc.status_code,
                         "message": str(exc.detail)}}, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, exc):
    return JSONResponse(status_code=422, content={"error": {"code":422, "message":"Request validation failed",
                         "details":[{"field": ".".join(map(str,e["loc"])), "message":e["msg"]} for e in exc.errors()]}})


@app.exception_handler(PoolTimeoutError)
@app.exception_handler(OperationalError)
async def database_error_handler(request, exc):
    logger.exception("Database unavailable")
    return JSONResponse(status_code=503, content={"error":{"code":503,"message":"Temporary database error; retry"}},
                        headers={"Retry-After": "1"})


@app.exception_handler(Exception)
async def internal_error_handler(request, exc):
    logger.exception("Unhandled application error")
    return JSONResponse(status_code=500, content={"error":{"code":500,"message":"Unexpected application error"}})


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok"}


@app.post("/api/eval/actors", response_model=ActorsResponse)
def create_eval_actors(body: ActorsRequest, db: Session = Depends(get_db)):
    if not settings.eval_enabled:
        raise HTTPException(404, "Not found")
    result = {"riders": [], "restaurants": [], "customers": []}
    for role, count in ((Role.rider, body.riders), (Role.restaurant, body.restaurants),
                        (Role.customer, body.customers)):
        result[role.value+"s"] = add_actors(
            db, role, count, body.rider_capacity, body.near.lat, body.near.lng)
    db.commit()
    timestamp = now_utc().timestamp()
    index_locations([rider["id"] for rider in result["riders"]],
                    body.near.lat, body.near.lng, timestamp)
    return result


def cents(amount):
    return int(round(float(amount)*100))


def coordinates(body, db, customer_id):
    pickup = (body.pickup_lat, body.pickup_lng)
    dropoff = (body.dropoff_lat, body.dropoff_lng)
    if pickup[0] is None:
        loc = db.get(ActorLocation, body.restaurant_id)
        if loc:
            pickup = (loc.lat, loc.lng)
    if dropoff[0] is None:
        loc = db.get(ActorLocation, customer_id)
        if loc:
            dropoff = (loc.lat, loc.lng)
    if None in (*pickup, *dropoff):
        raise HTTPException(422, "Provide pickup and dropoff coordinates")
    return (*pickup, *dropoff)


def check_idempotency(existing, body, coords):
    if (existing.restaurant_id != body.restaurant_id or cents(existing.total) != cents(body.total)
        or (existing.pickup_lat, existing.pickup_lng, existing.dropoff_lat, existing.dropoff_lng) != coords):
        raise HTTPException(409, "Idempotency-Key was already used for a different request")


def order_summary(order):
    return {"id":order.id, "status":order.status.value, "total":order.total, "rider_id":order.rider_id,
            "payment_status":"PAID" if order.paid else "PENDING"}


@app.post("/api/orders", status_code=201, response_model=OrderSummary)
def create_order(body: OrderCreate, response: Response,
                 idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=200),
                 user: User = Depends(require_roles("customer")), db: Session = Depends(get_db)):
    if not idempotency_key.strip():
        raise HTTPException(422, "Invalid Idempotency-Key")
    restaurant = db.get(User, body.restaurant_id)
    if not restaurant or restaurant.role != Role.restaurant or not restaurant.is_active:
        raise HTTPException(422, "restaurant_id must identify an active restaurant")
    coords = coordinates(body, db, user.id)

    def find_existing():
        return db.scalar(select(Order).where(Order.customer_id == user.id, Order.idempotency_key == idempotency_key))

    existing = find_existing()
    if existing:
        check_idempotency(existing, body, coords)
        response.headers["Idempotent-Replay"] = "true"
        return order_summary(existing)
    order = Order(id=str(uuid4()), customer_id=user.id, restaurant_id=restaurant.id, total=float(body.total),
                  pickup_lat=coords[0], pickup_lng=coords[1], dropoff_lat=coords[2], dropoff_lng=coords[3],
                  status=OrderStatus.PLACED, idempotency_key=idempotency_key)
    db.add(order)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = find_existing()
        if existing is None:
            raise
        check_idempotency(existing, body, coords)
        response.headers["Idempotent-Replay"] = "true"
        return order_summary(existing)
    return order_summary(order)


@app.post("/api/payments/webhook", response_model=PaymentResult, openapi_extra={
    "parameters":[{"in":"header","name":"X-Signature","required":True,
                   "schema":{"type":"string"},"description":"t=<unix seconds>,v1=<hex HMAC-SHA256>"}],
    "requestBody":{"required":True,"content":{"application/json":{
    "schema":{"type":"object","required":["id","type","data"],"properties":{"id":{"type":"string"},
                "type":{"type":"string","enum":["payment.succeeded"]},
                "data":{"type":"object","required":["order_id","amount"],"properties":{
                    "order_id":{"type":"string"},"amount":{"type":"number"}}}}}}}}})
async def payment_webhook(request: Request):
    x_signature = request.headers.get("X-Signature")
    raw = await request.body()
    if len(raw) > 65536:
        raise HTTPException(413, "Webhook body too large")
    # Run database work in its own thread/session. A competing row-lock wait
    # must never block the event loop or another request's cleanup.
    return await to_thread.run_sync(process_payment, raw, x_signature)


def process_payment(raw: bytes, x_signature: str | None):
    with SessionLocal() as db:
        return payment_transaction(raw, x_signature, db)


def payment_transaction(raw: bytes, x_signature: str | None, db: Session):
    if len(raw) > 65536:
        raise HTTPException(413, "Webhook body too large")
    try:
        parts = {}
        for entry in (x_signature or "").split(","):
            name, value = entry.strip().split("=",1)
            parts.setdefault(name, []).append(value)
        if len(parts["t"]) != 1 or not parts["t"][0].isdigit():
            raise ValueError
        timestamp = parts["t"][0]
        ts = int(timestamp)
        signatures = parts["v1"]
    except (KeyError, ValueError, IndexError):
        raise HTTPException(401, "Invalid signature")
    if abs(time.time()-ts) > 300:
        raise HTTPException(401, "Expired signature")
    expected = hmac.new(settings.webhook_secret.encode(), timestamp.encode()+b"."+raw, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected.encode(), s.encode()) for s in signatures):
        raise HTTPException(401, "Invalid signature")
    try:
        event = PaymentWebhook.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(422, "Invalid webhook body")
    order = lock_order(db, event.data.order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    if cents(order.total) != cents(event.data.amount):
        raise HTTPException(409, "Payment amount mismatch")

    def check_replay(previous):
        if previous.order_id != order.id:
            raise HTTPException(409, "Payment event ID conflicts with another order")
        # Reject replay explicitly, while retaining the original committed payment.
        raise HTTPException(409, "Payment event already processed")

    previous = db.get(PaymentEvent, event.id)
    if previous:
        return check_replay(previous)
    if order.paid:
        raise HTTPException(409, "Order was already paid")
    if order.status not in (OrderStatus.PLACED, OrderStatus.PAYMENT_PENDING):
        raise HTTPException(409, "Order is not payable")
    db.add(PaymentEvent(id=event.id, order_id=order.id))
    order.paid = True
    order.status = OrderStatus.PLACED
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        previous = db.get(PaymentEvent, event.id)
        if previous:
            return check_replay(previous)
        raise
    publish_order_event(order.id, {"type":"payment","status":order.status.value})
    return {"received":True, "processed":True, "duplicate":False}


TRANSITIONS = {
    OrderStatus.PAYMENT_PENDING: {OrderStatus.CANCELLED},
    OrderStatus.PLACED: {OrderStatus.ACCEPTED, OrderStatus.CANCELLED},
    OrderStatus.ACCEPTED: {OrderStatus.READY, OrderStatus.CANCELLED},
    OrderStatus.READY: {OrderStatus.PICKED_UP, OrderStatus.CANCELLED},
    OrderStatus.PICKED_UP: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: set(), OrderStatus.CANCELLED: set(),
}


@app.post("/api/orders/{order_id}/status", response_model=OrderSummary)
def update_order_status(order_id: str, body: StatusUpdate, user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    order = lock_order(db, order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    target = OrderStatus("CANCELLED" if body.status == "CANCELED" else body.status)
    authorize_order(user, order)
    if user.role == Role.customer:
        if target != OrderStatus.CANCELLED:
            raise HTTPException(403, "Customers may only cancel")
        if order.status not in (OrderStatus.PAYMENT_PENDING, OrderStatus.PLACED, OrderStatus.ACCEPTED, OrderStatus.CANCELLED):
            raise HTTPException(409, "Customer cancellation is allowed only before READY")
    elif user.role == Role.restaurant:
        if target not in (OrderStatus.ACCEPTED, OrderStatus.READY, OrderStatus.CANCELLED):
            raise HTTPException(403, "Not allowed")
    elif user.role == Role.rider:
        if target not in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED):
            raise HTTPException(403, "Not allowed")
    if target == order.status:
        return order_summary(order)
    if target not in TRANSITIONS[order.status]:
        raise HTTPException(409, f"Illegal transition {order.status.value} -> {target.value}")
    if target == OrderStatus.ACCEPTED and not order.paid:
        raise HTTPException(409, "Order cannot be accepted before payment succeeds")
    if target in (OrderStatus.PICKED_UP, OrderStatus.DELIVERED) and not order.rider_id:
        raise HTTPException(409, "An assigned rider is required")

    # Capacity release is part of the terminal-status transaction, never a
    # second commit; all code paths acquire order first, then rider.
    rider = None
    if target in (OrderStatus.DELIVERED, OrderStatus.CANCELLED) and order.rider_id:
        rider = lock_rider(db, order.rider_id)
    order.status = target
    order.updated_at = now_utc()
    if target == OrderStatus.READY:
        queue_order(db, order.id, order.updated_at)
    elif target == OrderStatus.CANCELLED:
        db.execute(update(Offer).where(Offer.order_id == order.id, Offer.status == "PENDING").values(status="CANCELLED"))
        drop_job(db, order.id)
    if rider:
        db.flush()
        rider.active_load = count_assigned(db, rider.id)
    db.commit()
    publish_order_event(order.id, {"type":"status","status":target.value})
    return order_summary(order)


@app.post("/api/riders/{rider_id}/location")
def rider_location(rider_id: str, body: LocationPing, user: User = Depends(require_roles("rider")),
                   db: Session = Depends(get_db)):
    if user.id != rider_id:
        raise HTTPException(403, "Riders can update only their own location")
    now = now_utc()
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    stmt = insert(RiderLocation).values(rider_id=rider_id, lat=body.lat, lng=body.lng, updated_at=now)
    stmt = stmt.on_conflict_do_update(index_elements=[RiderLocation.rider_id],
           set_={"lat":stmt.excluded.lat, "lng":stmt.excluded.lng, "updated_at":stmt.excluded.updated_at},
           where=RiderLocation.updated_at <= stmt.excluded.updated_at)
    result = db.execute(stmt)
    db.commit()
    if result.rowcount:
        index_location(rider_id, body.lat, body.lng, now.timestamp())
    return {"ok":True, "updated_at":now.isoformat()}


@app.get("/api/riders/{rider_id}/offers", response_model=OffersResponse)
def rider_offers(rider_id: str, user: User = Depends(require_roles("rider")), db: Session = Depends(get_db)):
    if user.id != rider_id:
        raise HTTPException(403, "Not your offers")
    offers = db.scalars(select(Offer).where(Offer.rider_id == rider_id, Offer.status == "PENDING",
                                          Offer.expires_at > now_utc()).order_by(Offer.created_at)).all()
    return {"offers":[{"offer_id":offer.id,"order_id":offer.order_id} for offer in offers]}


@app.post("/api/riders/{rider_id}/offers/{offer_id}/accept", response_model=AcceptResult)
def accept_offer(rider_id: str, offer_id: str, user: User = Depends(require_roles("rider")),
                 db: Session = Depends(get_db)):
    if user.id != rider_id:
        raise HTTPException(403, "Not your offer")
    offer = db.get(Offer, offer_id)
    if not offer or offer.rider_id != rider_id:
        raise HTTPException(404, "Offer not found")
    order = lock_order(db, offer.order_id)
    offer = db.get(Offer, offer_id, populate_existing=True)
    if not order:
        raise HTTPException(404, "Order not found")
    if offer.status == "ACCEPTED" and order.rider_id == rider_id and order.status != OrderStatus.CANCELLED:
        return {"accepted":True,"offer_id":offer.id,"order_id":order.id,"rider_id":rider_id,
                "order":project(db, order)}
    now = now_utc()
    if offer.status != "PENDING" or as_utc(offer.expires_at) <= now:
        # Do not let a late accept destroy the worker's durable retry.
        if offer.status == "PENDING":
            offer.status = "EXPIRED"
            if order.status == OrderStatus.READY and not order.rider_id:
                queue_order(db, order.id, now)
            db.commit()
        raise HTTPException(409, "Offer expired or already resolved")
    if order.status != OrderStatus.READY or order.rider_id is not None:
        raise HTTPException(409, "Order already assigned or unavailable")
    rider = lock_rider(db, rider_id)
    now = now_utc()
    if as_utc(offer.expires_at) <= now:
        offer.status = "EXPIRED"
        queue_order(db, order.id, now)
        db.commit()
        raise HTTPException(409, "Offer expired")
    if not rider or not rider.is_active or not is_online(db, rider_id, now):
        offer.status = "REJECTED"
        queue_order(db, order.id, now)
        db.commit()
        raise HTTPException(409, "Rider is offline")
    active, load = rider_load(db, rider_id, now, excluding=offer.id)
    if load >= rider.capacity:
        offer.status = "REJECTED"
        queue_order(db, order.id, now)
        db.commit()
        raise HTTPException(409, "Rider capacity reached")
    order.rider_id = rider.id
    order.updated_at = now
    rider.active_load = active + 1
    offer.status = "ACCEPTED"
    drop_job(db, order.id)
    db.commit()
    publish_order_event(order.id, {"type":"rider_assigned","rider_id":rider.id})
    return {"accepted":True,"offer_id":offer.id,"order_id":order.id,"rider_id":rider.id,
            "order":project(db, order)}


@app.get("/api/orders/{order_id}", response_model=OrderSnapshot)
def get_order(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    authorize_order(user, order)
    return project(db, order)


@app.get("/api/orders/{order_id}/track", response_class=StreamingResponse,
         responses={200:{"content":{"text/event-stream":{}}}})
def track_order(order_id: str, request: Request, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(404, "Order not found")
    authorize_order(user, order)
    # Release the auth/database connection before keeping the response open.
    db.close()

    async def events():
        last = None
        last_heartbeat = time.monotonic()
        while not await request.is_disconnected():
            async with database_admission.snapshot_slot():
                data = await to_thread.run_sync(fresh_snapshot, order_id)
            if data is None:
                break
            encoded = json.dumps(data, separators=(",", ":"))
            if encoded != last:
                yield f"event: tracking\ndata: {encoded}\n\n"
                last = encoded
                last_heartbeat = time.monotonic()
            elif time.monotonic()-last_heartbeat >= 15:
                yield ": heartbeat\n\n"
                last_heartbeat = time.monotonic()
            if data["status"] in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control":"no-cache, no-transform","X-Accel-Buffering":"no"})


@app.post("/api/support/ask")
def support_ask(body: SupportAsk, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return ask(db, user, body)

@app.get("/api/admin/delays")
def admin_delay_reports(order_id: str | None = None, limit: int = Query(100, ge=1, le=500),
                        user: User = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    """Inspect recent grounded delay classifications with their evidence."""
    query = select(DelayReport)
    if order_id:
        query = query.where(DelayReport.order_id == order_id)
    reports = db.scalars(query.order_by(DelayReport.created_at.desc(), DelayReport.id.desc()).limit(limit)).all()
    return {"reports": [{"id":r.id,"order_id":r.order_id,"reason":r.reason,
                         "evidence":r.evidence,"created_at":as_utc(r.created_at).isoformat()} for r in reports]}
