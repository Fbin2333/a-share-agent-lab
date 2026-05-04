from __future__ import annotations

import unittest

from wyckoff_quant.data.tdx_day_parser import symbol_from_filename


class TdxDayParserTests(unittest.TestCase):
    def test_symbol_from_windows_style_filename(self) -> None:
        self.assertEqual("301309", symbol_from_filename("\\lday\\sz301309.DAY"))


if __name__ == "__main__":
    unittest.main()
