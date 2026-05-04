import json
import unittest
from unittest.mock import patch

from wyckoff_quant.data.tonghuashun_screener_provider import (
    TonghuashunScreenerProvider,
)


class _FakeResponse:
    def __init__(self, body: str) -> None:
        self._body = body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def read(self) -> bytes:
        return self._body.encode("utf-8")


class TonghuashunScreenerProviderRetryTest(unittest.TestCase):
    def test_fetch_json_retries_after_empty_response(self) -> None:
        provider = TonghuashunScreenerProvider(max_retries=2, retry_delay=0.0)
        responses = [
            _FakeResponse(""),
            _FakeResponse(json.dumps({"status_code": 0, "data": {"codes": []}}, ensure_ascii=False)),
        ]

        def fake_urlopen(request, timeout):  # type: ignore[no-untyped-def]
            del request
            del timeout
            return responses.pop(0)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            payload = provider._fetch_json("https://example.com/mock")

        self.assertEqual(payload["status_code"], 0)

    def test_fetch_json_raises_clear_error_after_retries(self) -> None:
        provider = TonghuashunScreenerProvider(max_retries=2, retry_delay=0.0)

        with patch("urllib.request.urlopen", return_value=_FakeResponse("")):
            with self.assertRaises(RuntimeError) as ctx:
                provider._fetch_json("https://example.com/mock")

        self.assertIn("同花顺接口返回异常", str(ctx.exception))
        self.assertIn("empty response body", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
