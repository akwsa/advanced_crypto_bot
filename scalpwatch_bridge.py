"""Jalur A bridge: tempel ScalpWatch ke bot Telegram existing (python-telegram-bot).

Staging dry-run, notifikasi saja. Tanpa token baru, tanpa order.
Host existing menyediakan Application + Config.ADMIN_IDS/ALLOWED_USER_IDS.
Allowlist ScalpWatch wajib diisi ID numerik Agung; kosong = fail-closed.
"""
import asyncio
import logging
import os

LOG = logging.getLogger("scalpwatch_bridge")
COMMANDS = ("scalpwatch", "scalpwatch_list", "scalpwatch_cancel", "scalpwatch_help")


def build_watcher(app, config_path=None):
    """Buat IntegratedWatcher memakai sender bot existing. None bila allowlist kosong."""
    from scalpwatch.config import Config
    from scalpwatch.integration import IntegratedWatcher

    cfg = Config.load(config_path or os.environ.get("SCALPWATCH_CONFIG", "scalpwatch_config.json"))
    if not cfg.allowed_user_ids:
        LOG.warning("ScalpWatch nonaktif: allowed_user_ids kosong (perlu ID numerik Agung)")
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.get_event_loop()

    def send_existing(chat_id, text):
        fut = asyncio.run_coroutine_threadsafe(
            app.bot.send_message(chat_id=chat_id, text=text), loop)
        fut.result(timeout=15)

    return IntegratedWatcher(cfg, send_existing)


def register(app, watcher):
    """Daftarkan 4 command sebelum handler lama; private chat saja."""
    from telegram.ext import CommandHandler

    async def handler(update, context):
        if watcher is None or update.effective_chat.type != "private":
            return
        text = update.message.text if update.message else ""
        await asyncio.to_thread(
            watcher.dispatch, update.effective_chat.id, update.effective_user.id,
            text, chat_type="private", update_id=update.update_id)

    for cmd in COMMANDS:
        app.add_handler(CommandHandler(cmd, handler), group=-1)
    return handler
