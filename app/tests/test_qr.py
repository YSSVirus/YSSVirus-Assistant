"""Tests for qr.py, the built-in QR encoder used by `ai share` and the app's phone QR.

The cross-check against the reference `qrcode` package runs only where that package is installed
(it isn't a dependency); the spec-table checks always run.
"""
import sys
import unittest

from common import PROJECT

sys.path.insert(0, str(PROJECT))
import qr  # noqa: E402

try:
    import qrcode  # type: ignore
except ImportError:
    qrcode = None


class QrSpec(unittest.TestCase):
    def test_format_and_version_bits_match_spec_tables(self):
        # ISO/IEC 18004 Annex C: level M is 00, level L is 01
        self.assertEqual(qr.format_bits(0), 0b101010000010010)
        self.assertEqual(qr.format_bits(5), 0b100000011001110)
        self.assertEqual(qr.format_bits(0, ecl=1), 0b111011111000100)
        self.assertEqual(qr.version_bits(7), 0x07C94)
        self.assertEqual(qr.version_bits(10), 0x0A4D3)

    def test_capacity_and_size(self):
        self.assertEqual([qr.capacity(v) for v in (1, 2, 5, 10)], [16, 28, 86, 216])
        m = qr.qr_matrix("http://192.168.1.23:8080/#token=" + "x" * 43)
        self.assertEqual(len(m), 4 * 5 + 17)  # 75 bytes: version 5 at level M
        self.assertTrue(all(len(r) == len(m) for r in m))
        with self.assertRaises(ValueError):
            qr.qr_matrix("x" * 300)

    def test_outputs(self):
        m = qr.qr_matrix("hello")
        svg = qr.to_svg(m)
        self.assertTrue(svg.startswith("<svg") and 'fill="#fff"' in svg)
        term = qr.to_terminal(m)
        self.assertIn("█", term)
        self.assertEqual(len(term.splitlines()), (len(m) + 4 + 1) // 2)

    @unittest.skipIf(qrcode is None, "reference `qrcode` package not installed")
    def test_matches_reference_encoder(self):
        texts = ["hi", "http://10.0.0.5:8080", "http://192.168.1.23:8080/#token=" + "Ab_9" * 11,
                 "https://example.com/" + "p" * 120]
        for text in texts:
            for mask in range(8):
                ref = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, mask_pattern=mask)
                ref.add_data(text.encode(), optimize=0)
                ref.make(fit=True)
                mine = qr.qr_matrix(text, mask=mask, version=ref.version)
                self.assertEqual(mine, [[bool(c) for c in row] for row in ref.get_matrix()], (text, mask))


if __name__ == "__main__":
    unittest.main()
