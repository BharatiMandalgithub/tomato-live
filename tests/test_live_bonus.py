"""Opt-in HTTP tests against an isolated Docker PostgreSQL/Redis/Celery stack.

RUN_LIVE_BONUS_TESTS=true; both bonus flags must be true on API AND worker.
Never run against a shared production database.
"""
import os
import random
import time
import uuid

import pytest
from scripts.client import auth
from test_live_dispatch import (client, req, actors, ping, pay, status, offers,
                                accept, await_offer, ready)

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_BONUS_TESTS", "").lower() != "true",
    reason="Set RUN_LIVE_BONUS_TESTS=true on an isolated evaluation stack",
)


def fresh_near():
    # Separate synthetic test clusters, well away from the main demo.
    return {"lat": random.uniform(30, 45), "lng": random.uniform(45, 65)}


def custom_ready(client, customer, restaurant, near, dropoff):
    order = req(client, "POST", "/api/orders",
                headers={**auth(customer), "Idempotency-Key": str(uuid.uuid4())},
                json={"restaurant_id": restaurant["id"], "total": 50,
                      "pickup": near, "dropoff": dropoff})
    pay(client, order)
    status(client, restaurant, order["id"], "ACCEPTED")
    status(client, restaurant, order["id"], "READY")
    return order


def route(client, rider):
    return req(client, "GET", f"/api/riders/{rider['id']}/route", headers=auth(rider))


def finish(client, rider, order):
    status(client, rider, order["id"], "PICKED_UP")
    status(client, rider, order["id"], "DELIVERED")


def test_batch_reservations_capacity_and_route(client):
    near = fresh_near()
    a = actors(client, near, riders=2, customers=3, capacity=2)
    riders, customers, restaurant = a["riders"], a["customers"], a["restaurants"][0]
    ping(client, riders[0], near["lat"], near["lng"])
    ping(client, riders[1], near["lat"]+.004, near["lng"])
    first = ready(client, customers[0], restaurant, near)
    r1, offer1 = await_offer(client, riders, first["id"])
    assert r1["id"] == riders[0]["id"]
    # Leave first offer pending: it must count toward route and capacity.
    second = ready(client, customers[1], restaurant, near)
    r2, offer2 = await_offer(client, riders, second["id"])
    assert r2["id"] == r1["id"], "Compatible order should share the rider's route"
    third = ready(client, customers[2], restaurant, near)
    r3, offer3 = await_offer(client, riders, third["id"])
    assert r3["id"] != r1["id"], "Two active/pending orders must fill rider capacity"
    assert accept(client, r1, offer1).status_code == 200
    assert accept(client, r2, offer2).status_code == 200
    assert accept(client, r3, offer3).status_code == 200
    assert accept(client, r1, offer1).status_code == 200  # idempotent accept

    plan = route(client, r1)
    assert plan["batch_size"] == 2
    assert plan["distance_kind"] == "straight_line_estimate"
    assert len(plan["stops"]) == 4
    for order in (first, second):
        assert [s["kind"] for s in plan["stops"] if s["order_id"] == order["id"]] == ["PICKUP", "DROPOFF"]
    assert client.get(f"/api/riders/{r1['id']}/route", headers=auth(r3)).status_code == 403
    assert client.get(f"/api/riders/{r1['id']}/route", headers=auth(customers[0])).status_code == 403
    assert client.get(f"/api/riders/{r1['id']}/route").status_code == 401
    status(client, r1, first["id"], "PICKED_UP")
    assert [s["kind"] for s in route(client, r1)["stops"] if s["order_id"] == first["id"]] == ["DROPOFF"]
    status(client, r1, first["id"], "DELIVERED")
    assert route(client, r1)["batch_size"] == 1
    finish(client, r1, second)
    finish(client, r3, third)
    assert route(client, r1)["batch_size"] == 0
    for c, order in zip(customers, (first, second, third)):
        snapshot = req(client, "GET", f"/api/orders/{order['id']}", headers=auth(c))
        assert snapshot["status"] == "DELIVERED"


def test_incompatible_order_uses_other_rider(client):
    near = fresh_near()
    a = actors(client, near, riders=2, customers=2, capacity=2)
    r1, r2 = a["riders"]
    c1, c2 = a["customers"]
    restaurant = a["restaurants"][0]
    ping(client, r1, near["lat"], near["lng"])
    ping(client, r2, near["lat"]+.004, near["lng"])
    east = custom_ready(client, c1, restaurant, near,
                        {"lat": near["lat"]+.018, "lng": near["lng"]})
    rider, offer = await_offer(client, [r1,r2], east["id"])
    assert rider["id"] == r1["id"]
    assert accept(client, rider, offer).status_code == 200
    west = custom_ready(client, c2, restaurant, near,
                        {"lat": near["lat"]-.018, "lng": near["lng"]})
    rider, offer = await_offer(client, [r1,r2], west["id"])
    assert rider["id"] == r2["id"], "Excessive detour should not be batched"
    assert accept(client, rider, offer).status_code == 200
    finish(client, r1, east)
    finish(client, r2, west)


def test_surge_reaches_rider_beyond_normal_radius(client):
    near = fresh_near()
    a = actors(client, near, riders=1, customers=2, capacity=2)
    rider, restaurant = a["riders"][0], a["restaurants"][0]
    # 0.055 degrees latitude = approximately 6.12km; default 5km < 6.12km < 7.5km.
    ping(client, rider, near["lat"]+.055, near["lng"])
    first = ready(client, a["customers"][0], restaurant, near)
    time.sleep(2.5)
    assert not offers(client, rider), "A single fresh order must not extend search radius"
    second = ready(client, a["customers"][1], restaurant, near)
    # Keep both orders pending so the pressure remains two until both offers arrive.
    _, o1 = await_offer(client, [rider], first["id"])
    _, o2 = await_offer(client, [rider], second["id"])
    assert accept(client, rider, o1).status_code == 200
    assert accept(client, rider, o2).status_code == 200
    assert route(client, rider)["batch_size"] == 2
    finish(client, rider, first)
    finish(client, rider, second)

def test_nearest_eligible_even_when_farther_batch_is_cheaper(client):
    near = fresh_near()
    a = actors(client, near, riders=2, customers=2, capacity=2)
    occupied, idle = a["riders"]
    restaurant = a["restaurants"][0]
    ping(client, occupied, near["lat"], near["lng"])
    ping(client, idle, near["lat"]+.008, near["lng"])
    first = ready(client, a["customers"][0], restaurant, near)
    r, o = await_offer(client, [occupied, idle], first["id"])
    assert r["id"] == occupied["id"]
    assert accept(client, r, o).status_code == 200
    # Same route would have zero marginal cost for occupied, but idle is nearer.
    ping(client, occupied, near["lat"]+.003, near["lng"])
    ping(client, idle, near["lat"]+.0001, near["lng"])
    second = ready(client, a["customers"][1], restaurant, near)
    r, o = await_offer(client, [occupied, idle], second["id"])
    assert r["id"] == idle["id"], "Marginal mileage must not outrank nearest eligible rider"
    assert accept(client, r, o).status_code == 200
    finish(client, occupied, first)
    finish(client, idle, second)
