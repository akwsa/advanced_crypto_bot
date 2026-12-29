import unittest
from decimal import Decimal
from scalpwatch.model import parse_watch, pair_id, outcome, price, gross_change


class ModelTests(unittest.TestCase):
    def test_skyai_strict_below(self):
        s = parse_watch("SKYAI 1510 1680 bawah1510")
        self.assertEqual(s.pair, "skyai_idr")
        self.assertIsNone(outcome(s, Decimal("1510")))
        self.assertEqual(outcome(s, Decimal("1509")), "CL")
        self.assertEqual(outcome(s, Decimal("1680")), "TARGET")
        self.assertEqual(outcome(s, Decimal("1700")), "TARGET")
        self.assertIsNone(outcome(s, Decimal("1679")))

    def test_numeric_cl_inclusive(self):
        s = parse_watch("SKYAI 1510 1680 1490")
        self.assertEqual(outcome(s, Decimal("1490")), "CL")
        self.assertIsNone(outcome(s, Decimal("1491")))

    def test_strict_formats(self):
        for limit in ["bawah 1510", "below1510", "<1510", "< 1510"]:
            with self.subTest(limit=limit):
                self.assertTrue(parse_watch("skyai 1510 1680 " + limit).strict_cl)

    def test_pair_formats(self):
        for value in ["SKYAI", "skyai_idr", "SKYAI/IDR", "SKYAI-IDR"]:
            self.assertEqual(pair_id(value), "skyai_idr")
        for value in ["", "BTC/USDT", "../x", "A B", "a?b", "x_usdt"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                pair_id(value)

    def test_invalid_prices(self):
        for value in ["nan", "inf", "-1", "0", "1,510", "1e3", "1.1234567890123", "1"*19]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                price(value)

    def test_invalid_levels(self):
        for text in ["SKYAI 1510 1510 1490", "SKYAI 1510 1680 1510",
                     "SKYAI 1510 1680 1600", "SKYAI 1510 1400 1490", "SKYAI 1510"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_watch(text)

    def test_change_is_gross(self):
        self.assertEqual(gross_change(Decimal("1510"), Decimal("1680")), "+11.26%")

    def test_fractional_prices_exact(self):
        s = parse_watch("PEPE 0.005 0.006 0.0045")
        self.assertIsNone(outcome(s, Decimal("0.005999999999")))
        self.assertEqual(outcome(s, Decimal("0.006")), "TARGET")
