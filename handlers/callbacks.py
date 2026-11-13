import html
import logging
from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from config import BotConfig
from core.keyboards import (
    CB_CLEAR_ALL,
    CB_DONE,
    CB_NOOP,
    CB_OPEN_PICKER,
    CB_SELECT_ALL,
    CB_TOGGLE,
    CB_UNSUBSCRIBE,
    build_subscription_manage_keyboard,
)
from core.messages import saved_message, unsubscribed_topic_message
from core.storage import SubscriptionStore
from core.subscription_ui import refresh_interest_picker, send_interest_picker

logger = logging.getLogger(__name__)


async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle every inline button press from the picker and from relayed posts."""
    query = update.callback_query
    if not query:
        return

    user = update.effective_user
    chat = update.effective_chat
    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]

    if not user or not chat:
        return

    data = query.data or ""

    # Inert rows (category headers) just need an acknowledgement.
    if data == CB_NOOP:
        await query.answer()
        return

    # Pressing a button proves the private chat is open, so refresh the record.
    store.upsert_user(user.id, user.username, user.first_name or "")

    # -------------------------------------------------------------
    # 1. Toggle a single topic
    # -------------------------------------------------------------
    if data.startswith(CB_TOGGLE):
        thread_id = _parse_thread_id(data, CB_TOGGLE)
        topic = config.topics.by_thread_id(thread_id)
        if topic is None:
            await query.answer("That topic is no longer available.", show_alert=True)
            return

        now_subscribed = store.toggle(user.id, topic.thread_id)
        await query.answer(
            f"{'🔔 Added' if now_subscribed else '🔕 Removed'}: {topic.name}"
        )
        await refresh_interest_picker(query, user.id, config, store)
        return

    # -------------------------------------------------------------
    # 2. Bulk selection
    # -------------------------------------------------------------
    if data == CB_SELECT_ALL:
        store.set_topics(user.id, config.topics.thread_ids())
        await query.answer("✨ Subscribed to every topic.")
        await refresh_interest_picker(query, user.id, config, store)
        return

    if data == CB_CLEAR_ALL:
        store.set_topics(user.id, [])
        await query.answer("🧹 Selection cleared.")
        await refresh_interest_picker(query, user.id, config, store)
        return

    # -------------------------------------------------------------
    # 3. Save and close the picker
    # -------------------------------------------------------------
    if data == CB_DONE:
        subscribed = store.get_topics(user.id)
        await query.answer("Saved!")
        try:
            await query.edit_message_text(
                saved_message(config.topics, subscribed),
                parse_mode="HTML",
                reply_markup=build_subscription_manage_keyboard(),
            )
        except Exception as e:
            logger.warning("Could not finalise picker message: %s", e)
        logger.info(
            "User %d saved %d subscription(s): %s",
            user.id, len(subscribed), subscribed
        )
        return

    # -------------------------------------------------------------
    # 4. Re-open the picker
    # -------------------------------------------------------------
    if data == CB_OPEN_PICKER:
        await query.answer()
        await send_interest_picker(context.bot, chat.id, user.id, config, store)
        return

    # -------------------------------------------------------------
    # 5. One-tap unsubscribe from a delivered post
    # -------------------------------------------------------------
    if data.startswith(CB_UNSUBSCRIBE):
        thread_id = _parse_thread_id(data, CB_UNSUBSCRIBE)
        topic = config.topics.by_thread_id(thread_id)
        if topic is None:
            await query.answer("That topic is no longer available.", show_alert=True)
            return

        changed = store.unsubscribe(user.id, topic.thread_id)
        if not changed:
            await query.answer("You are not on that list anymore.", show_alert=True)
            return

        await query.answer(f"🔕 Unsubscribed from {topic.name}")
        await _strip_unsubscribe_button(query)
        await context.bot.send_message(
            chat_id=chat.id,
            text=unsubscribed_topic_message(topic),
            parse_mode="HTML",
            reply_markup=build_subscription_manage_keyboard(),
        )
        return

    logger.debug("Unhandled callback data from user %d: %s", user.id, html.escape(data))
    await query.answer()


def _parse_thread_id(data: str, prefix: str) -> int:
    """Extract the thread id from callback data, falling back to General (0)."""
    raw = data[len(prefix):].strip()
    try:
        return int(raw)
    except ValueError:
        logger.warning("Malformed callback payload: %s", data)
        return -1


async def _strip_unsubscribe_button(query) -> None:
    """
    Drop the unsubscribe button from a relayed post once it has been used.

    Any other buttons (such as "Open in group") are preserved so the reader can
    still reach the original discussion.
    """
    markup = query.message.reply_markup if query.message else None
    if not markup:
        return

    remaining = [
        [button for button in row if not (button.callback_data or "").startswith(CB_UNSUBSCRIBE)]
        for row in markup.inline_keyboard
    ]
    remaining = [row for row in remaining if row]

    try:
        await query.edit_message_reply_markup(
            reply_markup=InlineKeyboardMarkup(remaining) if remaining else None
        )
    except Exception as e:
        logger.debug("Could not update post controls after unsubscribe: %s", e)
