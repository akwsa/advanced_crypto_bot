import unittest
import sqlite3
from dataclasses import replace
from scalpwatch.config import Config
from scalpwatch.http import TransportError
from scalpwatch.runner import backoff, send_once, market_loop
from scalpwatch.service import Service
from tests.helpers import Fixture


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)
        self.f.poll(tick=0)

    def test_backoff_limit_and_retry_after(self):
        self.assertEqual(backoff(1, Config()), 1)
        self.assertEqual(backoff(2, Config()), 2)
        self.assertEqual(backoff(100, Config()), 60)
        self.assertEqual(backoff(1, Config(), 120), 120)

    def test_outbox_retry_and_restart(self):
        f = self.f
        f.watch()
        def bad(*args):
            raise TransportError(429, 30)
        self.assertEqual(send_once(f.service, bad), 30)
        self.assertEqual(f.rows("outbox")[0]["attempts"], 1)
        self.assertIsNone(f.rows("outbox")[0]["sent"])
        messages = []
        f.service = Service(f.cfg, clock=lambda: f.clock[0])
        send_once(f.service, lambda *args: messages.append(args))
        self.assertEqual(messages, [])
        f.clock[0] += 30
        send_once(f.service, lambda *args: messages.append(args))
        send_once(f.service, lambda *args: messages.append(args))
        self.assertEqual(len(messages), 1)
        self.assertIsNotNone(f.rows("outbox")[0]["sent"])

    def test_market_rate_limit_without_cache(self):
        f = self.f
        f.watch()
        waits = []
        class Broken:
            def fetch(self):
                raise TransportError(429, 75)
        class Stop:
            def is_set(self):
                return bool(waits)
            def wait(self, delay):
                waits.append(delay)
        market_loop(f.service, Broken(), Stop())
        self.assertEqual(waits, [75])
        self.assertEqual(f.rows("watches")[0]["status"], "ACTIVE")

    def test_removed_user_not_delivered(self):
        f = self.f
        f.watch()
        f.service = Service(replace(f.cfg, allowed_user_ids=(202,)), clock=lambda: f.clock[0])
        messages = []
        send_once(f.service, lambda *args: messages.append(args))
        self.assertEqual(messages, [])
        self.assertIsNotNone(f.rows("outbox")[0]["discarded"])

    def test_success_records_sent_and_terminal_alert(self):
        f = self.f
        f.watch()
        f.poll("1680")
        sent = []
        for _ in range(3):
            send_once(f.service, lambda *args: sent.append(args))
        self.assertEqual(len(sent), 2)
        self.assertIn("TARGET TERCAPAI", sent[1][1])
        self.assertTrue(all(r["sent"] is not None for r in f.rows("outbox")))

    def test_atomic_terminal_store_when_enqueue_fails(self):
        f = self.f
        f.watch()
        with f.service.store.connect(write=True) as db:
            db.execute("CREATE TRIGGER fail_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            f.poll("1680")
        self.assertEqual(f.rows("watches")[0]["status"], "ACTIVE")
        with f.service.store.connect(write=True) as db:
            db.execute("DROP TRIGGER fail_outbox")
        self.assertEqual(f.poll("1680"), 1)
