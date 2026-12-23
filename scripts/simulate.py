"""Run end-to-end synthetic traffic against a running Tomato Live validation deployment."""
import argparse
import asyncio
import json
import random
import time
import uuid
from collections import defaultdict

import httpx
from scripts.client import auth, signed_payment


async def simulate(args):
    start = time.monotonic()
    semaphore = asyncio.Semaphore(args.concurrency)
    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=30, trust_env=False,
                                 limits=httpx.Limits(max_connections=args.concurrency,
                                                     max_keepalive_connections=args.concurrency)) as client:
        async def request(method, path, **kwargs):
            async with semaphore:
                response = await client.request(method, path, **kwargs)
            if response.status_code >= 400:
                raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
            return response.json()

        actors = await request("POST", "/api/eval/actors", json={
            "riders": args.riders, "restaurants": min(12, args.orders),
            "customers": min(100, args.orders), "near": {"lat": args.lat, "lng": args.lng},
            "rider_capacity": args.capacity})
        riders, restaurants, customers = actors["riders"], actors["restaurants"], actors["customers"]
        orders = {}
        accepted = {}
        active = defaultdict(set)
        done = set()
        max_active = 0
        first_offer_seconds = {}
        ready_times = {}
        done_event = asyncio.Event()
        ready_event = asyncio.Event()

        async def produce(i):
            customer, restaurant = customers[i % len(customers)], restaurants[i % len(restaurants)]
            order = await request("POST", "/api/orders",
                                 headers={**auth(customer), "Idempotency-Key":f"sim-{uuid.uuid4()}"},
                                 json={"restaurant_id":restaurant["id"], "total":150 + i % 50,
                                       "dropoff":{"lat":args.lat+random.uniform(-0.005,0.005),
                                                  "lng":args.lng+random.uniform(-0.005,0.005)}})
            oid = order["id"]
            orders[oid] = customer
            body, headers = signed_payment(oid, order["total"], args.secret)
            await request("POST","/api/payments/webhook",content=body,headers=headers)
            await request("POST",f"/api/orders/{oid}/status",headers=auth(restaurant),json={"status":"ACCEPTED"})
            ready_times[oid] = time.monotonic()
            await request("POST",f"/api/orders/{oid}/status",headers=auth(restaurant),json={"status":"READY"})

        async def producer():
            await asyncio.gather(*(produce(i) for i in range(args.orders)))
            ready_event.set()

        async def moving_riders():
            while not done_event.is_set():
                await asyncio.gather(*(request("POST",f"/api/riders/{r['id']}/location",headers=auth(r),
                                               json={"lat":args.lat+random.uniform(-0.005,0.005),
                                                     "lng":args.lng+random.uniform(-0.005,0.005)}) for r in riders))
                try:
                    await asyncio.wait_for(done_event.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass

        async def work_rider(rider):
            nonlocal max_active
            rid = rider["id"]
            while not done_event.is_set():
                offers = (await request("GET", f"/api/riders/{rid}/offers", headers=auth(rider)))["offers"]
                valid_orders = []
                for offer in offers:
                    oid = offer["order_id"]
                    try:
                        response = await request("POST",f"/api/riders/{rid}/offers/{offer['offer_id']}/accept",headers=auth(rider))
                    except RuntimeError as exc:
                        if "409" in str(exc):
                            continue
                        raise
                    if args.race:
                        # A duplicate concurrent/retried accept must return the same assignment.
                        duplicate = await request("POST",f"/api/riders/{rid}/offers/{offer['offer_id']}/accept",headers=auth(rider))
                        assert duplicate["rider_id"] == response["rider_id"]
                    if oid in accepted and accepted[oid] != rid:
                        raise AssertionError("Double assignment detected")
                    accepted[oid] = rid
                    if oid in done or oid in active[rid]:
                        continue
                    first_offer_seconds[oid] = time.monotonic() - ready_times.get(oid,time.monotonic())
                    active[rid].add(oid)
                    max_active = max(max_active, len(active[rid]))
                    assert len(active[rid]) <= rider["capacity"], "Capacity exceeded"
                    valid_orders.append((oid, response["order"]["dropoff"]))
                if valid_orders:
                    for oid, _ in valid_orders:
                        await request("POST",f"/api/orders/{oid}/status",headers=auth(rider),json={"status":"PICKED_UP"})
                    for oid, dropoff in valid_orders:
                        await asyncio.sleep(args.delivery_delay)
                        await request("POST",f"/api/riders/{rid}/location",headers=auth(rider),json=dropoff)
                        await request("POST",f"/api/orders/{oid}/status",headers=auth(rider),json={"status":"DELIVERED"})
                        active[rid].remove(oid)
                        done.add(oid)
                    if len(done) == args.orders:
                        done_event.set()
                else:
                    await asyncio.sleep(0.4)

        tasks = [asyncio.create_task(producer()), asyncio.create_task(moving_riders()),
                 *(asyncio.create_task(work_rider(rider)) for rider in riders)]
        try:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=args.timeout)
        finally:
            done_event.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert ready_event.is_set() and len(done) == args.orders and len(accepted) == args.orders
        # Independently check final authoritative API records and rider identity.
        async def verify(oid, customer):
            order = await request("GET",f"/api/orders/{oid}",headers=auth(customer))
            assert order["status"] == "DELIVERED" and order["rider_id"] == accepted[oid], order
        await asyncio.gather(*(verify(oid, customer) for oid,customer in orders.items()))
        latencies = sorted(first_offer_seconds.values())
        report = {"orders_created":len(orders),"riders":len(riders),"orders_assigned":len(accepted),
                  "orders_delivered":len(done),"max_observed_orders_per_rider":max_active,
                  "double_assignments":0,"capacity_violations":0,
                  "ready_to_accept_p50_seconds":round(latencies[len(latencies)//2],3),
                  "ready_to_accept_p95_seconds":round(latencies[max(0,int(len(latencies)*0.95)-1)],3),
                  "elapsed_seconds":round(time.monotonic()-start,2)}
        print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--capacity", type=int, default=2)
    parser.add_argument("--lat", type=float, default=18.52)
    parser.add_argument("--lng", type=float, default=73.85)
    parser.add_argument("--secret", default="whsec_aiopen_r2_test")
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--delivery-delay", type=float, default=0.2)
    parser.add_argument("--race", action="store_true", help="Retry successful offer acceptance")
    args = parser.parse_args()
    if min(args.riders,args.orders,args.concurrency,args.capacity) <= 0:
        parser.error("Positive counts are required")
    if args.riders>1000 or args.capacity>20:
        parser.error("Evaluation hook limits riders to 1000 and capacity to 20")
    asyncio.run(simulate(args))


if __name__ == "__main__":
    main()
