"""
Supergroup listener.

Every new message in the watched supergroup is matched against the Telegram
Topic List by its topic of origin. Known topics are relayed to their Newsletter
List; anything posted in an unlisted topic is ignored.

For the bot to see group messages at all, group privacy must be disabled for
it in @BotFather (/setprivacy -> Disable) or it must be a group administrator.
"""

import logging
import time
from collections import OrderedDict
from typing import Optional, Tuple
from telegram import Chat, Update
from telegram.ext import ContextTypes
from config import BotConfig
from core.lifecycle import BotController
from core.relay import MediaGroupCollector, relay_post
from core.storage import SubscriptionStore
from core.topics import Topic, thread_id_for_message

logger = logging.getLogger(__name__)

# Guards against relaying the same post twice within a session (for example
# when an update is redelivered after a restart).
RELAYED_CACHE_SIZE = 500
_relayed: "OrderedDict[Tuple[int, int, int], float]" = OrderedDict()


def _already_relayed(chat_id: int, message_id: int, revision: int = 0) -> bool:
    """
    Record a message id and report whether it had been seen before.

    `revision` separates an edit from the original post so that, with
    RELAY_EDITS enabled, the corrected version is still delivered.
    """
    key = (chat_id, message_id, revision)
    if key in _relayed:
        return True
    _relayed[key] = time.time()
    while len(_relayed) > RELAYED_CACHE_SIZE:
        _relayed.popitem(last=False)
    return False


def _is_watched_chat(config: BotConfig, chat: Chat) -> bool:
    """Check the message came from the configured source supergroup."""
    configured = (config.source_chat_id or "").strip()
    if not configured:
        # Single-group deployment: relay from whichever group the bot is in.
        return True
    if configured.startswith("@"):
        return (chat.username or "").lower() == configured.lstrip("@").lower()
    return configured == str(chat.id)


def _is_stale(config: BotConfig, message) -> bool:
    """
    Check whether a post is older than MAX_BACKLOG_MINUTES.

    Telegram queues updates for about 24 hours, so a server that was asleep
    receives a backlog on wake. This keeps that backlog from arriving as a
    burst of stale notifications.
    """
    if not config.max_backlog_minutes or not getattr(message, "date", None):
        return False
    age_seconds = time.time() - message.date.timestamp()
    return age_seconds > config.max_backlog_minutes * 60


def _resolve_topic(config: BotConfig, message) -> Tuple[Optional[Topic], int]:
    """Find which Newsletter List, if any, owns this message."""
    thread_id = thread_id_for_message(message)
    return config.topics.by_thread_id(thread_id), thread_id


async def handle_topic_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Relay a new supergroup post to the Newsletter List of its topic."""
    message = update.effective_message
    chat = update.effective_chat
    if not message or not chat or chat.type not in (Chat.GROUP, Chat.SUPERGROUP):
        return

    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]
    controller: BotController = context.bot_data["controller"]
    collector: MediaGroupCollector = context.bot_data["media_groups"]

    if not _is_watched_chat(config, chat):
        logger.debug("Ignoring message from unwatched chat %s", chat.id)
        return

    controller.touch()

    # Never relay the bot's own posts, which would create a loop.
    if message.from_user and message.from_user.id == context.bot.id:
        return

    topic, thread_id = _resolve_topic(config, message)
    if topic is None:
        logger.debug(
            "Message %d is in unlisted topic (thread %s); ignoring.",
            message.message_id, thread_id
        )
        return

    if _is_stale(config, message):
        logger.info(
            "Skipping stale post %d in '%s' (older than %d minute(s)).",
            message.message_id, topic.name, config.max_backlog_minutes
        )
        return

    # An edit carries its own revision so it is not mistaken for a duplicate.
    revision = 0
    if update.edited_message and message.edit_date:
        revision = int(message.edit_date.timestamp())

    if _already_relayed(chat.id, message.message_id, revision):
        logger.debug("Message %d was already relayed; skipping.", message.message_id)
        return

    # Albums arrive as several updates; buffer them and relay as one group.
    if message.media_group_id:
        collector.add(str(message.media_group_id), topic, chat, message)
        return

    logger.info(
        "New post in topic '%s' (thread %s, message %d); starting fan-out.",
        topic.name, thread_id, message.message_id
    )
    result = await relay_post(
        bot=context.bot,
        config=config,
        store=store,
        topic=topic,
        source_chat_id=chat.id,
        message_ids=[message.message_id],
        source_chat_username=chat.username,
    )
    controller.record_relay(result)


def make_album_flusher(application, config: BotConfig, store: SubscriptionStore, controller: BotController):
    """
    Build the callback that relays a buffered album.

    The collector owns the timing; this closure owns the delivery, so the two
    concerns stay testable in isolation.
    """
    async def flush(topic: Topic, chat: Chat, message_ids) -> None:
        logger.info(
            "Relaying album of %d item(s) in topic '%s'.", len(message_ids), topic.name
        )
        result = await relay_post(
            bot=application.bot,
            config=config,
            store=store,
            topic=topic,
            source_chat_id=chat.id,
            message_ids=list(message_ids),
            source_chat_username=chat.username,
        )
        controller.record_relay(result)

    return flush
