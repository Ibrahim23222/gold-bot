import asyncio
import unittest

from telegram.error import BadRequest

from telegram_result_delivery import send_result_message


class FakeBot:
    def __init__(self, failures=()):
        self.failures = list(failures)
        self.calls = []

    async def send_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.failures:
            error = self.failures.pop(0)
            if error is not None:
                raise error
        return type("Message", (), {"message_id": 4321})()


class TelegramResultDeliveryTests(unittest.TestCase):
    def test_bad_reply_retries_once_as_standalone(self):
        bot = FakeBot([BadRequest("reply target not found"), None])
        result = asyncio.run(send_result_message(
            bot, chat_id=-100123, text="final result", reply_to_message_id=77
        ))
        self.assertEqual(result.message_id, 4321)
        self.assertEqual(len(bot.calls), 2)
        self.assertIn("reply_parameters", bot.calls[0])
        self.assertNotIn("reply_parameters", bot.calls[1])
        self.assertEqual(bot.calls[1]["text"], "final result")

    def test_rejected_reply_and_standalone_return_terminal_rejection(self):
        bot = FakeBot([
            BadRequest("reply target not found"),
            BadRequest("message rejected"),
        ])
        result = asyncio.run(send_result_message(
            bot, chat_id=-100123, text="final result", reply_to_message_id=77
        ))
        self.assertIsNone(result)
        self.assertEqual(len(bot.calls), 2)

    def test_bad_request_without_reply_is_terminal(self):
        bot = FakeBot([BadRequest("message rejected")])
        result = asyncio.run(send_result_message(
            bot, chat_id=-100123, text="final result"
        ))
        self.assertIsNone(result)
        self.assertEqual(len(bot.calls), 1)

    def test_transport_error_is_not_retried(self):
        error = TimeoutError("transport timeout")
        bot = FakeBot([error])
        with self.assertRaises(TimeoutError):
            asyncio.run(send_result_message(
                bot, chat_id=-100123, text="final result", reply_to_message_id=77
            ))
        self.assertEqual(len(bot.calls), 1)


if __name__ == "__main__":
    unittest.main()
