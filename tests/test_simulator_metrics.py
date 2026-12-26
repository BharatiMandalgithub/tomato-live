"""Dependency-light checks of latency reporting and race policy."""
import asyncio
import unittest
from scripts.simulate import accept_attempts, latency_summary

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

if __name__ == "__main__":
    unittest.main()
