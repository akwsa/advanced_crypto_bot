import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from scalpwatch.config import Config
from scalpwatch.http import NoRedirect, TransportError, request_json
from scalpwatch.__main__ import main, single_instance


class ConfigHttpTests(unittest.TestCase):
    def test_rate_and_authorization_config(self):
        for params in [{"poll_seconds":0.1}, {"idle_poll_seconds":1}, {"allowed_user_ids":[True]},
                       {"allowed_user_ids":["101"]}, {"max_quote_age_seconds":float("inf")},
                       {"telegram_timeout_seconds":10}, {"max_active_per_user":0}]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                Config(**params)
        self.assertEqual(Config().allowed_user_ids, ())

    def test_config_file_relative_db(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"database":"data/watch.sqlite3"}))
            self.assertEqual(Config.load(path).database, str(Path(temp)/"data/watch.sqlite3"))

    def test_default_demo_no_network(self):
        with patch("scalpwatch.__main__.Telegram") as tg, patch("scalpwatch.__main__.Indodax") as market:
            with patch("builtins.print"):
                self.assertEqual(main([]), 0)
            tg.assert_not_called()
            market.assert_not_called()

    def test_live_empty_allowlist_fails_before_transport(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text("{}")
            with patch("scalpwatch.__main__.Telegram") as tg, patch("builtins.print"):
                self.assertEqual(main(["--live","--config",str(path)]), 1)
            tg.assert_not_called()

    def test_instance_lock_and_release(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp)/"watch.db")
            with single_instance(path):
                with self.assertRaises(RuntimeError):
                    with single_instance(path):
                        pass
            with single_instance(path):
                pass

    def test_no_redirect(self):
        handler = NoRedirect()
        self.assertIsNone(handler.redirect_request(None,None,302,"",{}, "https://example.invalid/"))

    def test_http_429_retry_and_redaction(self):
        fake_url = "https://example.invalid/fake-secret"
        class Opener:
            def open(self, *args, **kwargs):
                raise HTTPError(fake_url,429,"too many",{"Retry-After":"12"},
                                io.BytesIO(b'{"parameters":{"retry_after":25}}'))
        with patch("urllib.request.build_opener", return_value=Opener()):
            with self.assertRaises(TransportError) as error:
                request_json(fake_url, 5)
        self.assertEqual(error.exception.retry_after, 25)
        self.assertNotIn("fake-secret", str(error.exception))
