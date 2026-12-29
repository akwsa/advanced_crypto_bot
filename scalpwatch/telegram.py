"""Optional direct Telegram transport. No credential values are stored."""
import re
from .http import request_json, TransportError, retry_seconds


class Telegram:
    def __init__(self, token, config, request=request_json):
        if not isinstance(token, str) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("Telegram bot token belum dikonfigurasi secara lokal.")
        self._base = "https://api.telegram.org/bot" + token + "/"
        self.config, self.request = config, request

    def _call(self, method, data):
        response = self.request(self._base + method, self.config.telegram_timeout_seconds, data)
        if not isinstance(response, dict) or response.get("ok") is not True:
            response = response if isinstance(response, dict) else {}
            params = response.get("parameters") or {}
            delay = retry_seconds(params.get("retry_after")) if isinstance(params, dict) else 0
            raise TransportError(response.get("error_code"), delay)
        return response.get("result")

    def get_updates(self, offset):
        data = {"timeout": self.config.telegram_poll_seconds, "allowed_updates": ["message"]}
        if offset is not None:
            data["offset"] = offset
        result = self._call("getUpdates", data)
        if not isinstance(result, list):
            raise TransportError()
        return result

    def send(self, owner, message):
        # One queued message per request, plain text, no parse mode.
        if not 0 < len(message) <= 3500:
            raise ValueError("Invalid queued message size")
        self._call("sendMessage", {"chat_id": owner, "text": message})

    def verify_polling(self):
        info = self._call("getWebhookInfo", {})
        if not isinstance(info, dict) or info.get("url"):
            raise RuntimeError("Long polling tidak boleh berjalan bersama webhook. Gunakan adapter.")


def accept_update(service, update):
    """Only private, allowlisted users; ignore group/channel/edited messages."""
    if not isinstance(update, dict) or type(update.get("update_id")) is not int:
        return
    uid = update["update_id"]
    offset = service.store.offset()
    if offset is not None and uid < offset:
        return
    msg = update.get("message")
    if isinstance(msg, dict):
        chat, sender = msg.get("chat"), msg.get("from")
        if (isinstance(chat, dict) and isinstance(sender, dict)
                and chat.get("type") == "private" and not sender.get("is_bot")
                and type(chat.get("id")) is int and type(sender.get("id")) is int):
            service.dispatch(chat["id"], sender["id"], msg.get("text"), update_id=uid)
    service.store.advance(uid)
