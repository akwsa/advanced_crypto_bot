"""Separate SQLite database; terminal state and notification enqueue are atomic."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from .model import WatchSpec, price, display, outcome, gross_change
from .market import fresh
from datetime import datetime, timezone


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # SQLite file is dedicated to this module, not the trading DB.
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS watches(
                    id INTEGER PRIMARY KEY, owner INTEGER NOT NULL, pair TEXT NOT NULL,
                    entry TEXT NOT NULL, target TEXT NOT NULL, cl TEXT NOT NULL,
                    strict_cl INTEGER NOT NULL, created REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'ACTIVE'
                      CHECK(status IN ('ACTIVE','TARGET','CL','CANCELLED')),
                    last_price TEXT, last_ts REAL, ended REAL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS active_pair
                    ON watches(owner,pair) WHERE status='ACTIVE';
                CREATE TABLE IF NOT EXISTS outbox(
                    id INTEGER PRIMARY KEY, owner INTEGER NOT NULL, message TEXT NOT NULL,
                    created REAL NOT NULL, next_try REAL NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, sent REAL, discarded REAL
                );
                CREATE TABLE IF NOT EXISTS processed_updates(
                    update_id INTEGER PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS cursor(
                    name TEXT PRIMARY KEY, value INTEGER NOT NULL
                );
            """)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def enqueue(db, owner, message, now):
        for i in range(0, len(message), 3500):
            db.execute("INSERT INTO outbox(owner,message,created,next_try) VALUES(?,?,?,?)",
                       (owner, message[i:i+3500], now, now))

    def handle(self, owner, now, update_id, command):
        """Command side effect and reply share one transaction."""
        with self.connect(write=True) as db:
            if update_id is not None:
                if not db.execute("INSERT OR IGNORE INTO processed_updates VALUES(?)",
                                  (update_id,)).rowcount:
                    return False
            message = command(db)
            if message:
                self.enqueue(db, owner, message, now)
            return True

    def offset(self):
        with self.connect() as db:
            row = db.execute("SELECT value FROM cursor WHERE name='telegram'").fetchone()
            return row[0] if row is not None else None

    def advance(self, update_id):
        with self.connect(write=True) as db:
            db.execute("""INSERT INTO cursor VALUES('telegram',?)
                       ON CONFLICT(name) DO UPDATE SET value=max(value,excluded.value)""",
                       (update_id + 1,))

    @staticmethod
    def add(db, owner, spec, now, max_active):
        if db.execute("SELECT 1 FROM watches WHERE owner=? AND pair=? AND status='ACTIVE'",
                      (owner, spec.pair)).fetchone():
            return "Pair ini sudah dipantau. Batalkan watch lama sebelum membuat yang baru."
        count = db.execute("SELECT count(*) FROM watches WHERE owner=? AND status='ACTIVE'",
                           (owner,)).fetchone()[0]
        if count >= max_active:
            return "Batas watch aktif tercapai."
        cursor = db.execute("""INSERT INTO watches(owner,pair,entry,target,cl,strict_cl,created)
                    VALUES(?,?,?,?,?,?,?)""", (owner, spec.pair, display(spec.entry),
                    display(spec.target), display(spec.cl), int(spec.strict_cl), now))
        relation = "<" if spec.strict_cl else "<="
        return (f"WATCH #{cursor.lastrowid} AKTIF | {symbol(spec.pair)}\n"
                f"Entry acuan: {display(spec.entry)} IDR\n"
                f"Target >= {display(spec.target)} | CL {relation} {display(spec.cl)}\n"
                "Pantau sejak sekarang; entry hanya acuan, bukan order. Notifikasi saja.")

    @staticmethod
    def cancel(db, owner, pair, now):
        changed = db.execute("""UPDATE watches SET status='CANCELLED',ended=?
                             WHERE owner=? AND pair=? AND status='ACTIVE'""",
                             (now, owner, pair)).rowcount
        return f"{symbol(pair)}: pemantauan dibatalkan." if changed else "Tidak ada watch aktif untuk pair tersebut."

    @staticmethod
    def listing(db, owner, now, config):
        rows = db.execute("""SELECT * FROM watches WHERE owner=?
                          ORDER BY (status='ACTIVE') DESC,id DESC LIMIT ?""",
                          (owner, config.max_active_per_user + 5)).fetchall()
        if not rows:
            return "Belum ada watch. /scalpwatch_help"
        lines = ["SCALPWATCH — notifikasi saja"]
        for row in rows:
            status = row["status"]
            last = "belum ada harga segar"
            if row["last_ts"] is not None:
                age = now - row["last_ts"]
                stale = status == "ACTIVE" and not (-config.future_tolerance_seconds <= age <= config.max_quote_age_seconds)
                last = f"{row['last_price']} ({utc(row['last_ts'])})" + (" BASI" if stale else "")
            lines.append(f"#{row['id']} {symbol(row['pair'])} {status} | acuan {row['entry']} | T {row['target']} | CL {'<' if row['strict_cl'] else '<='}{row['cl']} | {last}")
        return "\n".join(lines)

    def active_ids(self):
        with self.connect() as db:
            return [row[0] for row in db.execute("SELECT id FROM watches WHERE status='ACTIVE'")]

    def observe(self, ids, quotes, now, config):
        """Process only IDs active before fetch; stale/older quotes cannot trigger."""
        if not ids:
            return 0
        count = 0
        with self.connect(write=True) as db:
            for watch_id in ids:
                row = db.execute("SELECT * FROM watches WHERE id=? AND status='ACTIVE'",
                                 (watch_id,)).fetchone()
                if not row:
                    continue
                q = quotes.get(row["pair"])
                if (q is None or q.pair != row["pair"] or not fresh(q, now, config)
                        or q.timestamp < int(row["created"])
                        or (row["last_ts"] is not None and q.timestamp < row["last_ts"])):
                    continue
                spec = WatchSpec(row["pair"], price(row["entry"]), price(row["target"]),
                                 price(row["cl"]), bool(row["strict_cl"]))
                event = outcome(spec, q.last)
                db.execute("""UPDATE watches SET last_price=?,last_ts=?,status=?,ended=?
                           WHERE id=?""", (display(q.last), q.timestamp, event or "ACTIVE",
                           now if event else None, watch_id))
                if event:
                    limit = spec.target if event == "TARGET" else spec.cl
                    msg = (f"SCALPWATCH #{watch_id} | {event} TERCAPAI\n"
                           f"{symbol(spec.pair)} | Last: {display(q.last)} IDR\n"
                           f"Entry acuan: {display(spec.entry)} | Batas: {display(limit)}\n"
                           f"Perubahan harga kotor: {gross_change(spec.entry, q.last)}\n"
                           f"Timestamp ticker: {utc(q.timestamp)}\n"
                           "Notifikasi saja; bukan eksekusi order. Pantauan selesai.")
                    self.enqueue(db, row["owner"], msg, now)
                    count += 1
        return count

    def pending(self, now):
        with self.connect() as db:
            row = db.execute("""SELECT * FROM outbox WHERE sent IS NULL AND discarded IS NULL AND next_try<=?
                             ORDER BY id LIMIT 1""", (now,)).fetchone()
            return dict(row) if row else None

    def mark_sent(self, id_, now):
        with self.connect(write=True) as db:
            db.execute("UPDATE outbox SET sent=? WHERE id=? AND sent IS NULL", (now, id_))

    def discard(self, id_, now):
        with self.connect(write=True) as db:
            db.execute("UPDATE outbox SET discarded=? WHERE id=? AND sent IS NULL", (now, id_))

    def retry(self, id_, now, delay):
        with self.connect(write=True) as db:
            db.execute("""UPDATE outbox SET attempts=attempts+1,next_try=?
                       WHERE id=? AND sent IS NULL""", (now + delay, id_))


def symbol(pair):
    return pair[:-4].upper() + "/IDR"
