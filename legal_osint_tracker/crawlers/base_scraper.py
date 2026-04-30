from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING, Optional

import requests

from legal_osint_tracker.config.proxy import ProxyConfig, load_proxy_config

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Playwright


class BaseScraper:
    """Shared HTTP helpers with throttling and retry/backoff."""

    def __init__(
        self,
        *,
        delay_seconds: float = 3.0,
        max_retries: int = 3,
        timeout_seconds: int = 30,
        user_agents: Optional[list[str]] = None,
        proxy: Optional[ProxyConfig] = None,
    ) -> None:
        self.delay_seconds = float(delay_seconds)
        self.max_retries = int(max_retries)
        self.timeout_seconds = int(timeout_seconds)
        self.user_agents = user_agents or [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:137.0) Gecko/20100101 Firefox/137.0",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
        ]
        self._last_request_ts = 0.0
        self._session = requests.Session()
        self.proxy = proxy or load_proxy_config()
        if self.proxy.enabled and self.proxy.user and self.proxy.password:
            self._session.proxies.update(
                {
                    "http": self.proxy.url,
                    "https": self.proxy.url,
                }
            )

    def _throttle(self) -> None:
        elapsed = time.time() - self._last_request_ts
        wait = self.delay_seconds - elapsed
        if wait > 0:
            time.sleep(wait)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": random.choice(self.user_agents),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        }

    def get(self, url: str, *, params: Optional[dict] = None) -> str:
        backoff = 1.0
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                self._throttle()
                verify_ssl = not (self.proxy.enabled and self.proxy.is_configured)
                resp = self._session.get(
                    url,
                    params=params,
                    headers=self._headers(),
                    timeout=self.timeout_seconds,
                    verify=verify_ssl,
                )
                self._last_request_ts = time.time()
                if resp.status_code in (429, 503):
                    raise requests.HTTPError(f"retryable_status={resp.status_code}")
                resp.raise_for_status()
                return resp.text
            except (requests.RequestException, requests.HTTPError) as e:
                last_exc = e
                if attempt >= self.max_retries:
                    break
                time.sleep(backoff)
                backoff *= 2
        raise RuntimeError(f"HTTP GET failed for {url}: {last_exc}")

    def launch_browser(self, playwright: "Playwright", *, headless: bool = True) -> "Browser":
        """
        Optionaler Playwright-Proxy: nur bei PROXY_ENABLED=true + Credentials gesetzt.
        Ohne Proxy bleibt der Standard-Launch aktiv.
        """
        launch_kwargs: dict = {"headless": headless}
        if self.proxy.enabled and self.proxy.user and self.proxy.password:
            launch_kwargs["proxy"] = self.proxy.playwright_proxy
        if self.proxy.enabled and self.proxy.is_configured:
            launch_kwargs["args"] = ["--ignore-certificate-errors"]
        return playwright.chromium.launch(**launch_kwargs)

