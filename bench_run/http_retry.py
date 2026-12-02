"""HTTP retry / exponential backoff for coordinator and MCP clients."""

from __future__ import annotations

import os
import time
from typing import Any

RETRY_ENV = "BENCH_RUN_HTTP_RETRIES"
BACKOFF_ENV = "BENCH_RUN_HTTP_BACKOFF"

DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_S = 0.5
_RETRY_STATUSES = frozenset({502, 503, 504})


def load_retry_settings(
    *,
    retries: int | None = None,
    backoff_s: float | None = None,
) -> tuple[int, float]:
    """Return ``(retries, backoff_s)`` from args or env (defaults 3 / 0.5)."""
    if retries is None:
        raw = os.environ.get(RETRY_ENV)
        retries = int(raw) if raw not in (None, "") else DEFAULT_RETRIES
    if backoff_s is None:
        raw_b = os.environ.get(BACKOFF_ENV)
        backoff_s = float(raw_b) if raw_b not in (None, "") else DEFAULT_BACKOFF_S
    return max(0, int(retries)), max(0.0, float(backoff_s))


def request_with_retry(
    client: Any,
    method: str,
    url: str,
    *,
    retries: int | None = None,
    backoff_s: float | None = None,
    **kwargs: Any,
) -> Any:
    """``client.request`` with retries on transport errors and 502/503/504."""
    n, base = load_retry_settings(retries=retries, backoff_s=backoff_s)
    last_exc: BaseException | None = None
    for attempt in range(n + 1):
        try:
            response = client.request(method, url, **kwargs)
            if response.status_code in _RETRY_STATUSES and attempt < n:
                time.sleep(base * (2**attempt))
                continue
            return response
        except Exception as exc:
            # httpx.TransportError / TimeoutException — keep dep-optional here
            name = type(exc).__name__
            retryable = name in {
                "TransportError",
                "TimeoutException",
                "ConnectError",
                "ReadTimeout",
                "WriteTimeout",
                "PoolTimeout",
                "NetworkError",
            } or "timeout" in name.lower() or "connect" in name.lower()
            if not retryable or attempt >= n:
                raise
            last_exc = exc
            time.sleep(base * (2**attempt))
    if last_exc:
        raise last_exc
    raise RuntimeError("request_with_retry exhausted without response")


class RetryingClient:
    """Thin wrapper: get/post/put/delete/request with shared retry settings."""

    def __init__(
        self,
        client: Any,
        *,
        retries: int | None = None,
        backoff_s: float | None = None,
    ) -> None:
        self._client = client
        self.retries, self.backoff_s = load_retry_settings(
            retries=retries, backoff_s=backoff_s
        )

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        return request_with_retry(
            self._client,
            method,
            url,
            retries=self.retries,
            backoff_s=self.backoff_s,
            **kwargs,
        )

    def get(self, url: str, **kwargs: Any) -> Any:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Any:
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> Any:
        return self.request("PUT", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> Any:
        return self.request("DELETE", url, **kwargs)

    def __enter__(self) -> RetryingClient:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
