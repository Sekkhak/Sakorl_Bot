"""Permalink helpers for messages published inside a forum supergroup topic."""

from typing import Optional
from core.topics import GENERAL_TOPIC_THREAD_ID


def build_topic_message_link(
    chat_id_or_username: str,
    message_id: int,
    thread_id: int = GENERAL_TOPIC_THREAD_ID,
    chat_username: Optional[str] = None
) -> Optional[str]:
    """
    Generate a direct web/app hyperlink to a message inside a supergroup topic.

    Public supergroups:  https://t.me/<username>/<thread_id>/<message_id>
    Private supergroups: https://t.me/c/<internal_id>/<thread_id>/<message_id>

    Messages in the General topic have no thread segment. Returns None when the
    chat cannot be addressed by a public link or a -100 style id.
    """
    thread_segment = "" if not thread_id or thread_id == GENERAL_TOPIC_THREAD_ID else f"/{thread_id}"

    if chat_username:
        return f"https://t.me/{chat_username.lstrip('@')}{thread_segment}/{message_id}"

    target_str = str(chat_id_or_username or "").strip()
    if not target_str:
        return None

    if target_str.startswith("@"):
        return f"https://t.me/{target_str.lstrip('@')}{thread_segment}/{message_id}"

    if target_str.startswith("-100"):
        # Private supergroup links drop the -100 prefix from the chat id.
        internal_id = target_str[4:]
        return f"https://t.me/c/{internal_id}{thread_segment}/{message_id}"

    return None


def build_subscribe_deep_link(bot_username: Optional[str], topic_key: str = "") -> Optional[str]:
    """
    Build a `t.me` deep link that opens the bot and pre-selects a topic.

    Sharing this link inside the supergroup is the cheapest way to onboard
    users: tapping it opens the private chat (which Telegram requires before
    the bot may message them) and subscribes them in one step.
    """
    if not bot_username:
        return None
    username = bot_username.lstrip("@")
    if not topic_key:
        return f"https://t.me/{username}?start=subscribe"
    return f"https://t.me/{username}?start=sub_{topic_key}"
