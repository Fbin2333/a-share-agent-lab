import unittest

from wyckoff_quant.data.tonghuashun_local_provider import TonghuashunLocalProvider


class RecordingTonghuashunLocalProvider(TonghuashunLocalProvider):
    def __init__(self) -> None:
        super().__init__()
        self.last_script = ""

    def run_osascript(self, script: str) -> str:
        self.last_script = script
        return ""


class TonghuashunLocalProviderSafetyTest(unittest.TestCase):
    def test_submit_code_rejects_applescript_breakout_characters(self) -> None:
        provider = RecordingTonghuashunLocalProvider()

        with self.assertRaises(ValueError):
            provider.submit_code('600519"; do shell script "touch /tmp/pwned"', "沪深")

    def test_submit_code_directly_rejects_control_characters(self) -> None:
        provider = RecordingTonghuashunLocalProvider()

        with self.assertRaises(ValueError):
            provider.submit_code_directly("600519\nkey code 36")

    def test_submit_code_uses_quoted_applescript_literals(self) -> None:
        provider = RecordingTonghuashunLocalProvider()

        provider.submit_code("600519", "沪深")

        self.assertIn('tell application id "cn.com.10jqka.macstockPro"', provider.last_script)
        self.assertIn('tell process "同花顺"', provider.last_script)
        self.assertIn('click button "沪深"', provider.last_script)
        self.assertIn('keystroke "600519"', provider.last_script)


if __name__ == "__main__":
    unittest.main()
