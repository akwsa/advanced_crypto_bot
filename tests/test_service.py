import unittest
from scalpwatch.service import Service
from scalpwatch.http import TransportError
from tests.helpers import Fixture


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)
        self.f.poll(tick=0)

    def test_target_one_shot(self):
        f = self.f
        f.watch()
        self.assertEqual(f.poll("1679"), 0)
        self.assertEqual(f.poll("1680"), 1)
        self.assertEqual(f.poll("1800"), 0)
        self.assertEqual(f.rows("watches")[0]["status"], "TARGET")
        events = [r for r in f.rows("outbox") if "TARGET TERCAPAI" in r["message"]]
        self.assertEqual(len(events), 1)
        self.assertIn("+11.26%", events[0]["message"])

    def test_cl_boundary(self):
        f = self.f
        f.watch()
        self.assertEqual(f.poll("1510"), 0)
        self.assertEqual(f.poll("1509"), 1)
        self.assertEqual(f.poll("1680"), 0)
        self.assertEqual(f.rows("watches")[0]["status"], "CL")

    def test_first_observed_price_can_exceed_target(self):
        f = self.f
        f.market.last = "1700"
        f.poll()
        f.watch()
        self.assertEqual(f.poll(), 1)
        self.assertIn("1700", f.rows("outbox")[-1]["message"])

    def test_stale_and_missing_no_alert(self):
        f = self.f
        f.watch()
        f.market.timestamp = f.clock[0] - 100
        self.assertEqual(f.poll("1800"), 0)
        f.market.timestamp = f.clock[0] + 100
        self.assertEqual(f.poll("1800"), 0)
        f.market.missing = True
        self.assertEqual(f.poll("1800"), 0)
        self.assertEqual(f.rows("watches")[0]["status"], "ACTIVE")
        self.assertIsNone(f.rows("watches")[0]["last_price"])

    def test_regressed_quote_ignored(self):
        f = self.f
        f.watch()
        f.poll("1600")
        f.market.timestamp = f.clock[0]-1
        self.assertEqual(f.poll("1800"), 0)
        self.assertEqual(f.rows("watches")[0]["last_price"], "1600")

    def test_pre_registration_quote_does_not_trigger(self):
        f = self.f
        f.clock[0] += 3
        f.watch()
        f.market.timestamp = f.clock[0]-1
        self.assertEqual(f.poll("1800"), 0)

    def test_restart_persists_and_no_duplicate_terminal(self):
        f = self.f
        f.watch()
        f.service = Service(f.cfg, clock=lambda: f.clock[0])
        self.assertEqual(f.poll("1680"), 1)
        f.service = Service(f.cfg, clock=lambda: f.clock[0])
        self.assertEqual(f.poll("1680"), 0)
        self.assertEqual(len(f.rows("outbox")), 2)

    def test_isolated_users_and_cancel(self):
        f = self.f
        f.watch(owner=101)
        f.watch(owner=202)
        f.watch("/scalpwatch_cancel SKYAI", owner=101)
        self.assertEqual(f.poll("1680"), 1)
        self.assertEqual([r["status"] for r in f.rows("watches")], ["CANCELLED","TARGET"])
        self.assertEqual(f.rows("outbox")[-1]["owner"], 202)

    def test_unauthorized_chat_silently_ignored(self):
        f = self.f
        self.assertTrue(f.service.dispatch(999, 999, "/scalpwatch_help"))
        self.assertTrue(f.service.dispatch(-100, 101, "/scalpwatch_help"))
        self.assertEqual(f.rows("outbox"), [])

    def test_unknown_and_duplicate(self):
        f = self.f
        f.watch("/scalpwatch NOTEXIST 1510 1680 bawah1510")
        self.assertIn("tidak ditemukan", f.rows("outbox")[-1]["message"])
        f.watch()
        f.watch()
        self.assertEqual(len(f.rows("watches")), 1)
        self.assertIn("sudah dipantau", f.rows("outbox")[-1]["message"])

    def test_stale_catalog_no_registration(self):
        f = self.f
        f.clock[0] += 16
        f.watch()
        self.assertEqual(f.rows("watches"), [])
        self.assertIn("belum tersedia/segar", f.rows("outbox")[-1]["message"])

    def test_list_marks_stale(self):
        f = self.f
        f.watch()
        f.poll("1520")
        f.clock[0] += 20
        f.watch("/scalpwatch_list")
        self.assertIn("BASI", f.rows("outbox")[-1]["message"])

    def test_transport_error_no_cached_evaluation(self):
        f = self.f
        f.watch()
        class Broken:
            def fetch(self):
                raise TransportError(503)
        with self.assertRaises(TransportError):
            f.service.poll_market(Broken())
        self.assertEqual(f.rows("watches")[0]["status"], "ACTIVE")

    def test_command_replay_idempotent_even_after_restart(self):
        f = self.f
        f.watch(update_id=123)
        f.service = Service(f.cfg, clock=lambda: f.clock[0])
        f.watch(update_id=123)
        self.assertEqual(len(f.rows("watches")), 1)
        self.assertEqual(len(f.rows("outbox")), 1)

    def test_unknown_command_not_intercepted(self):
        self.assertFalse(self.f.service.dispatch(101, 101, "/trade"))
        self.assertEqual(self.f.rows("outbox"), [])

    def test_terminal_rearm_new_id(self):
        f = self.f
        f.watch()
        f.poll("1680")
        f.watch()
        self.assertEqual([r["status"] for r in f.rows("watches")], ["TARGET","ACTIVE"])

    def test_active_limit(self):
        from scalpwatch.model import Quote, price
        f = self.f
        class Multi:
            def fetch(self):
                quotes = {pair: Quote(pair, price("1510"), f.clock[0])
                          for pair in ("skyai_idr", "onl_idr", "home_idr")}
                return quotes, set(quotes)
        f.service.poll_market(Multi())
        f.watch()
        f.watch("/scalpwatch ONL 1510 1680 1490")
        f.watch("/scalpwatch HOME 1510 1680 1490")
        self.assertEqual(len(f.rows("watches")), 2)
        self.assertIn("Batas watch aktif", f.rows("outbox")[-1]["message"])
