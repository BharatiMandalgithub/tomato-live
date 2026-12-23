import json
import time
import redis
from app.config import settings

_client = None


def get_redis():
    global _client
    if _client is None:
        options = dict(decode_responses=True, socket_timeout=0.5, socket_connect_timeout=0.3)
        if settings.redis_max_connections is None:
            _client = redis.Redis.from_url(settings.redis_url, **options)
        else:
            pool = redis.BlockingConnectionPool.from_url(
                settings.redis_url, max_connections=settings.redis_max_connections,
                timeout=1, **options)
            _client = redis.Redis(connection_pool=pool)
    return _client


def publish_order_event(order_id: str, payload: dict):
    try:
        get_redis().publish(f"order:{order_id}", json.dumps(payload))
    except redis.RedisError:
        # SQL remains authoritative if the cache is down.
        pass


def index_location(rider_id, lat, lng, timestamp):
    try:
        r = get_redis()
        # Pipeline reduces round-trips.
        with r.pipeline(transaction=True) as p:
            p.geoadd("tomato:riders", (lng, lat, rider_id))
            p.set(f"tomato:rider:{rider_id}:last_seen", timestamp,
                  ex=settings.location_offline_seconds * 2)
            p.execute()
    except redis.RedisError:
        pass


_LIMIT_SCRIPT = """
local n=redis.call('INCR',KEYS[1])
if n==1 then redis.call('EXPIRE',KEYS[1],120) end
return n
"""


def rate_allowed(actor_id, scope, limit):
    if limit <= 0:
        return True
    try:
        bucket = int(time.time() // 60)
        n = get_redis().eval(_LIMIT_SCRIPT, 1, f"tomato:limit:{scope}:{actor_id}:{bucket}")
        return n <= limit
    except redis.RedisError:
        # Fail open rather than making the authenticated API unavailable.
        return True
