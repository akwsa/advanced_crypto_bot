"""Token-free adapter for an existing Telegram bot (no second getUpdates)."""
import logging
import threading
from .http import TransportError
from .instance import single_instance
from .market import Indodax
from .runner import market_loop, outbound_loop
from .service import Service

LOG = logging.getLogger("scalpwatch")


class IntegratedWatcher:
    """Host owns authentication and must route private messages only.
    send_message(chat_id, text) is synchronous, raises on failure, and uses
    the host's existing transport with a bounded timeout. No bot token here.
    """
    def __init__(self, config, send_message, *, client=None, service=None):
        if not config.allowed_user_ids:
            raise ValueError("Allowlist empty")
        self.service = service if service is not None else Service(config)
        self.client = client if client is not None else Indodax(config)
        self.send_message = send_message
        self._threads = []
        self._stop = threading.Event()
        self._lock_context = None
        self.failed = False

    def _send(self, chat, message):
        try:
            self.send_message(chat, message)
        except TransportError:
            raise
        except Exception:
            raise TransportError() from None

    def _supervise(self, loop, dependency):
        try:
            loop(self.service, dependency, self._stop)
        except Exception:
            self.failed = True
            self._stop.set()
            LOG.error("Integrated watcher worker stopped unexpectedly")

    def start(self):
        if self._lock_context is not None:
            raise RuntimeError("Watcher already started")
        self._lock_context = single_instance(self.service.config.database)
        try:
            self._lock_context.__enter__()
        except BaseException:
            self._lock_context = None
            raise
        self._stop.clear()
        self.failed = False
        self._threads = [threading.Thread(target=self._supervise, args=(market_loop, self.client)),
                         threading.Thread(target=self._supervise, args=(outbound_loop, self._send))]
        for t in self._threads:
            t.start()

    def dispatch(self, chat_id, user_id, text, *, chat_type, update_id=None):
        if chat_type != "private":
            return False
        return self.service.dispatch(chat_id, user_id, text, update_id=update_id)

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join()
        self._threads = []
        if self._lock_context is not None:
            self._lock_context.__exit__(None, None, None)
            self._lock_context = None
