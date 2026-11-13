import html
import logging
from telegram import Update
from telegram.ext import ContextTypes
from config import BotConfig
from core.keyboards import build_subscription_manage_keyboard
from core.lifecycle import BotController
from core.links import build_subscribe_deep_link
from core.messages import (
    admin_stats_message,
    help_message,
    subscription_summary,
    unsubscribed_all_message,
    welcome_message,
)
from core.storage import SubscriptionStore
from core.subscription_ui import send_interest_picker
from core.topics import thread_id_for_message

logger = logging.getLogger(__name__)

# Deep-link payloads that open the picker without pre-selecting anything.
GENERIC_START_PAYLOADS = ("subscribe", "start", "topics")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handle /start: greet the user and ask for their interests.

    This is also the moment the user becomes reachable - Telegram forbids a bot
    from messaging anyone who has not opened the conversation first, so the
    subscriber record is created here.
    """
    user = update.effective_user
    chat = update.effective_chat
    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]

    if not user or not chat:
        return

    # Outside a private chat /start is noise; point the user to the right place.
    if chat.type != "private":
        bot_username = context.bot.username
        link = build_subscribe_deep_link(bot_username)
        if link:
            await update.message.reply_text(
                f"👋 Message me privately to pick your interests: {link}",
                disable_web_page_preview=True,
            )
        return

    store.upsert_user(user.id, user.username, user.first_name or "")

    await update.message.reply_text(
        welcome_message(user.first_name or "", config.community_name, config.welcome_extra),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )

    # Honour `?start=sub_<topic-key>` deep links shared inside the group.
    payload = (context.args[0].strip().lower() if context.args else "")
    if payload and payload not in GENERIC_START_PAYLOADS:
        await _apply_start_payload(update, context, payload)

    await send_interest_picker(context.bot, chat.id, user.id, config, store)


async def _apply_start_payload(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    payload: str
) -> None:
    """Pre-subscribe a user arriving from a topic deep link."""
    user = update.effective_user
    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]

    if payload in ("sub_all", "all"):
        store.set_topics(user.id, config.topics.thread_ids())
        await update.message.reply_text(
            "✨ Subscribed you to <b>every</b> topic. Fine-tune below if you like.",
            parse_mode="HTML",
        )
        return

    token = payload[4:] if payload.startswith("sub_") else payload
    topic = config.topics.resolve(token)
    if not topic:
        logger.info("Ignoring unknown start payload '%s' from user %d", payload, user.id)
        return

    store.subscribe(user.id, topic.thread_id)
    await update.message.reply_text(
        f"🔔 Added you to <b>{html.escape(topic.name)}</b>.",
        parse_mode="HTML",
    )


async def topics_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Open the interest picker so the user can change their subscriptions."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or chat.type != "private":
        return

    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]

    store.upsert_user(user.id, user.username, user.first_name or "")
    await send_interest_picker(context.bot, chat.id, user.id, config, store)


async def mysubs_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show the user which Newsletter Lists they belong to."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or chat.type != "private":
        return

    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]

    subscribed = store.get_topics(user.id)
    await update.message.reply_text(
        subscription_summary(config.topics, subscribed),
        parse_mode="HTML",
        reply_markup=build_subscription_manage_keyboard() if config.has_topics else None,
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove the user from every Newsletter List."""
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or chat.type != "private":
        return

    store: SubscriptionStore = context.bot_data["store"]
    store.set_topics(user.id, [])
    await update.message.reply_text(unsubscribed_all_message(), parse_mode="HTML")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Explain what the bot does and list the commands."""
    chat = update.effective_chat
    if not chat or chat.type != "private":
        return

    config: BotConfig = context.bot_data["config"]
    await update.message.reply_text(
        help_message(config.topics, config.community_name),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Report the identifiers needed to configure the bot.

    Running /id inside a forum topic prints that topic's thread id together
    with a ready-to-paste TELEGRAM_TOPICS entry, which is the quickest way to
    build the Telegram Topic List.
    """
    user = update.effective_user
    chat = update.effective_chat
    message = update.effective_message

    lines = [
        "🆔 <b>Telegram Identifier Information</b>",
        f"• <b>Your User ID:</b> <code>{user.id}</code> ({html.escape(user.full_name or 'N/A')})",
        f"• <b>Chat ID:</b> <code>{chat.id}</code> ({html.escape(chat.title or chat.type)})",
        f"• <b>Chat Type:</b> <code>{chat.type}</code>",
    ]

    if chat.type in ("group", "supergroup"):
        thread_id = thread_id_for_message(message)
        # Telegram only exposes the topic's name when the command replies to the
        # topic-created service message, so otherwise leave a placeholder for
        # the administrator to fill in.
        topic_name = "General" if thread_id == 0 else "Topic Name"
        if message and message.reply_to_message and message.reply_to_message.forum_topic_created:
            topic_name = message.reply_to_message.forum_topic_created.name

        lines.extend([
            f"• <b>Topic Thread ID:</b> <code>{thread_id}</code>",
            "",
            "<b>Topic List entry for your .env:</b>",
            f"<code>{thread_id}|{html.escape(topic_name)}|Field|📌</code>",
        ])

    await update.effective_message.reply_text("\n".join(lines), parse_mode="HTML")


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Report Newsletter List sizes and session counters (administrators only)."""
    user = update.effective_user
    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]
    controller: BotController = context.bot_data["controller"]

    if not user or not config.is_admin(user.id):
        logger.warning("Unauthorized /stats attempt from user %s", user.id if user else "unknown")
        return

    counts = store.counts_by_topic(config.topics.thread_ids())
    snapshot = controller.snapshot()

    text = admin_stats_message(config.topics, counts, store.totals(), snapshot)

    wake_url = config.control_url("/wake")
    if wake_url:
        text += f"\n\n🔗 <b>Wake link:</b> {html.escape(wake_url)}"

    await update.effective_message.reply_text(
        text, parse_mode="HTML", disable_web_page_preview=True
    )


async def sleep_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Stop polling from inside Telegram (administrators only).

    Once stopped the bot can no longer receive commands, so the HTTP control
    link is the only way back - the reply spells that out.
    """
    user = update.effective_user
    config: BotConfig = context.bot_data["config"]
    controller: BotController = context.bot_data["controller"]

    if not user or not config.is_admin(user.id):
        return

    wake_url = config.control_url("/wake") or "the control link provided by your technical team"
    await update.effective_message.reply_text(
        "😴 <b>Going to sleep.</b>\n\n"
        "I will stop reading new posts. Restart me by opening:\n"
        f"{html.escape(wake_url)}",
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    await controller.stop_polling(actor=f"telegram:{user.id}")


async def fallback_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Reply to free-form private messages.

    The bot is a one-way newsletter, so anything that is not a command gets a
    short nudge towards the picker rather than silence.
    """
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat or chat.type != "private":
        return

    config: BotConfig = context.bot_data["config"]
    store: SubscriptionStore = context.bot_data["store"]

    store.upsert_user(user.id, user.username, user.first_name or "")
    subscribed = store.get_topics(user.id)

    if subscribed:
        await update.message.reply_text(
            "📬 I only deliver notifications here — I cannot reply to messages.\n\n"
            f"You are subscribed to <b>{len(subscribed)}</b> topic(s). "
            "Use /mysubs to review them, /topics to change them, or /help for the guide.",
            parse_mode="HTML",
        )
        return

    await update.message.reply_text(
        "👋 Let's get you set up — pick the topics you want to hear about:",
        parse_mode="HTML",
    )
    await send_interest_picker(context.bot, chat.id, user.id, config, store)
