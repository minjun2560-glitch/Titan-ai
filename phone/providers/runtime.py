"""Local provider call controls; no transport or live API integration is included."""

import hashlib
import json
import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping, Optional


class ProviderCallError(RuntimeError):
    retryable = False


class ProviderAuthenticationError(ProviderCallError):
    pass


class ProviderConfigurationError(ProviderCallError):
    pass


class ProviderRateLimitError(ProviderCallError):
    retryable = True

    def __init__(self, message="provider rate limit", retry_after=None, code=None):
        super().__init__(message)
        self.retry_after = retry_after
        self.code = code


class TransientProviderError(ProviderCallError):
    retryable = True

    def __init__(self, message="temporary provider failure", code=None):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ProviderPolicy:
    enabled: bool = False
    requests_per_second: Optional[float] = None
    max_retries: int = 2
    base_backoff_seconds: float = 0.5
    max_backoff_seconds: float = 8.0
    cache_ttl_seconds: float = 0.0
    jitter_fraction: float = 0.1

    def __post_init__(self):
        if self.requests_per_second is not None and self.requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive or None")
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if min(self.base_backoff_seconds, self.max_backoff_seconds,
               self.cache_ttl_seconds, self.jitter_fraction) < 0:
            raise ValueError("provider timing settings cannot be negative")


# Independent policies, disabled until there is a reviewed live integration.
# Hana's documented 10 requests/second limit is its own configurable setting.
# KIS stays unset because the current numeric limit was not verified in research.
PROVIDER_POLICIES = {
    "hana": ProviderPolicy(enabled=False, requests_per_second=10.0),
    "kis": ProviderPolicy(enabled=False, requests_per_second=None),
}


@dataclass(frozen=True)
class ProviderErrorEvent:
    provider: str
    endpoint: str
    error_kind: str
    occurred_at: str
    attempt: int
    will_retry: bool
    error_code: Optional[str] = None


@dataclass
class _Flight:
    event: threading.Event
    result: object = None
    error: Optional[BaseException] = None


def make_cache_key(provider: str, endpoint: str, params: Mapping) -> str:
    """Hash normalized query parameters; reject accidental credential caching."""
    forbidden = {"appkey", "app_key", "appsecret", "app_secret", "access_token",
                 "authorization", "token", "secret"}
    if any(str(key).lower() in forbidden for key in params):
        raise ValueError("credentials must not be included in provider cache keys")
    payload = json.dumps(params, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{provider}\0{endpoint}\0{payload}".encode()).hexdigest()


class ProviderCallManager:
    """Per-provider limiter, bounded retry, in-flight coalescing and memory cache."""

    def __init__(self, policies=None, *, clock=time.monotonic, sleep=time.sleep,
                 random_value=random.random, error_sink: Optional[Callable] = None):
        self.policies = dict(PROVIDER_POLICIES if policies is None else policies)
        self._clock = clock
        self._sleep = sleep
        self._random = random_value
        self._error_sink = error_sink
        self._lock = threading.RLock()
        self._next_call_at = {}
        self._cache = {}
        self._inflight = {}
        self.error_events = []

    def _policy(self, provider):
        policy = self.policies.get(provider)
        if policy is None or not policy.enabled:
            raise ProviderConfigurationError(f"Provider is disabled: {provider}")
        if policy.requests_per_second is None:
            raise ProviderConfigurationError(f"Rate limit is not configured: {provider}")
        return policy

    def _acquire(self, provider, policy):
        interval = 1.0 / policy.requests_per_second
        with self._lock:
            now = self._clock()
            due = self._next_call_at.get(provider, now)
            wait = max(0.0, due - now)
            self._next_call_at[provider] = max(now, due) + interval
        if wait:
            self._sleep(wait)

    def _record_error(self, event):
        with self._lock:
            self.error_events.append(event)
        if self._error_sink is not None:
            self._error_sink(event)

    def _retry_delay(self, exc, policy, retry_index):
        exponential = min(policy.max_backoff_seconds,
                          policy.base_backoff_seconds * (2 ** retry_index))
        retry_after = getattr(exc, "retry_after", None)
        delay = max(exponential, float(retry_after or 0))
        return delay + delay * policy.jitter_fraction * self._random()

    def call(self, provider: str, endpoint: str, params: Mapping,
             operation: Callable[[], object], *, cache_ttl_seconds=None):
        policy = self._policy(provider)
        cache_key = make_cache_key(provider, endpoint, params)
        ttl = policy.cache_ttl_seconds if cache_ttl_seconds is None else cache_ttl_seconds
        if ttl < 0:
            raise ValueError("cache TTL cannot be negative")

        with self._lock:
            cached = self._cache.get(cache_key)
            now = self._clock()
            if cached is not None:
                expires_at, value = cached
                if now < expires_at:
                    return value
                del self._cache[cache_key]
            flight = self._inflight.get(cache_key)
            owner = flight is None
            if owner:
                flight = _Flight(threading.Event())
                self._inflight[cache_key] = flight

        if not owner:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return flight.result

        try:
            for attempt in range(1, policy.max_retries + 2):
                self._acquire(provider, policy)
                try:
                    result = operation()
                    with self._lock:
                        if ttl:
                            self._cache[cache_key] = (self._clock() + ttl, result)
                    flight.result = result
                    return result
                except Exception as exc:
                    retry = bool(getattr(exc, "retryable", False)) and attempt <= policy.max_retries
                    event = ProviderErrorEvent(
                        provider=provider,
                        endpoint=endpoint,
                        error_kind=type(exc).__name__,
                        occurred_at=datetime.now(timezone.utc).isoformat(),
                        attempt=attempt,
                        will_retry=retry,
                        error_code=getattr(exc, "code", None),
                    )
                    self._record_error(event)
                    if not retry:
                        raise
                    self._sleep(self._retry_delay(exc, policy, attempt - 1))
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            with self._lock:
                self._inflight.pop(cache_key, None)
                flight.event.set()

    def clear_cache(self):
        with self._lock:
            self._cache.clear()
