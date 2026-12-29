import tempfile
from pathlib import Path
from scalpwatch.config import Config
from scalpwatch.model import Quote, price
from scalpwatch.service import Service

NOW = 1_798_243_200.0


class FakeMarket:
    def __init__(self, clock, last="1510"):
        self.clock, self.last = clock, last
        self.timestamp = None
        self.missing = False

    def fetch(self):
        if self.missing:
            return {}, {"skyai_idr"}
        q = Quote("skyai_idr", price(self.last),
                  self.clock[0] if self.timestamp is None else self.timestamp)
        return {q.pair: q}, {q.pair}


class Fixture:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.clock = [NOW]
        self.cfg = Config(database=str(Path(self.temp.name) / "test.sqlite3"),
                          allowed_user_ids=(101, 202), max_active_per_user=2)
        self.service = Service(self.cfg, clock=lambda: self.clock[0])
        self.market = FakeMarket(self.clock)

    def close(self):
        self.temp.cleanup()

    def poll(self, last=None, tick=2):
        self.clock[0] += tick
        if last is not None:
            self.market.last = last
        return self.service.poll_market(self.market)

    def watch(self, text="/scalpwatch SKYAI 1510 1680 bawah1510", owner=101, update_id=None):
        return self.service.dispatch(owner, owner, text, update_id=update_id)

    def rows(self, table):
        # Table names constant in tests, not untrusted input.
        with self.service.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM " + table + " ORDER BY 1")]
