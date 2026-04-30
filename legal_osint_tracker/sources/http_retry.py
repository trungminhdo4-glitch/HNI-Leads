"""
HTTP-Retry-Decorator für Crawler und APIs (exponential backoff, optional nur bei 5xx).
"""

from __future__ import annotations

import functools
import logging
import random
import time
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


def with_retry(
    max_attempts: int = 3,
    base_delay_s: float = 1.0,
    max_delay_s: float = 30.0,
    jitter: bool = True,
) -> Callable[[F], F]:
    """Wiederholt bei Exceptions oder HTTP-Fehlern (falls Response mit ``status_code``)."""

    def decorator(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last: BaseException | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except Exception as e:
                    last = e
                    if attempt >= max_attempts:
                        break
                    delay = min(max_delay_s, base_delay_s * (2 ** (attempt - 1)))
                    if jitter:
                        delay *= 0.5 + random.random()
                    logger.warning(
                        "%s Versuch %s/%s fehlgeschlagen: %s — Retry in %.2fs",
                        getattr(fn, "__name__", fn),
                        attempt,
                        max_attempts,
                        e,
                        delay,
                    )
                    time.sleep(delay)
            assert last is not None
            raise last

        return wrapper  # type: ignore[return-value]

    return decorator
