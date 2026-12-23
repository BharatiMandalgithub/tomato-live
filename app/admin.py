"""Provision an actor credential using the same environment as the running API."""
import argparse
import json
from app.actors import add_actor
from app.database import SessionLocal, initialize_database
from app.models import Role
from app.redis_client import index_location
from app.dispatch import now_utc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=[r.value for r in Role], default="admin")
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lng", type=float)
    parser.add_argument("--capacity", type=int, default=2)
    args = parser.parse_args()
    if (args.lat is None) != (args.lng is None):
        parser.error("Supply both --lat and --lng")
    if args.lat is not None and not (-90 <= args.lat <= 90 and -180 <= args.lng <= 180):
        parser.error("Invalid coordinates")
    if not 1 <= args.capacity <= 20:
        parser.error("Capacity must be between 1 and 20")
    initialize_database()
    role = Role(args.role)
    with SessionLocal() as db:
        actor = add_actor(db, role, args.capacity, args.lat, args.lng)
        db.commit()
    if role == Role.rider and args.lat is not None:
        index_location(actor["id"], args.lat, args.lng, now_utc().timestamp())
    print(json.dumps(actor, indent=2))


if __name__ == "__main__":
    main()
