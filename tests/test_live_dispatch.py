"""Real HTTP integration tests against the running PostgreSQL/Redis/Celery app.

RUN_LIVE_TESTS=true pytest -q tests/test_live_dispatch.py
The tests only create fresh synthetic actors, orders and payment events.
"""
from concurrent.futures import ThreadPoolExecutor
import os
import time
import uuid

import httpx
import pytest
from scripts.client import auth, signed_payment

pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS","").lower() != "true",
                                reason="Set RUN_LIVE_TESTS=true against an evaluation-only live server")
BASE = os.getenv("BASE_URL","http://127.0.0.1:8000")
SECRET = os.getenv("LIVE_WEBHOOK_SECRET","whsec_aiopen_r2_test")


@pytest.fixture
def client():
    with httpx.Client(base_url=BASE, timeout=20, trust_env=False) as c:
        yield c


def req(client, method, path, **kw):
    r = client.request(method,path,**kw)
    assert r.status_code < 400, (r.status_code,r.text)
    return r.json()


def actors(client, near, riders=2, customers=3, capacity=1):
    return req(client,"POST","/api/eval/actors",json={"riders":riders,"restaurants":1,"customers":customers,
                                                    "near":near,"rider_capacity":capacity})


def ping(client, actor, lat, lng):
    return req(client,"POST",f"/api/riders/{actor['id']}/location",
               headers=auth(actor),json={"lat":lat,"lng":lng})


def create(client, customer, restaurant, near, total=50):
    return req(client,"POST","/api/orders",headers={**auth(customer),"Idempotency-Key":str(uuid.uuid4())},
               json={"restaurant_id":restaurant["id"],"total":total,
                     "pickup":near,"dropoff":{"lat":near["lat"]+.003,"lng":near["lng"]+.003}})


def pay(client, order):
    body, h = signed_payment(order["id"],order["total"],SECRET)
    req(client,"POST","/api/payments/webhook",content=body,headers=h)
    return body,h


def status(client, actor, order_id, state):
    return req(client,"POST",f"/api/orders/{order_id}/status",headers=auth(actor),json={"status":state})


def ready(client, customer, restaurant, near):
    order = create(client,customer,restaurant,near)
    pay(client,order)
    status(client,restaurant,order["id"],"ACCEPTED")
    status(client,restaurant,order["id"],"READY")
    return order


def offers(client, rider):
    return req(client,"GET",f"/api/riders/{rider['id']}/offers",headers=auth(rider))["offers"]


def await_offer(client, riders, order_id=None, timeout=12):
    end = time.monotonic()+timeout
    while time.monotonic()<end:
        for rider in riders:
            for offer in offers(client,rider):
                if order_id is None or offer["order_id"] == order_id:
                    return rider,offer
        time.sleep(.15)
    raise AssertionError("No offer arrived")


def accept(client, rider, offer):
    return client.post(f"/api/riders/{rider['id']}/offers/{offer['offer_id']}/accept",headers=auth(rider))


def test_parallel_dispatch_capacity_and_duplicate_accept(client):
    # Isolated synthetic pickup, far from the manual demo and other tests.
    near = {"lat":24.0,"lng":76.0}
    a = actors(client,near)
    riders, customers, rest = a["riders"],a["customers"],a["restaurants"][0]
    ping(client,riders[0],near["lat"],near["lng"])
    ping(client,riders[1],near["lat"]+.004,near["lng"])
    with ThreadPoolExecutor(max_workers=3) as pool:
        orders = list(pool.map(lambda customer: ready(client,customer,rest,near),customers))
    ids = {o["id"] for o in orders}
    end = time.monotonic()+12
    reservations = []
    while time.monotonic()<end:
        reservations = [(r,o) for r in riders for o in offers(client,r) if o["order_id"] in ids]
        if len(reservations)>=2:
            break
        time.sleep(.15)
    assert len(reservations)==2, reservations
    assert len({r["id"] for r,_ in reservations})==2, "Over-reserved a rider"
    assert len({o["order_id"] for _,o in reservations})==2, "Multiple offers for an order"
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda pair:accept(client,*pair), reservations*2))
    assert all(r.status_code==200 for r in responses),[r.text for r in responses]
    assert len({r.json()["order_id"] for r in responses})==2
    missing = ids-{o["order_id"] for _,o in reservations}
    assert len(missing)==1
    for rider,offer in reservations:
        status(client,rider,offer["order_id"],"PICKED_UP")
        status(client,rider,offer["order_id"],"DELIVERED")
    r,offer = await_offer(client,riders,missing.pop())
    assert accept(client,r,offer).status_code==200
    status(client,r,offer["order_id"],"PICKED_UP")
    status(client,r,offer["order_id"],"DELIVERED")
    for order,customer in zip(orders,customers):
        actual=req(client,"GET",f"/api/orders/{order['id']}",headers=auth(customer))
        assert actual["status"]=="DELIVERED"


def test_timeout_late_accept_and_next_offer(client):
    near={"lat":25.0,"lng":76.0}
    a=actors(client,near,customers=1)
    riders,rest,customer=a["riders"],a["restaurants"][0],a["customers"][0]
    ping(client,riders[0],near["lat"],near["lng"])
    ping(client,riders[1],near["lat"]+.004,near["lng"])
    order=ready(client,customer,rest,near)
    first,offer=await_offer(client,riders,order["id"])
    assert first["id"]==riders[0]["id"], "Not nearest"
    # Wait for a genuine offer deadline while keeping both riders online.
    deadline=time.monotonic()+float(os.getenv("LIVE_OFFER_TIMEOUT","30"))+12
    next_offer=None
    last_ping=0
    while time.monotonic()<deadline:
        if time.monotonic()-last_ping>=5:
            for idx,r in enumerate(riders):
                ping(client,r,near["lat"]+idx*.004,near["lng"])
            last_ping=time.monotonic()
        matching=[o for o in offers(client,riders[1]) if o["order_id"]==order["id"]]
        if matching:
            next_offer=matching[0]
            break
        time.sleep(.25)
    assert next_offer is not None,"Next rider did not receive offer after timeout"
    with ThreadPoolExecutor(max_workers=2) as pool:
        expired,accepted=list(pool.map(lambda pair:accept(client,*pair),[(first,offer),(riders[1],next_offer)]))
    assert expired.status_code==409,expired.text
    assert accepted.status_code==200,accepted.text
    actual=req(client,"GET",f"/api/orders/{order['id']}",headers=auth(customer))
    assert actual["rider_id"]==riders[1]["id"]
    status(client,riders[1],order["id"],"PICKED_UP")
    status(client,riders[1],order["id"],"DELIVERED")


def test_payment_replay_parallel_and_forgery(client):
    near={"lat":26.0,"lng":76.0}
    a=actors(client,near,riders=0,customers=1)
    order=create(client,a["customers"][0],a["restaurants"][0],near)
    body,h=signed_payment(order["id"],order["total"],"wrong-secret")
    assert client.post("/api/payments/webhook",content=body,headers=h).status_code==401
    body,h=signed_payment(order["id"],order["total"],SECRET,timestamp=int(time.time())-301)
    assert client.post("/api/payments/webhook",content=body,headers=h).status_code==401
    body,h=signed_payment(order["id"],order["total"],SECRET)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results=list(pool.map(lambda _:client.post("/api/payments/webhook",content=body,headers=h),range(6)))
    assert sorted(r.status_code for r in results)==[200]+[409]*5, [r.text for r in results]
    assert sum(r.json().get("processed",False) for r in results)==1
    actual=req(client,"GET",f"/api/orders/{order['id']}",headers=auth(a["customers"][0]))
    assert actual["payment_status"]=="PAID"
    body,h=signed_payment(order["id"],order["total"],SECRET)
    assert client.post("/api/payments/webhook",content=body,headers=h).status_code==409


def test_sse_tracking_support(client):
    near={"lat":27.0,"lng":76.0}
    a=actors(client,near,riders=1,customers=1)
    rider,customer,rest=a["riders"][0],a["customers"][0],a["restaurants"][0]
    order=ready(client,customer,rest,near)
    _,offer=await_offer(client,[rider],order["id"])
    assert accept(client,rider,offer).status_code==200
    path=f"/api/orders/{order['id']}/track"
    import json
    with client.stream("GET",path,headers=auth(customer)) as stream:
        assert stream.status_code==200
        lines=stream.iter_lines()
        first=next(json.loads(line[6:]) for line in lines if line.startswith("data: "))
        assert first["status"]=="READY"
        status(client,rider,order["id"],"PICKED_UP")
        ping(client,rider,near["lat"]-.02,near["lng"])
        for _ in range(8):
            farther=next(json.loads(line[6:]) for line in lines if line.startswith("data: "))
            if farther["status"]=="PICKED_UP" and farther["lat"]==near["lat"]-.02:
                break
        assert farther["status"]=="PICKED_UP" and farther["lat"]==near["lat"]-.02
        assert farther["eta_seconds"] is not None and farther["eta_seconds"]>60
        ping(client,rider,near["lat"]+.002,near["lng"]+.002)
        for _ in range(8):
            current=next(json.loads(line[6:]) for line in lines if line.startswith("data: "))
            if current["status"]=="PICKED_UP" and current["lat"]==near["lat"]+.002:
                break
        assert current["status"]=="PICKED_UP" and current["lat"]==near["lat"]+.002
        assert current["eta_minutes"] is not None
        assert current["eta_seconds"] < farther["eta_seconds"], (farther,current)
        support=req(client,"POST","/api/support/ask",headers=auth(customer),
                    json={"order_id":order["id"],"question":"Why is my order late?"})
        assert support["status"]=="PICKED_UP"
        assert support["delay_reason"]=="delivery_travel"
        assert support["tool_calls"][0]["name"]=="fetch_order"
        status(client,rider,order["id"],"DELIVERED")
        delivered=next(json.loads(line[6:]) for line in lines if line.startswith("data: "))
        assert delivered["status"]=="DELIVERED" and delivered["eta_minutes"]==0
        assert delivered["rider_location"] is None
    ping(client,rider,near["lat"]+.01,near["lng"]+.01)
    terminal=req(client,"GET",f"/api/orders/{order['id']}",headers=auth(customer))
    assert terminal["rider_location"] is None and terminal["lat"] is None


def test_offline_rider_excluded(client):
    near={"lat":28.0,"lng":76.0}
    a=actors(client,near,customers=1)
    riders,restaurant,customer=a["riders"],a["restaurants"][0],a["customers"][0]
    ping(client,riders[0],near["lat"],near["lng"])
    # Real elapsed heartbeat window, with no database manipulation.
    time.sleep(float(os.getenv("LIVE_OFFLINE_TIMEOUT","60"))+1)
    ping(client,riders[1],near["lat"]+.005,near["lng"])
    order=ready(client,customer,restaurant,near)
    selected,offer=await_offer(client,riders,order["id"])
    assert selected["id"]==riders[1]["id"], "Silent rider received an offer"
    assert accept(client,selected,offer).status_code==200
    status(client,selected,order["id"],"PICKED_UP")
    status(client,selected,order["id"],"DELIVERED")


def test_concurrent_idempotency_and_rate_limit(client):
    near={"lat":29.0,"lng":76.0}
    a=actors(client,near,riders=0,customers=1)
    customer,restaurant=a["customers"][0],a["restaurants"][0]
    headers={**auth(customer),"Idempotency-Key":str(uuid.uuid4())}
    payload={"restaurant_id":restaurant["id"],"total":88}
    with ThreadPoolExecutor(max_workers=10) as pool:
        responses=list(pool.map(lambda _:client.post("/api/orders",headers=headers,json=payload),range(10)))
    assert all(r.status_code==201 for r in responses),[r.text for r in responses]
    assert len({r.json()["id"] for r in responses})==1
    oid=responses[0].json()["id"]
    report=client.post("/api/orders",headers=headers,json={**payload,"total":89})
    assert report.status_code==409
    # Test on default rate-limit deployment, not an external shared account.
    limit=int(os.getenv("LIVE_SUPPORT_RATE_LIMIT","30"))
    if limit > 0:
        # A fixed-minute bucket might reset during the test. Allow one rollover.
        for _ in range(2*limit+1):
            r=client.post("/api/support/ask",headers=auth(customer),
                          json={"order_id":oid,"question":"Where is my order?"})
            if r.status_code==429:
                break
            assert r.status_code==200, r.text
        assert r.status_code==429, r.text
