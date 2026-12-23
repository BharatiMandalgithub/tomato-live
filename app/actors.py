from uuid import uuid4
from app.dispatch import now_utc
from app.models import ActorLocation, RiderLocation, Role, User
from app.security import create_token


def add_actor(db, role: Role, capacity=0, lat=None, lng=None):
    user = User(id=str(uuid4()), role=role, capacity=capacity if role == Role.rider else 0)
    db.add(user)
    db.flush()
    if lat is not None and lng is not None:
        if role == Role.rider:
            db.add(RiderLocation(rider_id=user.id, lat=lat, lng=lng, updated_at=now_utc()))
        elif role in (Role.customer, Role.restaurant):
            db.add(ActorLocation(actor_id=user.id, lat=lat, lng=lng))
    result = {"id": user.id, "token": create_token(user)}
    if role == Role.rider:
        result["capacity"] = capacity
    return result
