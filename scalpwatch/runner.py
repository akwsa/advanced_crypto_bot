"""Independent market, inbound and outbound loops; no trading dependencies."""
import logging
import threading
import time
from .http import TransportError
from .telegram import accept_update

LOG = logging.getLogger("scalpwatch")


def backoff(failures, config, retry_after=0):
    return max(min(config.max_backoff_seconds, 2 ** min(16, max(0, failures - 1))),
               retry_after)


def send_once(service, send):
    """One durable outbox item. Return wait seconds; only one dispatcher per DB."""
    now = service.clock()
    row = service.store.pending(now)
    if row is None:
        return 0.25
    if row["owner"] not in service.config.allowed_user_ids:
        service.store.discard(row["id"], now)
        return 0
    try:
        send(row["owner"], row["message"])
    except TransportError as exc:
        delay = backoff(row["attempts"] + 1, service.config, exc.retry_after)
        service.store.retry(row["id"], service.clock(), delay)
        LOG.warning("Telegram delivery deferred; retry scheduled")
        return delay if exc.status == 429 else 0.25
    service.store.mark_sent(row["id"], service.clock())
    # Space messages even when queued, to avoid burst spam to one private chat.
    return 1.05


def market_loop(service, client, stop):
    failures = 0
    while not stop.is_set():
        start = time.monotonic()
        try:
            service.poll_market(client)
            failures = 0
            interval = (service.config.poll_seconds if service.store.active_ids()
                        else service.config.idle_poll_seconds)
            wait = max(0, interval - (time.monotonic() - start))
        except TransportError as exc:
            failures += 1
            wait = max(service.config.poll_seconds,
                       backoff(failures, service.config, exc.retry_after))
            LOG.warning("Public market data unavailable; no price evaluation")
        stop.wait(wait)


def inbound_loop(service, telegram, stop):
    failures = 0
    while not stop.is_set():
        try:
            batch = telegram.get_updates(service.store.offset())
            updates = sorted((u for u in batch if isinstance(u, dict)
                              and type(u.get("update_id")) is int), key=lambda u: u["update_id"])
            for update in updates:
                accept_update(service, update)
            failures = 0
            if not batch:
                stop.wait(0.1)
        except TransportError as exc:
            failures += 1
            LOG.warning("Telegram polling unavailable; retry scheduled")
            stop.wait(backoff(failures, service.config, exc.retry_after))


def outbound_loop(service, send, stop):
    while not stop.is_set():
        stop.wait(send_once(service, send))


def run(service, client, telegram):
    stop = threading.Event()
    errors = []

    def supervise(fn, *args):
        try:
            fn(*args, stop)
        except Exception:
            # Avoid traceback with sensitive URLs or user text.
            LOG.error("Worker stopped unexpectedly; stopping all workers")
            errors.append(True)
            stop.set()

    workers = [
        threading.Thread(target=supervise, args=(market_loop, service, client)),
        threading.Thread(target=supervise, args=(inbound_loop, service, telegram)),
        threading.Thread(target=supervise, args=(outbound_loop, service, telegram.send))
    ]
    for worker in workers:
        worker.start()
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        stop.set()
    finally:
        for worker in workers:
            worker.join()
    return 1 if errors else 0
