"""Shared test doubles: a scriptable Telegram bot and a minimal controller."""

from typing import Dict, List, Optional


class FakeBot:
    """
    Records delivery calls instead of talking to Telegram.

    `errors` maps a recipient chat id to an exception; when `transient` lists
    that id, the exception is raised only on the first attempt so retry
    behaviour can be exercised.
    """

    def __init__(
        self,
        bot_id: int = 777,
        username: str = "sakorl_test_bot",
        errors: Optional[Dict[int, BaseException]] = None,
        transient: Optional[List[int]] = None,
    ):
        self.id = bot_id
        self.username = username
        self.errors = errors or {}
        self.transient = set(transient or [])
        self.attempts: Dict[int, int] = {}

        self.copied: List[dict] = []
        self.copied_groups: List[dict] = []
        self.forwarded: List[dict] = []
        self.forwarded_groups: List[dict] = []
        self.sent: List[dict] = []

    def _maybe_fail(self, chat_id: int) -> None:
        self.attempts[chat_id] = self.attempts.get(chat_id, 0) + 1
        error = self.errors.get(chat_id)
        if not error:
            return
        if chat_id in self.transient and self.attempts[chat_id] > 1:
            return
        raise error

    async def copy_message(self, chat_id, from_chat_id, message_id, reply_markup=None, **kwargs):
        self._maybe_fail(chat_id)
        self.copied.append({
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id,
            "reply_markup": reply_markup,
        })
        return {"message_id": 1}

    async def copy_messages(self, chat_id, from_chat_id, message_ids, **kwargs):
        self._maybe_fail(chat_id)
        self.copied_groups.append({
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_ids": list(message_ids),
        })
        return [{"message_id": 1}]

    async def forward_message(self, chat_id, from_chat_id, message_id, **kwargs):
        self._maybe_fail(chat_id)
        self.forwarded.append({
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id,
        })
        return {"message_id": 1}

    async def forward_messages(self, chat_id, from_chat_id, message_ids, **kwargs):
        self._maybe_fail(chat_id)
        self.forwarded_groups.append({
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_ids": list(message_ids),
        })
        return [{"message_id": 1}]

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append({"chat_id": chat_id, "text": text, **kwargs})
        return {"message_id": 1}


class StubUpdater:
    """Minimal stand-in for telegram.ext.Updater."""

    def __init__(self):
        self.running = False
        self.polling_kwargs = None

    async def start_polling(self, **kwargs):
        self.polling_kwargs = kwargs
        self.running = True

    async def stop(self):
        self.running = False


class StubApplication:
    """Minimal stand-in for telegram.ext.Application, for lifecycle tests."""

    def __init__(self, fail_on_start: bool = False):
        self.running = False
        self.updater = StubUpdater()
        self.bot_data = {}
        self.fail_on_start = fail_on_start
        self.shutdown_calls = 0

    async def start(self):
        if self.fail_on_start:
            raise RuntimeError("cannot start")
        self.running = True

    async def stop(self):
        self.running = False

    async def shutdown(self):
        self.shutdown_calls += 1


class StubController:
    """Stands in for BotController without needing a real Application."""

    def __init__(self):
        self.touches = 0
        self.results = []

    def touch(self) -> None:
        self.touches += 1

    def record_relay(self, result) -> None:
        self.results.append(result)

    def snapshot(self) -> dict:
        return {
            "state": "running",
            "uptime_human": "5m 0s",
            "relayed_posts": len(self.results),
            "delivered_messages": sum(r.delivered for r in self.results),
        }
