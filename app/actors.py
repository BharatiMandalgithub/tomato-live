from uuid import uuid4
from app.dispatch import now_utc
from app.models import ActorLocation, RiderLocation, Role, User
from app.security import create_token


def add_actors(db, role: Role, count: int, capacity=0, lat=None, lng=None):
    """Provision a role's actors in one flush, preserving tokens and locations.

    The caller commits all actors in a single transaction. Flush users before
    adding foreign-key location rows, including on databases without deferred
    constraints. No actor is returned to the HTTP caller before that commit.
    """
    if not count:
        return []
    users = [User(id=str(uuid4()), role=role,
                  capacity=capacity if role == Role.rider else 0)
             for _ in range(count)]
    db.add_all(users)
    db.flush()
    if lat is not None and lng is not None:
        if role == Role.rider:
            timestamp = now_utc()
            db.add_all([RiderLocation(rider_id=user.id, lat=lat, lng=lng, updated_at=timestamp)
                        for user in users])
        elif role in (Role.customer, Role.restaurant):
            db.add_all([ActorLocation(actor_id=user.id, lat=lat, lng=lng) for user in users])
    results = []
    for user in users:
        result = {"id": user.id, "token": create_token(user)}
        if role == Role.rider:
            result["capacity"] = capacity
        results.append(result)
    return results


def add_actor(db, role: Role, capacity=0, lat=None, lng=None):
    return add_actors(db, role, 1, capacity, lat, lng)[0]
