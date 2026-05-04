from __future__ import annotations

import json
import random
import tempfile
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

import requests
from requests import Response

from wyckoff_quant.core.paper_trading_engine import REPO_ROOT


DEFAULT_INTEL_CACHE_ROOT = REPO_ROOT / "runtime" / "intel_cache"
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_DELAY_MIN_SECONDS = 1.5
DEFAULT_DELAY_MAX_SECONDS = 3.5
RETRYABLE_STATUS_CODES = {429, 503}
RETRY_BACKOFF_SECONDS = (1.0, 2.0, 4.0)
DEFAULT_USER_AGENTS = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.4; rv:124.0) "
    "Gecko/20100101 Firefox/124.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) "
    "Gecko/20100101 Firefox/123.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
)


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        delete=False,
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temp_path = Path(handle.name)
    temp_path.replace(path)


class BaseIntelProvider(ABC):
    source_name = "base"
    referer = "https://www.google.com/"

    def __init__(
        self,
        *,
        cache_root: str | Path = DEFAULT_INTEL_CACHE_ROOT,
        session: requests.Session | None = None,
        sleep_func: Callable[[float], None] | None = None,
        random_uniform: Callable[[float, float], float] | None = None,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self.cache_root = Path(cache_root)
        self.session = session or requests.Session()
        self.sleep_func = sleep_func or time.sleep
        self.random_uniform = random_uniform or random.uniform
        self.now_provider = now_provider or (lambda: datetime.now().astimezone())

    @abstractmethod
    def fetch(self) -> dict[str, Any]:
        ...

    def fetch_safe(self) -> dict[str, Any]:
        try:
            payload = self.fetch()
        except (
            OSError,
            TypeError,
            ValueError,
            KeyError,
            IndexError,
            json.JSONDecodeError,
            requests.RequestException,
        ) as exc:
            return self._error_result(str(exc))
        if not isinstance(payload, dict):
            return self._error_result("provider payload must be a dict")
        return payload

    def cache_path(self, filename: str | None = None) -> Path:
        return self.cache_root / (filename or f"{self.source_name}.json")

    def load_cache(
        self,
        *,
        max_age_minutes: int | None,
        filename: str | None = None,
    ) -> dict[str, Any] | None:
        path = self.cache_path(filename)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        fetched_at = str(payload.get("fetched_at") or "").strip()
        if not fetched_at:
            return None
        try:
            fetched_time = datetime.fromisoformat(fetched_at)
        except ValueError:
            return None
        if max_age_minutes is not None:
            age_limit = timedelta(minutes=max_age_minutes)
            try:
                if self.now_provider() - fetched_time > age_limit:
                    return None
            except TypeError:
                return None
        return payload

    def save_cache(self, payload: Mapping[str, Any], *, filename: str | None = None) -> None:
        _write_json_atomic(self.cache_path(filename), payload)

    def _error_result(self, message: str) -> dict[str, Any]:
        return {
            "error": message,
            "source": self.source_name,
        }

    def _now_iso(self) -> str:
        return self.now_provider().isoformat(timespec="seconds")

    def _sleep_before_fetch(self) -> None:
        delay = self.random_uniform(
            DEFAULT_DELAY_MIN_SECONDS,
            DEFAULT_DELAY_MAX_SECONDS,
        )
        self.sleep_func(delay)

    def _browser_headers(self, *, referer: str | None = None) -> dict[str, str]:
        return {
            "User-Agent": random.choice(DEFAULT_USER_AGENTS),
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "application/json;q=0.8,*/*;q=0.7"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate",
            "Referer": referer or self.referer,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }

    def _get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        referer: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Response:
        self._sleep_before_fetch()
        response: Response | None = None
        for attempt, backoff in enumerate(RETRY_BACKOFF_SECONDS, start=1):
            response = self.session.get(
                url,
                params=params,
                headers=self._browser_headers(referer=referer),
                timeout=timeout,
            )
            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt == len(RETRY_BACKOFF_SECONDS):
                    response.raise_for_status()
                self.sleep_func(backoff)
                continue
            response.raise_for_status()
            return response
        if response is None:
            raise ValueError(f"{self.source_name} 未获得响应")
        response.raise_for_status()
        return response

    def _get_text(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        referer: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> str:
        return self._get(url, params=params, referer=referer, timeout=timeout).text

    def _get_json(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        referer: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> Any:
        return self._get(url, params=params, referer=referer, timeout=timeout).json()
