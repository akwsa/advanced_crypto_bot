"""Read-only chart rendering and command behavior (no Telegram or Indodax I/O)."""
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from bot_parts import chart_command
from signals.chart_patterns import Bar


class ChartRenderTests(TestCase):
    def setUp(self):
        chart_command._cache.clear()

    def test_latest_closed_candles_render_png_and_cache(self):
        end = 64*3600
        bars = [Bar(end-i*900,100,102,98,101,40) for i in range(81,0,-1)]
        trend = [Bar(i*3600,100,102,98,101,40) for i in range(64)]
        with patch.object(chart_command,"load",side_effect=[bars,trend]) as load:
            png, caption = chart_command.chart_photo("XRP",end+4)
            self.assertEqual(chart_command.chart_photo("XRP",end+5),(png,caption))
        self.assertEqual(load.call_count,2)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("XRP/IDR",caption)
        self.assertIn("WIB",caption)

    def test_old_candle_is_not_presented_as_current(self):
        end = 64*3600
        stale = [Bar(end-i*900,100,102,98,101,40) for i in range(84,3,-1)]
        with patch.object(chart_command,"load",return_value=stale):
            with self.assertRaisesRegex(ValueError,"stale"):
                chart_command.chart_photo("EDEN",end+4)


class ChartTelegramTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = SimpleNamespace(_send_photo=AsyncMock(),_send_message=AsyncMock())

    async def test_valid_command_sends_photo(self):
        with patch.object(chart_command,"chart_photo",return_value=(b"png","caption")) as render:
            await chart_command.handle_chart(self.bot,None,SimpleNamespace(args=["eden/idr"]))
        render.assert_called_once_with("EDEN")
        self.bot._send_photo.assert_awaited_once()
        self.assertEqual(self.bot._send_photo.await_args.args[1].name,"eden-idr-15m.png")
        self.bot._send_message.assert_not_awaited()

    async def test_unknown_pair_shows_help_without_loading(self):
        with patch.object(chart_command,"chart_photo") as render:
            await chart_command.handle_chart(self.bot,None,SimpleNamespace(args=["BTC"]))
        render.assert_not_called()
        self.bot._send_message.assert_awaited_once()

    async def test_missing_data_does_not_send_chart(self):
        with patch.object(chart_command,"chart_photo",side_effect=ValueError):
            await chart_command.handle_chart(self.bot,None,SimpleNamespace(args=["XRP"]))
        self.bot._send_photo.assert_not_awaited()
        self.bot._send_message.assert_awaited_once()
