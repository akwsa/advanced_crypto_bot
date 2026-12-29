"""Default is offline demo. Explicit --live is required to connect to Telegram."""
import argparse
import logging
import os
import tempfile
from pathlib import Path
from .config import Config
from .instance import single_instance
from .market import Indodax
from .model import Quote, price
from .runner import run, send_once
from .service import Service
from .telegram import Telegram



def demo():
    with tempfile.TemporaryDirectory() as temp:
        now = [1_798_243_200.0]
        cfg = Config(database=str(Path(temp) / "demo.sqlite3"), allowed_user_ids=(1,))
        svc = Service(cfg, clock=lambda: now[0])

        class FakeMarket:
            last = "1510"
            def fetch(self):
                q = Quote("skyai_idr", price(self.last), now[0])
                return {q.pair: q}, {q.pair}

        market = FakeMarket()
        svc.poll_market(market)
        svc.dispatch(1, 1, "/scalpwatch SKYAI 1510 1680 bawah1510")
        send_once(svc, lambda owner, text: print("[SIMULASI]", text))
        now[0] += 2
        market.last = "1680"
        svc.poll_market(market)
        send_once(svc, lambda owner, text: print("[SIMULASI]", text))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--live", action="store_true", help="Explicitly enable public data and Telegram")
    args = parser.parse_args(argv)
    if not args.live:
        return demo()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.umask(0o077)
    try:
        config = Config.load(args.config)
        if not config.allowed_user_ids:
            raise ValueError("Daftar allowed_user_ids kosong. Live tidak diaktifkan.")
        token = os.environ.get("SCALPWATCH_TELEGRAM_BOT_TOKEN", "")
        telegram = Telegram(token, config)
        with single_instance(config.database):
            telegram.verify_polling()
            return run(Service(config), Indodax(config), telegram)
    except (ValueError, RuntimeError) as exc:
        # Known configuration message usually safe; never log exception contents
        # from config/third-party requests because they may contain secrets.
        print("Live tidak dijalankan/berhenti: periksa konfigurasi, allowlist, koneksi, webhook dan instance.")
        return 1
    except Exception:
        print("Live tidak dijalankan/berhenti: gagal inisialisasi atau transport.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
