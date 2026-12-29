import unittest
from decimal import Decimal
from scalpwatch.config import Config
from scalpwatch.http import TransportError
from scalpwatch.market import Indodax, parse_tickers, fresh, URL
from tests.helpers import NOW


class MarketTests(unittest.TestCase):
    def test_public_endpoint_only(self):
        calls = []
        def request(url, timeout):
            calls.append((url, timeout))
            return {"tickers": {"skyai_idr": {"last":"1510","server_time":NOW}}}
        q, listed = Indodax(Config(), request=request).fetch()
        self.assertEqual(calls, [("https://indodax.com/api/ticker_all", 5)])
        self.assertEqual(q["skyai_idr"].last, Decimal("1510"))
        self.assertEqual(listed, {"skyai_idr"})

    def test_seconds_and_ms(self):
        q, _ = parse_tickers({"tickers":{
            "skyai_idr":{"last":"1510","server_time":NOW},
            "onl_idr":{"last":"3","server_time":NOW*1000}}})
        self.assertEqual(q["skyai_idr"].timestamp, q["onl_idr"].timestamp)

    def test_ignore_other_pairs_and_bad_values(self):
        q, listed = parse_tickers({"tickers":{
            "btc_usdt":{"last":"100","server_time":NOW},
            "skyai_idr":{"last":"bad","server_time":NOW},
            "home_idr":{"last":"20","server_time":"NaN"},
            "onl_idr":{"last":"1"},
            "gwei_idr":{"last":None,"server_time":NOW},
            "eth_idr":{"last":"1.25","server_time":NOW}}})
        self.assertEqual(set(q), {"eth_idr"})
        self.assertIn("skyai_idr", listed)
        self.assertNotIn("btc_usdt", listed)

    def test_decimal_numeric_json(self):
        q, _ = parse_tickers({"tickers": {"pepe_idr": {"last":Decimal("1E-8"), "server_time":NOW}}})
        self.assertEqual(q["pepe_idr"].last, Decimal("0.00000001"))

    def test_bad_payload(self):
        for data in [[], {}, {"tickers":[]}, {"tickers":{}}, {"tickers":{"btc_usdt":{}}}]:
            with self.subTest(data=data), self.assertRaises(TransportError):
                parse_tickers(data)

    def test_freshness_boundaries(self):
        q, _ = parse_tickers({"tickers":{"skyai_idr":{"last":"1","server_time":NOW}}})
        quote = q["skyai_idr"]
        self.assertTrue(fresh(quote, NOW+15, Config()))
        self.assertFalse(fresh(quote, NOW+15.001, Config()))
        self.assertFalse(fresh(quote, NOW-5.001, Config()))
