import unittest
from scalpwatch.telegram import Telegram, accept_update
from scalpwatch.http import TransportError
from scalpwatch.config import Config
from tests.helpers import Fixture

# Synthetic string only — never real credentials or network.
DUMMY = "123:fake_test_value"


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)
        self.f.poll(tick=0)

    def update(self, id_=1, owner=101, chat_type="private", text="/scalpwatch SKYAI 1510 1680 bawah1510"):
        return {"update_id": id_, "message": {"chat": {"id":owner,"type":chat_type},
                "from":{"id":owner,"is_bot":False},"text":text}}

    def test_valid_update_and_cursor(self):
        accept_update(self.f.service, self.update(id_=45))
        self.assertEqual(self.f.service.store.offset(), 46)
        self.assertEqual(len(self.f.rows("watches")), 1)

    def test_replay_and_out_of_order_cursor(self):
        for uid in (45,45,44):
            accept_update(self.f.service, self.update(id_=uid))
        self.assertEqual(self.f.service.store.offset(), 46)
        self.assertEqual(len(self.f.rows("watches")), 1)
        self.assertEqual(len(self.f.rows("outbox")), 1)  # duplicate and old offset ignored

    def test_group_and_unapproved_silent(self):
        accept_update(self.f.service, self.update(chat_type="group"))
        accept_update(self.f.service, self.update(id_=2, owner=999))
        self.assertEqual(self.f.rows("outbox"), [])
        self.assertEqual(self.f.service.store.offset(), 3)

    def test_nontext_and_unrelated_updates(self):
        accept_update(self.f.service, self.update(text=None))
        accept_update(self.f.service, {"update_id":2,"edited_message":{}})
        self.assertEqual(self.f.rows("outbox"), [])
        self.assertEqual(self.f.service.store.offset(), 3)

    def test_telegram_request_contract(self):
        calls = []
        def request(url, timeout, payload):
            calls.append((url, timeout, payload))
            return {"ok":True,"result":[]}
        bot = Telegram(DUMMY, Config(), request)
        self.assertEqual(bot.get_updates(8), [])
        bot.send(101, "notification")
        self.assertTrue(calls[0][0].endswith("/getUpdates"))
        self.assertEqual(calls[0][2], {"timeout":15,"allowed_updates":["message"],"offset":8})
        self.assertTrue(calls[1][0].endswith("/sendMessage"))
        self.assertEqual(calls[1][2], {"chat_id":101,"text":"notification"})

    def test_telegram_error_retry_after_redacted(self):
        def request(*args):
            return {"ok":False,"error_code":429,"description": DUMMY,
                    "parameters":{"retry_after":17}}
        with self.assertRaises(TransportError) as error:
            Telegram(DUMMY, Config(), request).send(101, "not sent")
        self.assertEqual(error.exception.retry_after, 17)
        self.assertNotIn(DUMMY, str(error.exception))

    def test_existing_webhook_not_modified(self):
        calls = []
        def request(url, timeout, payload):
            calls.append(url.rsplit("/",1)[-1])
            return {"ok":True,"result":{"url":"https://example.invalid/hook"}}
        with self.assertRaises(RuntimeError):
            Telegram(DUMMY, Config(), request).verify_polling()
        self.assertEqual(calls, ["getWebhookInfo"])
