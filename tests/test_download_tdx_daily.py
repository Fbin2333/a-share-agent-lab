from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.download_tdx_daily import _build_snapshot_from_existing_cache


class DownloadTdxDailyTests(unittest.TestCase):
    def test_build_snapshot_from_existing_cache_normalizes_windows_style_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            kline_dir = root / "kline"
            kline_dir.mkdir(parents=True, exist_ok=True)
            (kline_dir / "\\lday\\sz301309.json").write_text(
                json.dumps(
                    {
                        "bars": [
                            {
                                "date": "2026-04-08",
                                "open": 10.0,
                                "high": 10.5,
                                "low": 9.8,
                                "close": 10.2,
                                "volume": 123456,
                                "amount": 1000000.0,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            snapshot_path = root / "screener_snapshot.json"

            _build_snapshot_from_existing_cache(kline_dir, snapshot_path)

            payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
            self.assertIn("301309", payload["symbols"])


if __name__ == "__main__":
    unittest.main()
