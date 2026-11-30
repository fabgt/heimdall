"""Regression evidence for T-0014: a UTF-8 BOM in .env must not hide the first key."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import secrets_check  # noqa: E402


class BomTest(unittest.TestCase):
    def test_first_key_after_utf8_bom_is_parsed(self):
        text = open_bytes = b"\xef\xbb\xbfFIRST=firstvalue123\r\nSECOND=secondvalue456\r\n".decode("utf-8")
        keys = [k for k, _ in secrets_check.parse_env(text)]
        self.assertEqual(keys, ["FIRST", "SECOND"])


if __name__ == "__main__":
    unittest.main()
