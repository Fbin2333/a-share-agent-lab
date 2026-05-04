from __future__ import annotations

import unittest
from unittest.mock import patch

from wyckoff_quant.data.eastmoney_provider import EastmoneyProvider


class EastmoneyProviderTests(unittest.TestCase):
    def test_with_overrides_keeps_unspecified_fields(self) -> None:
        provider = EastmoneyProvider(timeout=20.0, user_agent="UA", max_retries=3, retry_delay=0.5)

        child = provider.with_overrides(timeout=4.0, max_retries=1)

        self.assertEqual(4.0, child.timeout)
        self.assertEqual("UA", child.user_agent)
        self.assertEqual(1, child.max_retries)
        self.assertEqual(0.5, child.retry_delay)

    def test_get_a_share_list_paginates_until_total_count(self) -> None:
        provider = EastmoneyProvider()
        calls: list[str] = []

        def fake_fetch(url: str) -> dict:
            calls.append(url)
            if "pn=1" in url:
                return {
                    "data": {
                        "total": 250,
                        "diff": [
                            {"f12": f"600{idx:03d}", "f14": f"股票{idx}", "f2": 10 + idx, "f3": 1.2, "f20": 1000000000}
                            for idx in range(100)
                        ],
                    }
                }
            if "pn=2" in url:
                return {
                    "data": {
                        "total": 250,
                        "diff": [
                            {"f12": f"601{idx:03d}", "f14": f"股票{100 + idx}", "f2": 10 + idx, "f3": -0.5, "f20": 2000000000}
                            for idx in range(100)
                        ],
                    }
                }
            return {
                "data": {
                    "total": 250,
                    "diff": [
                        {"f12": f"603{idx:03d}", "f14": f"股票{200 + idx}", "f2": 10 + idx, "f3": 0.0, "f20": 3000000000}
                        for idx in range(50)
                    ],
                }
            }

        with patch.object(provider, "_fetch_json", side_effect=fake_fetch):
            result = provider.get_a_share_list()

        self.assertEqual(250, len(result))
        self.assertEqual(3, len(calls))
        self.assertEqual("600000", result[0]["code"])
        self.assertEqual("603049", result[-1]["code"])

    def test_get_a_share_list_raises_when_first_page_empty(self) -> None:
        provider = EastmoneyProvider()

        with patch.object(provider, "_fetch_json", return_value={"data": {"total": 0, "diff": []}}):
            with self.assertRaisesRegex(RuntimeError, "A 股列表为空"):
                provider.get_a_share_list()


if __name__ == "__main__":
    unittest.main()
