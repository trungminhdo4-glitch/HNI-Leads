"""Begrenzt Google-Sheets-API-Aufrufe (gspread) auf ein konfigurierbares Fenster."""
from __future__ import annotations

import time
from typing import List


class SheetRateLimiter:
    """Stellt sicher, dass max. N Requests pro Zeitfenster an Google Sheets gehen."""

    def __init__(self, max_requests: int = 55, window_seconds: int = 60):
        self._timestamps: List[float] = []
        self._max = max_requests
        self._window = window_seconds

    def wait_if_needed(self) -> None:
        now = time.monotonic()
        self._timestamps = [t for t in self._timestamps if now - t < self._window]
        if len(self._timestamps) >= self._max:
            sleep_time = self._window - (now - self._timestamps[0])
            if sleep_time > 0:
                time.sleep(sleep_time)
            now = time.monotonic()
            self._timestamps = [t for t in self._timestamps if now - t < self._window]
        self._timestamps.append(time.monotonic())


# Ein gemeinsamer Limiter für alle Sheet-Schreibpfade im Prozess.
default_sheet_rate_limiter = SheetRateLimiter(max_requests=55, window_seconds=60)
