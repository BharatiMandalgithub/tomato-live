"""Dependency-light checks of latency reporting and race policy."""
import asyncio
import unittest
from scripts.simulate import RequestBudget, accept_attempts, latency_summary

class SimulatorMetricsTests(unittest.TestCase):
    def test_small_p95_includes_max(self):
        self.assertEqual(latency_summary([5, 1, 4, 3, 2]), (3, 5))

    def test_even_sample_median_and_p95(self):
        self.assertEqual(latency_summary(range(1, 21)), (10.5, 19))

    def test_single_and_empty(self):
        self.assertEqual(latency_summary([.1234]), (.123, .123))
        with self.assertRaises(ValueError):
            latency_summary([])

class SimulatorRaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_requests_overlap_and_first_accept_time_is_used(self):
        arrived = 0
        both_arrived = asyncio.Event()
        async def attempt():
            nonlocal arrived
            arrived += 1
            rank = arrived
            if arrived == 2:
                both_arrived.set()
            await asyncio.wait_for(both_arrived.wait(), .5)
            return {"order_id":"o", "rider_id":"r", "accepted":True}, float(rank)
        result = await accept_attempts(attempt, True, "o", "r")
        self.assertEqual(arrived, 2)
        self.assertEqual(result[1], 1.)

    async def test_expired_offers_are_skipped(self):
        async def conflict():
            raise RuntimeError("POST /accept: 409 expired")
        self.assertIsNone(await accept_attempts(conflict, True, "o", "r"))

    async def test_mixed_success_conflict_fails(self):
        count = 0
        async def attempt():
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError("POST /accept: 409 conflict")
            return {"order_id":"o", "rider_id":"r", "accepted":True}, 1.
        with self.assertRaises(RuntimeError):
            await accept_attempts(attempt, True, "o", "r")

class SimulatorFairnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_lanes_leave_capacity_for_concurrent_accepts(self):
        budget = RequestBudget(8)
        release = asyncio.Event()
        all_background_entered = asyncio.Event()
        active = {"producer": 0, "poll": 0, "ping": 0}
        async def hold(lane):
            async def in_slot():
                async with budget.slot(None if lane == "producer" else lane):
                    active[lane] += 1
                    if sum(active.values()) == 6:
                        all_background_entered.set()
                    await release.wait()
                    active[lane] -= 1
            if lane == "producer":
                async with budget.producers:
                    await in_slot()
            else:
                await in_slot()

        background = [asyncio.create_task(hold(lane))
                      for lane in active for _ in range(6)]
        try:
            await asyncio.wait_for(all_background_entered.wait(), 1)
            self.assertEqual(active, {"producer": 2, "poll": 2, "ping": 2})
            arrived = 0
            both = asyncio.Event()
            async def acceptance():
                nonlocal arrived
                async with budget.slot():
                    arrived += 1
                    if arrived == 2:
                        both.set()
                    await asyncio.wait_for(both.wait(), 1)
            await asyncio.gather(acceptance(), acceptance())
            self.assertEqual(arrived, 2)
        finally:
            release.set()
            await asyncio.gather(*background)

    async def test_small_concurrency_never_exceeds_global_budget(self):
        budget = RequestBudget(2)
        active = peak = 0
        async def request(lane):
            nonlocal active, peak
            async with budget.slot(lane):
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(.001)
                active -= 1
        await asyncio.gather(*(request(lane) for lane in (None, "ping", "poll")
                               for _ in range(6)))
        self.assertEqual(peak, 2)

    async def test_cancelled_request_releases_lane_permit(self):
        budget = RequestBudget(4)
        entered = asyncio.Event()
        async def ping():
            async with budget.slot("ping"):
                entered.set()
                await asyncio.Event().wait()
        task = asyncio.create_task(ping())
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        async def next_ping():
            async with budget.slot("ping"):
                return True
        self.assertTrue(await asyncio.wait_for(next_ping(), 1))


if __name__ == "__main__":
    unittest.main()
