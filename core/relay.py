"""
Newsletter fan-out.

When a new message appears in a watched topic, the bot looks up that topic's
Newsletter List and delivers the post to every subscriber's private chat.

Delivery modes:
  copy    - re-sends the post as if the bot authored it, which works even when
            the source supergroup is private or has forwarding restricted, and
            allows inline controls ("Open in group" / "Unsubscribe") to be
            attached. This is the default.
  forward - a plain Telegram forward, preserving the "Forwarded from" header.
            Inline controls cannot be attached to a forward.

Albums (media groups) arrive as several separate messages that share a
`media_group_id`. They are buffered briefly and delivered with copyMessages /
forwardMessages so subscribers see one album instead of loose photos.
"""

import asyncio
import logging
import time
from typing import Dict, List, Optional
from pydantic import BaseModel, Field
from telegram import Bot, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError
from config import BotConfig
from core.keyboards import build_post_controls
from core.links import build_topic_message_link
from core.storage import SubscriptionStore
from core.topics import Topic

logger = logging.getLogger(__name__)

# BadRequest texts that mean the user can never be reached again.
PERMANENT_FAILURE_HINTS = (
    "chat not found",
    "user is deactivated",
    "bot was blocked",
    "bot can't initiate conversation",
    "peer_id_invalid",
)

STATUS_DELIVERED = "delivered"
STATUS_BLOCKED = "blocked"
STATUS_FAILED = "failed"


class RelayResult(BaseModel):
    """Outcome of relaying one post to one topic's Newsletter List."""

    topic_name: str
    thread_id: int
    message_count: int = 1
    recipients: int = 0
    delivered: int = 0
    blocked: int = 0
    failed: int = 0
    post_link: Optional[str] = None
    duration: float = 0.0

    @property
    def summary(self) -> str:
        return (
            f"topic='{self.topic_name}' recipients={self.recipients} "
            f"delivered={self.delivered} blocked={self.blocked} "
            f"failed={self.failed} in {self.duration:.2f}s"
        )


async def _send_once(
    bot: Bot,
    chat_id: int,
    from_chat_id: int,
    message_ids: List[int],
    delivery_mode: str,
    reply_markup: Optional[InlineKeyboardMarkup]
) -> None:
    """Perform a single delivery attempt to one subscriber."""
    is_album = len(message_ids) > 1

    if delivery_mode == "forward":
        if is_album:
            await bot.forward_messages(
                chat_id=chat_id,
                from_chat_id=from_chat_id,
                message_ids=message_ids,
            )
        else:
            await bot.forward_message(
                chat_id=chat_id,
                from_chat_id=from_chat_id,
                message_id=message_ids[0],
            )
        return

    if is_album:
        # copyMessages keeps the album grouped but accepts no reply_markup.
        await bot.copy_messages(
            chat_id=chat_id,
            from_chat_id=from_chat_id,
            message_ids=message_ids,
        )
    else:
        await bot.copy_message(
            chat_id=chat_id,
            from_chat_id=from_chat_id,
            message_id=message_ids[0],
            reply_markup=reply_markup,
        )


async def deliver_to_subscriber(
    bot: Bot,
    store: SubscriptionStore,
    user_id: int,
    from_chat_id: int,
    message_ids: List[int],
    delivery_mode: str = "copy",
    reply_markup: Optional[InlineKeyboardMarkup] = None
) -> str:
    """
    Deliver one post to a single subscriber.

    Users who blocked the bot are flagged in the store so later broadcasts skip
    them; transient errors are retried once.

    Returns one of: 'delivered', 'blocked', 'failed'.
    """
    for attempt in (1, 2):
        try:
            await _send_once(bot, user_id, from_chat_id, message_ids, delivery_mode, reply_markup)
            return STATUS_DELIVERED

        except Forbidden:
            # The user blocked the bot or never opened the private chat.
            logger.info("Subscriber %d is unreachable (blocked the bot); flagging.", user_id)
            store.mark_blocked(user_id, True)
            return STATUS_BLOCKED

        except RetryAfter as e:
            # Flood control: honour the requested pause, then try once more.
            wait_for = float(getattr(e, "retry_after", 1.0)) + 0.5
            logger.warning("Rate limited while messaging %d; waiting %.1fs", user_id, wait_for)
            if attempt == 2:
                return STATUS_FAILED
            await asyncio.sleep(wait_for)

        except BadRequest as e:
            reason = (getattr(e, "message", "") or str(e)).lower()
            if any(hint in reason for hint in PERMANENT_FAILURE_HINTS):
                logger.info("Subscriber %d permanently unreachable (%s); flagging.", user_id, reason)
                store.mark_blocked(user_id, True)
                return STATUS_BLOCKED
            logger.error("Bad request while messaging %d: %s", user_id, e)
            return STATUS_FAILED

        except (NetworkError, TelegramError) as e:
            logger.warning("Transient error while messaging %d (attempt %d): %s", user_id, attempt, e)
            if attempt == 2:
                return STATUS_FAILED
            await asyncio.sleep(1.0)

        except Exception as e:
            logger.exception("Unexpected error while messaging %d: %s", user_id, e)
            return STATUS_FAILED

    return STATUS_FAILED


async def relay_post(
    bot: Bot,
    config: BotConfig,
    store: SubscriptionStore,
    topic: Topic,
    source_chat_id: int,
    message_ids: List[int],
    source_chat_username: Optional[str] = None
) -> RelayResult:
    """
    Relay a post to every member of its topic's Newsletter List.

    Deliveries run concurrently with a bounded semaphore; the application level
    AIORateLimiter still enforces Telegram's global limits, the semaphore just
    keeps the number of in-flight requests (and memory) predictable.
    """
    started = time.monotonic()
    result = RelayResult(
        topic_name=topic.name,
        thread_id=topic.thread_id,
        message_count=len(message_ids),
    )

    recipients = store.newsletter_list(topic.thread_id)
    result.recipients = len(recipients)
    if not recipients:
        logger.info("No subscribers for topic '%s'; nothing to relay.", topic.name)
        result.duration = time.monotonic() - started
        return result

    result.post_link = build_topic_message_link(
        chat_id_or_username=str(source_chat_id),
        message_id=message_ids[0],
        thread_id=topic.thread_id,
        chat_username=source_chat_username,
    )

    # Albums cannot carry inline controls (copyMessages takes no reply_markup).
    reply_markup = None
    if config.attach_post_controls and len(message_ids) == 1 and config.delivery_mode == "copy":
        reply_markup = build_post_controls(topic, result.post_link)

    semaphore = asyncio.Semaphore(config.broadcast_concurrency)
    delivered_ids: List[int] = []

    async def worker(user_id: int) -> str:
        async with semaphore:
            status = await deliver_to_subscriber(
                bot=bot,
                store=store,
                user_id=user_id,
                from_chat_id=source_chat_id,
                message_ids=message_ids,
                delivery_mode=config.delivery_mode,
                reply_markup=reply_markup,
            )
            if config.broadcast_delay:
                await asyncio.sleep(config.broadcast_delay)
            return status

    statuses = await asyncio.gather(
        *(worker(sub.user_id) for sub in recipients),
        return_exceptions=True,
    )

    for subscriber, status in zip(recipients, statuses):
        if isinstance(status, BaseException):
            logger.error("Delivery task crashed for %d: %s", subscriber.user_id, status)
            result.failed += 1
        elif status == STATUS_DELIVERED:
            result.delivered += 1
            delivered_ids.append(subscriber.user_id)
        elif status == STATUS_BLOCKED:
            result.blocked += 1
        else:
            result.failed += 1

    store.bump_delivered(delivered_ids)
    result.duration = time.monotonic() - started
    logger.info("Relay complete: %s", result.summary)
    return result


class MediaGroupCollector:
    """
    Buffers the messages of an album so they can be relayed as one group.

    Telegram delivers each item of an album as its own update. The first item
    opens a short collection window; when it closes, the whole batch is handed
    to the flush callback in message-id order.
    """

    def __init__(self, window: float, flush_callback):
        self.window = window
        self._flush_callback = flush_callback
        self._pending: Dict[str, Dict] = {}

    def add(self, media_group_id: str, topic: Topic, chat, message) -> None:
        """Add an album item, starting the collection window if it is the first."""
        bucket = self._pending.get(media_group_id)
        if bucket is None:
            bucket = {
                "topic": topic,
                "chat": chat,
                "message_ids": [],
                "task": None,
            }
            self._pending[media_group_id] = bucket
            bucket["task"] = asyncio.create_task(self._flush_later(media_group_id))

        bucket["message_ids"].append(message.message_id)

    async def _flush_later(self, media_group_id: str) -> None:
        try:
            await asyncio.sleep(self.window)
        except asyncio.CancelledError:
            return

        bucket = self._pending.pop(media_group_id, None)
        if not bucket or not bucket["message_ids"]:
            return

        try:
            await self._flush_callback(
                bucket["topic"],
                bucket["chat"],
                sorted(bucket["message_ids"]),
            )
        except Exception as e:
            logger.exception("Failed to flush media group %s: %s", media_group_id, e)

    def cancel_all(self) -> None:
        """Drop pending album timers, used during shutdown."""
        for bucket in self._pending.values():
            task = bucket.get("task")
            if task and not task.done():
                task.cancel()
        self._pending.clear()


class RelayStats(BaseModel):
    """Session counters surfaced by /stats and the status page."""

    relayed_posts: int = 0
    delivered_messages: int = 0
    failed_messages: int = 0
    blocked_users: int = 0
    last_relay_at: Optional[float] = None
    last_topic: Optional[str] = None
    history: List[str] = Field(default_factory=list)

    def record(self, result: RelayResult) -> None:
        self.relayed_posts += 1
        self.delivered_messages += result.delivered
        self.failed_messages += result.failed
        self.blocked_users += result.blocked
        self.last_relay_at = time.time()
        self.last_topic = result.topic_name
        self.history.append(result.summary)
        # Keep only a short tail; this lives in memory for the whole session.
        del self.history[:-20]
