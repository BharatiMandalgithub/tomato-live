"""Local intent agent calling real order and delay tools; no model can invent state."""
from datetime import datetime
from fastapi import HTTPException
from app.dispatch import now_utc
from app.config import settings
from app.models import DelayReport, Order, Role
from app.tracking import project
from app.support_model import choose_tool
from app.support_intent import select_intent
from sqlalchemy import select


def fetch_order(db, user, order_id):
    if not order_id:
        # Implicit lookup is scoped to the customer. Other roles must provide an ID.
        if user.role != Role.customer:
            raise HTTPException(422, "order_id is required")
        order = db.scalar(select(Order).where(Order.customer_id == user.id)
                          .order_by(Order.created_at.desc(), Order.id.desc()).limit(1))
        if not order:
            raise HTTPException(404, "No order found for this customer")
        order_id = order.id
    order = db.get(Order, order_id)
    if not order or (user.role != Role.admin and user.id not in
                     (order.customer_id, order.restaurant_id, order.rider_id)):
        raise HTTPException(404, "Order not found or not accessible")
    return project(db, order)


def classify_delay(order):
    status = order["status"]
    now = now_utc()
    promise = datetime.fromisoformat(order["promised_at"])
    active = status not in ("DELIVERED", "CANCELLED")
    late = active and now > promise
    projected_late = bool(active and order["eta_seconds"] is not None and
                          now.timestamp()+order["eta_seconds"] > promise.timestamp())
    if status in ("PAYMENT_PENDING", "PLACED") and order["payment_status"] != "PAID":
        reason, explanation = "payment_pending", "Payment has not been confirmed."
    elif status == "PLACED":
        reason, explanation = "restaurant_acceptance", "The restaurant has not accepted the order."
    elif status == "ACCEPTED":
        reason, explanation = "restaurant_preparation", "The restaurant is preparing the food."
    elif order["rider_id"] and order["rider_online"] is False and active:
        reason, explanation = "rider_offline", "The assigned rider's last location is stale; a current ETA is unavailable."
    elif status == "READY" and not order["rider_id"]:
        reason, explanation = "rider_assignment", "Food is ready and waiting for rider acceptance."
    elif status == "READY":
        reason, explanation = "rider_to_pickup", "A rider is assigned but has not confirmed pickup."
    elif status == "PICKED_UP":
        reason, explanation = "delivery_travel", "The rider has confirmed food pickup."
    else:
        reason, explanation = "not_currently_delayed", "The order is " + status.lower() + "."
    return {"reason": reason, "explanation": explanation, "is_late": late, "projected_late": projected_late}


TOOLS = {"fetch_order": fetch_order, "classify_delay": classify_delay}


def ask(db, user, body):
    order = TOOLS["fetch_order"](db, user, body.order_id)
    # Authenticate and fetch before considering an external request. Close the
    # read transaction before any optional model network call.
    db.commit()
    selected = choose_tool(body.question)
    # Refresh the authorized order after model routing, so a slow model cannot
    # cause stale status/ETA to be presented as the current result.
    if selected or settings.openai_api_key:
        db.expire_all()
        order = TOOLS["fetch_order"](db, user, order["id"])
    delay = TOOLS["classify_delay"](order)
    routed_tool = selected or select_intent(body.question)
    # Always honor the two explicit intents in the brief, even if a model
    # misclassifies a question.
    is_delay = routed_tool == "classify_delay" or any(x in body.question.lower() for x in ("late", "delay", "why", "slow"))
    routed_tool = "classify_delay" if is_delay else "fetch_order"
    answer = f"Your order status is {order['status']}. {delay['explanation']}"
    if is_delay:
        if delay["is_late"]:
            answer += " The order has passed the demo 30-minute promised time."
        elif delay["projected_late"]:
            answer += " The ETA suggests the promised delivery time may be missed."
        else:
            answer += " No missed promised delivery time is established by the available data."
        answer += " The category is a classification, not a confirmed cause."
        db.add(DelayReport(order_id=order["id"], reason=delay["reason"],
                           evidence={"status": order["status"], "promised_at": order["promised_at"],
                                     "rider_online": order["rider_online"], **delay}))
        db.commit()
    if order["rider_location"] is not None and order["status"] not in ("DELIVERED","CANCELLED"):
        loc = order["rider_location"]
        answer += f" The rider's last recorded location is {loc['lat']:.5f}, {loc['lng']:.5f}."
    if order["eta_minutes"] is not None and order["status"] not in ("DELIVERED", "CANCELLED"):
        answer += f" Estimated delivery in about {order['eta_minutes']} minute(s)."
    elif order["status"] not in ("DELIVERED", "CANCELLED"):
        answer += " A reliable ETA is not available yet."
    return {"answer": answer, "status": order["status"], "order_id": order["id"],
            "rider_location": order["rider_location"], "eta_minutes": order["eta_minutes"],
            "delay_reason": delay["reason"], "delay": delay,
            "support_mode": "model_tool_routing" if selected else "local_intent_model",
            "selected_tool": routed_tool,
            "model_selected_tool": selected,
            "tool_calls": [{"name": "fetch_order", "order_id": order["id"]},
                           {"name": "classify_delay", "result": delay["reason"]}]}
