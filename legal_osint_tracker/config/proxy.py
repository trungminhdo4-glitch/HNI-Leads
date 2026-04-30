import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ProxyConfig:
    host: str
    port: int
    user: str
    password: str
    enabled: bool

    @property
    def url(self) -> str:
        return f"http://{self.user}:{self.password}@{self.host}:{self.port}"

    @property
    def playwright_proxy(self) -> dict:
        """Proxy-Dict fuer Playwright browser.launch(proxy=...)."""
        return {
            "server": f"http://{self.host}:{self.port}",
            "username": self.user,
            "password": self.password,
        }

    @property
    def is_configured(self) -> bool:
        return bool(self.host and self.port and self.user and self.password)


def load_proxy_config() -> ProxyConfig:
    return ProxyConfig(
        host=os.getenv("PROXY_HOST", "brd.superproxy.io"),
        port=int(os.getenv("PROXY_PORT", "22225")),
        user=os.getenv("PROXY_USER", ""),
        password=os.getenv("PROXY_PASS", ""),
        enabled=os.getenv("PROXY_ENABLED", "false").lower() == "true",
    )
