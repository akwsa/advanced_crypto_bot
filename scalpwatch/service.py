"""Integration API for an existing Telegram dispatcher and background workers."""
import threading
import time
from .market import fresh
from .model import parse_watch, pair_id
from .store import Store

HELP = (
    "SCALPWATCH — pemantau harga manual, bukan sinyal beli.\n"
    "/scalpwatch SKYAI 1510 1680 bawah1510\n"
    "/scalpwatch SKYAI 1510 1680 1490\n"
    "/scalpwatch_list\n"
    "/scalpwatch_cancel SKYAI\n"
    "Target >= batas; CL angka biasa <= batas; kata bawah = < batas. "
    "Entry adalah harga acuan; pantauan mulai langsung."
)
COMMANDS = {"/scalpwatch", "/scalpwatch_list", "/scalpwatch_cancel", "/scalpwatch_help"}


class Service:
    def __init__(self, config, store=None, clock=time.time):
        self.config = config
        self.store = store if store is not None else Store(config.database)
        self.clock = clock
        self._catalog_lock = threading.Lock()
        self._quotes = {}
        self._listed = set()
        self._catalog_time = None

    def dispatch(self, chat_id, user_id, text, *, update_id=None):
        """Returns True for recognized commands; replies are queued, not sent inline.
        Adapter must provide Telegram-authenticated IDs and private chat only.
        """
        if not isinstance(text, str):
            return False
        fields = text.strip().split(maxsplit=1)
        if not fields or fields[0].lower() not in COMMANDS:
            return False
        if (type(chat_id) is not int or type(user_id) is not int or
                chat_id != user_id or user_id not in self.config.allowed_user_ids):
            return True  # swallow unauthorized commands, no response
        if len(text) > 256:
            cmd, arg = "invalid", ""
        else:
            cmd, arg = fields[0].lower(), fields[1] if len(fields) == 2 else ""
        now = self.clock()

        def command(db):
            try:
                if cmd == "/scalpwatch":
                    spec = parse_watch(arg)
                    with self._catalog_lock:
                        if (self._catalog_time is None or
                                now - self._catalog_time > self.config.max_quote_age_seconds):
                            return "Data pasar belum tersedia/segar. Coba kembali."
                        if spec.pair not in self._listed:
                            return "Pair IDR tidak ditemukan pada ticker publik."
                        q = self._quotes.get(spec.pair)
                        if q is None or not fresh(q, now, self.config):
                            return "Harga pair belum segar. Coba kembali."
                    return self.store.add(db, user_id, spec, now, self.config.max_active_per_user)
                if cmd == "/scalpwatch_list" and not arg:
                    return self.store.listing(db, user_id, now, self.config)
                if cmd == "/scalpwatch_cancel":
                    return self.store.cancel(db, user_id, pair_id(arg), now)
                if cmd == "/scalpwatch_help" and not arg:
                    return HELP
                return HELP
            except ValueError as exc:
                return str(exc)
        self.store.handle(user_id, now, update_id, command)
        return True

    def poll_market(self, client):
        ids = self.store.active_ids()
        quotes, listed = client.fetch()
        now = self.clock()
        with self._catalog_lock:
            self._quotes, self._listed, self._catalog_time = quotes, listed, now
        return self.store.observe(ids, quotes, now, self.config)
