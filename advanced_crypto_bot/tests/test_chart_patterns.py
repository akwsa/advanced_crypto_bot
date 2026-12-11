from unittest import TestCase
from unittest.mock import patch
from signals.chart_patterns import Bar, analyze, pivots
from scripts.chart_replay import replay


def candle(i, c=100, *, step=900, v=100, h=None, l=None):
    return Bar(i*step, c, c+.5 if h is None else h,
               c-.5 if l is None else l, c, v)


class ChartTests(TestCase):
    def test_unclosed_right_candle_cannot_create_pivot(self):
        bars=[candle(i,p) for i,p in enumerate([98,99,105,99,98])]
        self.assertEqual(pivots(bars[:-1])[0], [])
        self.assertEqual(pivots(bars)[0], [(2,105.5)])

    def test_missing_candles_fail_closed(self):
        self.assertEqual(analyze([candle(i) for i in range(62) if i != 40])["status"], "DATA_INCOMPLETE")

    def test_flat_history_never_signals(self):
        self.assertEqual(analyze([candle(i) for i in range(62)])["status"],"NO_PATTERN")

    def test_ascending_triangle_breakout_requires_volume_and_closed_hour(self):
        bars=[candle(i, 105) for i in range(70)]
        bars[50]=candle(50, 103, h=110)
        bars[52]=candle(52, 101, l=96)
        bars[58]=candle(58, 103, h=110)
        bars[60]=candle(60, 103, l=100)
        bars[-1]=candle(69,111,v=200)
        hours=[candle(i, 80+(i+60)/3, step=3600) for i in range(-60,18)]
        self.assertEqual(analyze(bars,hours)["status"],"CANDLE_CONFIRMED")
        self.assertEqual(analyze(bars,[])["status"],"BREAKOUT_UNCONFIRMED")
        bars[-1]=candle(69,111,v=110)
        self.assertEqual(analyze(bars,hours)["status"],"BREAKOUT_UNCONFIRMED")

    def test_rising_wedge_breakdown(self):
        bars=[candle(i, 105) for i in range(70)]
        for i in range(50,69):
            bars[i]=candle(i, 103+(i-50)*.36)
        bars[50]=candle(50,103,h=110)
        bars[52]=candle(52,104,l=96)
        bars[58]=candle(58,106,h=112)
        bars[60]=candle(60,107,l=100)
        bars[-1]=candle(69,103,v=200)
        hours=[candle(i,140-(i+60)/4,step=3600) for i in range(-60,18)]
        self.assertEqual(analyze(bars,hours)["status"],"CANDLE_CONFIRMED")
        self.assertEqual(analyze(bars,hours)["pattern"],"RISING_WEDGE")

    def test_replay_uses_next_bar_open_and_cost(self):
        bars=[candle(i,110 if i>=71 else 100) for i in range(80)]
        signal=dict(status="CANDLE_CONFIRMED", direction=1,pattern="TRIANGLE",breakout_level=101)
        with patch("scripts.chart_replay.analyze",return_value=signal):
            result=replay(bars,[],start=70*900,friction_bps=83.22)
        self.assertEqual(result["buy_count"],1)
        self.assertEqual(result["events"][0]["entry"],110)
        self.assertAlmostEqual(result["buy_net_mean_pct"],-.8322)

    def test_sell_is_never_treated_as_short_profit(self):
        signal=dict(status="CANDLE_CONFIRMED",direction=-1,pattern="WEDGE",breakout_level=101)
        with patch("scripts.chart_replay.analyze",return_value=signal):
            result=replay([candle(i) for i in range(80)],[],start=70*900,friction_bps=83.22)
        self.assertEqual(result["sell_count"],1)
        self.assertIsNone(result["events"][0]["net_buy_pct"])
