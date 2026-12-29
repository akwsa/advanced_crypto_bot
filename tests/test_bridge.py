import sys, unittest
sys.path.insert(0, "workspace/trading/scalpwatch-jalur-a")
sys.path.insert(0, "workspace/trading/scalpwatch-verifikasi/advanced_bot_trade_scalpwatch")
import scalpwatch_bridge as b

class T(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(len(b.COMMANDS), 4)
    def test_empty_allowlist_fail_closed(self):
        class App: pass
        self.assertIsNone(b.build_watcher(App(), "workspace/trading/scalpwatch-jalur-a/scalpwatch_config.example.json"))

if __name__ == "__main__":
    unittest.main()
