"""Run end-to-end synthetic traffic against a running Tomato Live validation deployment."""
import argparse
import asyncio
import json
import math
import random
import statistics
import sys
import time
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager

import httpx
from scripts.client import auth, signed_payment


def latency_summary(values):
    sorted_values = sorted(values)
    if not sorted_values:
        raise ValueError("No latency measurements")
    return round(statistics.median(sorted_values), 3), round(
        sorted_values[math.ceil(len(sorted_values)*.95)-1], 3)


async def accept_attempts(attempt, race, oid, rid):
    """Run one or two accepts; an expired offer may conflict, but a mixed
    success/conflict must not pass the idempotent-acceptance race."""
    results = await asyncio.gather(*(attempt() for _ in range(2 if race else 1)),
                                   return_exceptions=True)
    conflicts = [r for r in results if isinstance(r, RuntimeError) and ": 409 " in str(r)]
    if len(conflicts) == len(results):
        return None
    for result in results:
        if isinstance(result, BaseException):
            raise result
    assert all(r[0]["order_id"] == oid and r[0]["rider_id"] == rid
               and r[0]["accepted"] for r in results), "Mismatched acceptance"
    return min(results, key=lambda r: r[1])


class RequestBudget:
    """Bound independent background lanes before entering the shared HTTP pool.

    Whole order workflows are admitted in bounded batches, rather than queuing
    all order creations before any payment or READY transition. Poll/ping lanes
    cannot consume every slot needed for an acceptance or delivery.
    """
    def __init__(self, concurrency):
        self.total = asyncio.Semaphore(concurrency)
        self.producers = asyncio.Semaphore(max(1, concurrency // 3))
        self.background = {name: asyncio.Semaphore(max(1, concurrency // 4))
                           for name in ("poll", "ping")}

    @asynccontextmanager
    async def slot(self, lane=None):
        if lane is None:
            async with self.total:
                yield
        else:
            async with self.background[lane]:
                async with self.total:
                    yield


async def simulate(args):
    start = time.monotonic()
    budget = RequestBudget(args.concurrency)
    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=30, trust_env=False,
                                 limits=httpx.Limits(max_connections=args.concurrency,
                                                     max_keepalive_connections=args.concurrency)) as client:
        async def request(method, path, *, lane=None, **kwargs):
            async with budget.slot(lane):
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
        first_ready = asyncio.Event()
        ready_confirmed = set()
        seen_offers = set()
        offer_conflicts = 0

        async def produce(i):
            async with budget.producers:
                await produce_order(i)

        async def produce_order(i):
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
            ready_confirmed.add(oid)
            first_ready.set()

        async def producer():
            await asyncio.gather(*(produce(i) for i in range(args.orders)))
            ready_event.set()

        async def moving_riders():
            while not done_event.is_set():
                await asyncio.gather(*(request("POST",f"/api/riders/{r['id']}/location",headers=auth(r), lane="ping",
                                               json={"lat":args.lat+random.uniform(-0.005,0.005),
                                                     "lng":args.lng+random.uniform(-0.005,0.005)}) for r in riders))
                try:
                    await asyncio.wait_for(done_event.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass

        async def work_rider(rider):
            nonlocal max_active, offer_conflicts
            rid = rider["id"]
            await first_ready.wait()
            while not done_event.is_set():
                offers = (await request("GET", f"/api/riders/{rid}/offers", headers=auth(rider), lane="poll"))["offers"]
                valid_orders = []
                for offer in offers:
                    oid = offer["order_id"]
                    if oid not in orders:
                        continue  # Never accept an unrelated order in a shared demo.
                    seen_offers.add(offer["offer_id"])
                    async def attempt():
                        result = await request("POST",f"/api/riders/{rid}/offers/{offer['offer_id']}/accept",headers=auth(rider))
                        return result, time.monotonic()

                    result = await accept_attempts(attempt, args.race, oid, rid)
                    if result is None:
                        offer_conflicts += 1
                        continue
                    response, accepted_at = result
                    if oid in accepted and accepted[oid] != rid:
                        raise AssertionError("Double assignment detected")
                    accepted[oid] = rid
                    if oid in done or oid in active[rid]:
                        continue
                    first_offer_seconds[oid] = accepted_at - ready_times[oid]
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
            if len(done) != args.orders or not ready_event.is_set():
                print(json.dumps({
                    "status": "incomplete",
                    "orders_requested": args.orders,
                    "orders_created_responses": len(orders),
                    "ready_responses": len(ready_confirmed),
                    "accepted_responses": len(accepted),
                    "delivered_responses": len(done),
                    "offers_seen": len(seen_offers),
                    "all_conflict_accept_attempts": offer_conflicts,
                    "elapsed_seconds": round(time.monotonic() - start, 2),
                    "scope": "Partial client observations only; not final database verification"
                }, indent=2), file=sys.stderr, flush=True)
        assert ready_event.is_set() and len(done) == args.orders and len(accepted) == args.orders
        # Independently check final authoritative API records and rider identity.
        async def verify(oid, customer):
            order = await request("GET",f"/api/orders/{oid}",headers=auth(customer))
            assert order["status"] == "DELIVERED" and order["rider_id"] == accepted[oid], order
        await asyncio.gather(*(verify(oid, customer) for oid,customer in orders.items()))
        p50, p95 = latency_summary(first_offer_seconds.values())
        report = {"orders_created":len(orders),"riders":len(riders),"orders_assigned":len(accepted),
                  "orders_delivered":len(done),"max_observed_orders_per_rider":max_active,
                  "double_assignments":0,"capacity_violations":0,
                  "ready_to_accept_p50_seconds":p50,
                  "ready_to_accept_p95_seconds":p95,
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
    parser.add_argument("--timeout", type=float, default=120, help="Overall benchmark deadline including actor creation and final verification")
    parser.add_argument("--delivery-delay", type=float, default=0.2)
    parser.add_argument("--race", action="store_true", help="Send two concurrent acceptance requests for each offer")
    args = parser.parse_args()
    if min(args.riders,args.orders,args.concurrency,args.capacity,args.timeout) <= 0:
        parser.error("Positive counts are required")
    if args.riders>1000 or args.capacity>20:
        parser.error("Evaluation hook limits riders to 1000 and capacity to 20")
    asyncio.run(asyncio.wait_for(simulate(args), timeout=args.timeout))


if __name__ == "__main__":
    main()
