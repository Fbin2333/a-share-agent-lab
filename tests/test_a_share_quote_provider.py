import unittest

from wyckoff_quant.data.a_share_quote_provider import (
    HybridAshareQuoteProvider,
    StaticQuoteProvider,
)


class FailingQuoteProvider:
    def get_quotes(self, symbols):
        raise RuntimeError(f"mock failure for {','.join(symbols)}")


class HybridAshareQuoteProviderTests(unittest.TestCase):
    def test_prefers_primary_for_supported_exchanges(self) -> None:
        primary = StaticQuoteProvider(
            {
                "600519.SH": {
                    "price": 1462.84,
                    "source": "fuyao_mock",
                }
            }
        )
        fallback = StaticQuoteProvider(
            {
                "430001.BJ": {
                    "price": 12.34,
                    "source": "tencent_mock",
                }
            }
        )

        provider = HybridAshareQuoteProvider(
            primary_provider=primary,
            fallback_provider=fallback,
        )
        quotes = provider.get_quotes(["600519", "430001.BJ"])

        self.assertEqual(quotes["600519.SH"]["source"], "fuyao_mock")
        self.assertEqual(quotes["430001.BJ"]["source"], "tencent_mock")

    def test_falls_back_when_primary_fails(self) -> None:
        fallback = StaticQuoteProvider(
            {
                "600519.SH": {
                    "price": 1462.84,
                    "source": "tencent_mock",
                }
            }
        )
        provider = HybridAshareQuoteProvider(
            primary_provider=FailingQuoteProvider(),
            fallback_provider=fallback,
        )

        quotes = provider.get_quotes(["600519"])

        self.assertEqual(quotes["600519.SH"]["source"], "tencent_mock")
        self.assertEqual(quotes["600519.SH"]["price"], 1462.84)


if __name__ == "__main__":
    unittest.main()
