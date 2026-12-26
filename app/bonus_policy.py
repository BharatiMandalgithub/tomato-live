"""Pure, deterministic two-order route and surge policies (no DB or network)."""
from dataclasses import dataclass
from itertools import permutations
import math

Point = tuple[float, float]


@dataclass(frozen=True)
class RouteOrder:
    order_id: str
    pickup: Point
    dropoff: Point
    picked_up: bool = False


@dataclass(frozen=True)
class Stop:
    order_id: str
    kind: str
    point: Point


@dataclass(frozen=True)
class Route:
    distance_km: float
    stops: tuple[Stop, ...]
    arrival_km: tuple[float, ...]


def distance(a: Point, b: Point) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2-p1, math.radians(b[1]-a[1])
    x = math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*6371.0088*math.asin(min(1, math.sqrt(max(0, x))))


def feasible_routes(origin: Point, orders: tuple[RouteOrder, ...]):
    """At most four stops: enumerate all pickup-before-dropoff permutations."""
    if not 1 <= len(orders) <= 2 or len({o.order_id for o in orders}) != len(orders):
        raise ValueError('Plan one or two distinct orders')
    stops = tuple(s for o in orders for s in (
        *((Stop(o.order_id, 'PICKUP', o.pickup),) if not o.picked_up else ()),
        Stop(o.order_id, 'DROPOFF', o.dropoff),
    ))
    picked = {o.order_id for o in orders if o.picked_up}
    for path in permutations(stops):
        seen = picked.copy()
        total = 0.0
        prev = origin
        arrivals = []
        for s in path:
            if s.kind == 'PICKUP':
                seen.add(s.order_id)
            elif s.order_id not in seen:
                break
            total += distance(prev, s.point)
            arrivals.append(total)
            prev = s.point
        else:
            yield Route(total, path, tuple(arrivals))


def route_sort_key(route):
    return (route.distance_km, tuple((s.order_id, s.kind) for s in route.stops))


def shortest_route(origin: Point, orders: tuple[RouteOrder, ...]) -> Route:
    return min(feasible_routes(origin, orders), key=route_sort_key)


@dataclass(frozen=True)
class BatchPlan:
    route: Route
    incremental_km: float
    saved_km: float
    max_detour_km: float


def compatible_batch(origin: Point, existing: RouteOrder, incoming: RouteOrder,
                     max_detour_km: float, min_saving_km: float) -> BatchPlan | None:
    """Choose the shortest feasible pair with a per-stop detour budget.

    Compare each stop arrival against the same order served alone from the
    rider's current location. Both orders must retain pickup precedence; neither
    may incur an extra journey beyond the configured bound. This is geographic
    distance, not traffic or road-route optimization.
    """
    if incoming.picked_up or existing.order_id == incoming.order_id:
        return None
    first = shortest_route(origin, (existing,))
    second = shortest_route(origin, (incoming,))
    direct = {(s.order_id, s.kind): km for r in (first, second) for s, km in zip(r.stops, r.arrival_km)}
    options = []
    for route in feasible_routes(origin, (existing, incoming)):
        delay = max(0.0, *(km-direct[(s.order_id,s.kind)] for s,km in zip(route.stops,route.arrival_km)))
        savings = first.distance_km+second.distance_km-route.distance_km
        if delay <= max_detour_km+1e-9 and savings+1e-9 >= min_saving_km:
            options.append(BatchPlan(route, max(0.0, route.distance_km-first.distance_km), savings, delay))
    return min(options,key=lambda p: route_sort_key(p.route), default=None)


@dataclass(frozen=True)
class SurgeDecision:
    active: bool
    pressure_ratio: float
    search_radius_km: float
    reason: str


def surge_decision(backlog: int, free_slots: int, normal_radius_km: float,
                   *, min_orders: int = 2, min_ratio: float = 1.5,
                   multiplier: float = 1.5, max_radius_km: float = 8.0,
                   waiting_seconds: float = 0.0, max_wait_seconds: float = 30.0) -> SurgeDecision:
    """Expand only as a second pass when pressure or a prolonged wait warrants it.

    Backlog includes READY orders awaiting acceptance; free slots exclude
    active assignments and unexpired reservations. Use max(1, free_slots) to
    keep ratios finite and interpretable when rider supply is zero.
    """
    if backlog < 0 or free_slots < 0:
        raise ValueError('Counts must be nonnegative')
    pressure = backlog / max(1, free_slots)
    congested = backlog >= min_orders and pressure >= min_ratio
    aged = waiting_seconds >= max_wait_seconds and free_slots == 0
    reason = 'demand_pressure' if congested else 'prolonged_wait' if aged else 'normal'
    radius = max(normal_radius_km, min(max_radius_km, normal_radius_km*multiplier)) if congested or aged else normal_radius_km
    return SurgeDecision(congested or aged, pressure, radius, reason)

def batch_candidate_priority(pickup_km: float, incremental_km: float, rider_id: str):
    """Mandatory nearest eligible rider first; route efficiency only breaks ties."""
    return pickup_km, incremental_km, rider_id
