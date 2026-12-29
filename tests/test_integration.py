import threading
import unittest
from scalpwatch.integration import IntegratedWatcher
from scalpwatch.http import TransportError
from scalpwatch.runner import send_once
from tests.helpers import Fixture


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)
        self.f.poll(tick=0)

    def test_existing_sender_no_token(self):
        f = self.f
        sent = []
        w = IntegratedWatcher(f.cfg, lambda *args: sent.append(args),
                              client=f.market, service=f.service)
        self.assertTrue(w.dispatch(101,101,"/scalpwatch SKYAI 1510 1680 bawah1510",
                                  chat_type="private", update_id=1))
        f.poll("1680")
        send_once(f.service, w._send)
        send_once(f.service, w._send)
        self.assertEqual(len(sent), 2)
        self.assertIn("TARGET TERCAPAI", sent[-1][1])

    def test_group_and_other_command(self):
        f = self.f
        w = IntegratedWatcher(f.cfg, lambda *args: None, service=f.service)
        self.assertFalse(w.dispatch(101,101,"/scalpwatch_help",chat_type="group"))
        self.assertFalse(w.dispatch(101,101,"/autotrade",chat_type="private"))
        self.assertEqual(f.rows("outbox"), [])

    def test_injected_exception_redacted(self):
        f = self.f
        def fail(*args):
            raise Exception("sensitive traceback fixture")
        w = IntegratedWatcher(f.cfg, fail, service=f.service)
        with self.assertRaises(TransportError) as err:
            w._send(101,"test")
        self.assertNotIn("sensitive", str(err.exception))

    def test_lifecycle_and_single_instance(self):
        f = self.f
        seen = threading.Event()
        class Market:
            def fetch(self):
                seen.set()
                return f.market.fetch()
        w = IntegratedWatcher(f.cfg, lambda *args: None, client=Market(), service=f.service)
        duplicate = IntegratedWatcher(f.cfg, lambda *args: None, client=Market(), service=f.service)
        w.start()
        try:
            self.assertTrue(seen.wait(2))
            with self.assertRaises(RuntimeError):
                duplicate.start()
        finally:
            w.stop()
        duplicate.start()
        duplicate.stop()
        self.assertFalse(w.failed)

    def test_concurrent_observation_one_terminal_event(self):
        f = self.f
        f.watch()
        ids = f.service.store.active_ids()
        f.clock[0] += 2
        f.market.last = "1680"
        quotes, _ = f.market.fetch()
        results = []
        def observe():
            results.append(f.service.store.observe(ids,quotes,f.clock[0],f.cfg))
        threads = [threading.Thread(target=observe) for _ in range(2)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(sorted(results), [0,1])
        self.assertEqual(len(f.rows("outbox")), 2)

    def test_registered_during_fetch_only_next_snapshot(self):
        f = self.f
        class NewWatch:
            def fetch(self):
                f.watch()
                f.market.last = "1800"
                return f.market.fetch()
        self.assertEqual(f.service.poll_market(NewWatch()), 0)
        self.assertEqual(f.poll("1800"), 1)
