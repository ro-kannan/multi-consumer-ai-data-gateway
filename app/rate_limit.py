from fastapi import Request  # used by _api_key_func
from slowapi import Limiter

from app.config import CONSUMER_CONFIG


def _api_key_func(request: Request) -> str:
    """Rate limit bucket = the API key itself (not the caller's IP).

    This means all servers sharing one team key share one bucket — correct
    for service-to-service APIs where teams have key-level quotas.

    Production gap: MemoryStorage (default) is per-process. With multiple
    API instances behind a load balancer, each holds its own counter, making
    the effective limit N × configured_limit. Fix: RedisStorage so counters
    are shared across all instances.
    """
    return request.headers.get("X-API-Key", request.client.host)


def dynamic_limit(key: str) -> str:
    """Returns the rate limit string for the calling consumer.

    slowapi calls this with the result of _api_key_func(request) — the API key
    string (or IP fallback). Parameter must be named 'key' so slowapi routes it
    correctly via LimitGroup.__iter__.

    Each team key has its own limit defined in CONSUMER_CONFIG:
      underwriting → 100/minute (high-frequency automated scoring)
      collections  → 50/minute
      finance      → 30/minute  (human-driven, lower volume)
    Unknown keys fall back to a tight default.
    """
    consumer = CONSUMER_CONFIG.get(key)
    if consumer:
        return consumer["rate_limit"]
    return "10/minute"


limiter = Limiter(key_func=_api_key_func)
