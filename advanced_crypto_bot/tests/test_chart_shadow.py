from unittest import TestCase
from unittest.mock import Mock
from scripts.chart_shadow import evaluate
from scripts.chart_snapshot import render
from signals.chart_patterns import Bar


class ShadowTests(TestCase):
    def test_unconfirmed_chart_does_not_request_tape_decision(self):
        history=Mock()
        result=evaluate(history,"XRPIDR",{"status":"FORMING"},900,925)
        self.assertFalse(result["would_notify"])
        history.decision.assert_not_called()

    def test_stale_chart_does_not_request_tape_decision(self):
        history=Mock()
        result=evaluate(history,"XRPIDR",{"status":"CANDLE_CONFIRMED","direction":1},900,1051)
        self.assertFalse(result["would_notify"])
        history.decision.assert_not_called()

    def test_strong_pattern_cannot_bypass_top10_or_trade_history(self):
        history=Mock(pages={})
        history.decision.return_value=(False,"","trade update unavailable/stale")
        result=evaluate(history,"EDENIDR",{"status":"CANDLE_CONFIRMED","direction":-1},900,925)
        self.assertFalse(result["would_notify"])
        self.assertEqual(result["recommendation"],"STRONG_SELL")

    def test_snapshot_is_valid_svg(self):
        from xml.etree.ElementTree import fromstring
        svg=render("XRP/IDR",[Bar(i*900,100,102,99,101,1) for i in range(4)],{"status":"NO_PATTERN"})
        self.assertEqual(fromstring(svg).tag,"{http://www.w3.org/2000/svg}svg")
