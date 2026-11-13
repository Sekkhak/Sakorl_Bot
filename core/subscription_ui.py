"""
Rendering of the interest picker.

Kept out of the handlers so that the picker looks and behaves identically
whether it was opened by /start, by /topics, or by an inline button.
"""

import logging
from typing import Optional
from telegram import Bot, Message
from telegram.error import BadRequest
from config import BotConfig
from core.keyboards import build_interest_picker
from core.messages import interest_prompt, no_topics_configured
from core.storage import SubscriptionStore

logger = logging.getLogger(__name__)


async def send_interest_picker(
    bot: Bot,
    chat_id: int,
    user_id: int,
    config: BotConfig,
    store: SubscriptionStore
) -> Optional[Message]:
    """Send a fresh interest picker reflecting the user's current selection."""
    if not config.has_topics:
        return await bot.send_message(
            chat_id=chat_id,
            text=no_topics_configured(),
            parse_mode="HTML",
        )

    selected = store.get_topics(user_id)
    return await bot.send_message(
        chat_id=chat_id,
        text=interest_prompt(config.topics, selected),
        parse_mode="HTML",
        reply_markup=build_interest_picker(config.topics, selected),
    )


async def refresh_interest_picker(
    query,
    user_id: int,
    config: BotConfig,
    store: SubscriptionStore
) -> None:
    """
    Update an existing picker in place after a selection change.

    Telegram rejects an edit that would not change anything; that particular
    error is harmless and ignored.
    """
    selected = store.get_topics(user_id)
    try:
        await query.edit_message_text(
            text=interest_prompt(config.topics, selected),
            parse_mode="HTML",
            reply_markup=build_interest_picker(config.topics, selected),
        )
    except BadRequest as e:
        if "message is not modified" not in (getattr(e, "message", "") or str(e)).lower():
            logger.warning("Could not refresh interest picker: %s", e)
