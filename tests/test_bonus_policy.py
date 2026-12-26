"""Pure route and demand policy tests, runnable without external services."""
import unittest

from app.bonus_policy import RouteOrder, batch_candidate_priority, compatible_batch, distance, shortest_route, surge_decision


class BonusPolicyTests(unittest.TestCase):
    def setUp(self):
        self.origin = (18.5, 73.8)
        self.first = RouteOrder("A", self.origin, (18.51, 73.81))
        self.aligned = RouteOrder("B", (18.5001, 73.8001), (18.511, 73.811))

    def test_aligned_batch_saves_distance_and_respects_precedence(self):
        result = compatible_batch(self.origin, self.first, self.aligned, .75, .1)
        self.assertIsNotNone(result)
        self.assertGreater(result.saved_km, .1)
        self.assertLessEqual(result.max_detour_km, .75)
        for order in (self.first, self.aligned):
            stops = [s.kind for s in result.route.stops if s.order_id == order.order_id]
            self.assertEqual(stops, ["PICKUP", "DROPOFF"])

    def test_opposite_directions_rejected(self):
        opposite = RouteOrder("C", self.origin, (18.49, 73.79))
        self.assertIsNone(compatible_batch(self.origin, self.first, opposite, .75, .1))

    def test_picked_up_order_has_no_repeated_pickup(self):
        carried = RouteOrder("A", self.origin, self.first.dropoff, True)
        result = compatible_batch(self.origin, carried, self.aligned, .75, .1)
        self.assertIsNotNone(result)
        self.assertEqual([s.kind for s in result.route.stops if s.order_id == "A"], ["DROPOFF"])
        self.assertEqual(len(result.route.stops), 3)

    def test_insufficient_saving_rejected(self):
        self.assertIsNone(compatible_batch(self.origin, self.first, self.aligned, .75, 20))

    def test_duplicate_and_three_order_routes_rejected(self):
        with self.assertRaises(ValueError):
            shortest_route(self.origin, (self.first, self.first))
        with self.assertRaises(ValueError):
            shortest_route(self.origin, (self.first, self.aligned, RouteOrder("C", self.origin, self.origin)))

    def test_deterministic_route(self):
        a = shortest_route(self.origin, (self.first, self.aligned))
        b = shortest_route(self.origin, (self.aligned, self.first))
        self.assertEqual(a, b)

    def test_nearest_rider_beats_farther_zero_incremental_batch(self):
        incoming = RouteOrder("new", (18.52, 73.85), (18.53, 73.86))
        existing = RouteOrder("old", incoming.pickup, incoming.dropoff)
        near, far = (18.5201, 73.85), (18.523, 73.85)
        plan = compatible_batch(far, existing, incoming, .75, .1)
        self.assertIsNotNone(plan)
        self.assertLess(plan.incremental_km, shortest_route(near, (incoming,)).distance_km)
        self.assertLess(batch_candidate_priority(distance(near, incoming.pickup),
                        shortest_route(near, (incoming,)).distance_km, "idle"),
                        batch_candidate_priority(distance(far, incoming.pickup), plan.incremental_km, "batch"))

    def test_equal_pickup_distance_prefers_batch_saving(self):
        self.assertLess(batch_candidate_priority(.1, .05, "batch"), batch_candidate_priority(.1, 1.2, "idle"))

    def test_no_surge_when_supply_is_sufficient(self):
        decision = surge_decision(3, 4, 5)
        self.assertFalse(decision.active)
        self.assertEqual(decision.search_radius_km, 5)

    def test_pressure_expands_search(self):
        decision = surge_decision(2, 0, 5)
        self.assertTrue(decision.active)
        self.assertEqual(decision.reason, "demand_pressure")
        self.assertEqual(decision.search_radius_km, 7.5)

    def test_age_fallback_and_maximum_radius(self):
        self.assertFalse(surge_decision(1, 0, 5, waiting_seconds=29).active)
        decision = surge_decision(1, 0, 6, waiting_seconds=31)
        self.assertTrue(decision.active)
        self.assertEqual(decision.reason, "prolonged_wait")
        self.assertEqual(decision.search_radius_km, 8)
        self.assertEqual(surge_decision(5, 0, 10).search_radius_km, 10)
        self.assertFalse(surge_decision(1, 1, 5, waiting_seconds=100).active)


if __name__ == "__main__":
    unittest.main()
