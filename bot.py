import asyncio
import logging
import signal
import sys
from telegram import BotCommand, BotCommandScopeAllPrivateChats, Update
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    AIORateLimiter,
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from config import BotConfig, load_config
from core.control_api import ControlApiServer
from core.lifecycle import BotController
from core.relay import MediaGroupCollector
from core.storage import SubscriptionStore
from handlers.callbacks import handle_callback_query
from handlers.commands import (
    fallback_private_message,
    help_command,
    id_command,
    mysubs_command,
    sleep_command,
    start_command,
    stats_command,
    stop_command,
    topics_command,
)
from handlers.group import handle_topic_message, make_album_flusher

# Configure structured logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("SakorlNotificationBot")

# Commands advertised in the Telegram "menu" button for private chats.
PRIVATE_COMMANDS = [
    BotCommand("start", "Welcome message and interest picker"),
    BotCommand("topics", "Choose or change your interests"),
    BotCommand("mysubs", "Show my notification list"),
    BotCommand("stop", "Unsubscribe from everything"),
    BotCommand("help", "How this bot works"),
]


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log errors caused by updates and keep the user informed in private chats."""
    logger.error("Exception while handling an update: %s", context.error, exc_info=context.error)

    if isinstance(update, Update) and update.effective_chat and update.effective_chat.type == "private":
        try:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="⚠️ <i>Something went wrong on my side. Please try again in a moment.</i>",
                parse_mode="HTML",
            )
        except Exception:
            pass


def create_bot_application(config: BotConfig) -> Application:
    """Build and configure the Telegram application instance."""
    # AIORateLimiter keeps the newsletter fan-out inside Telegram's API limits.
    rate_limiter = AIORateLimiter(
        overall_max_rate=30,
        overall_time_period=1.0,
        group_max_rate=20,
        group_time_period=60.0,
        max_retries=3,
    )

    app = (
        ApplicationBuilder()
        .token(config.bot_token)
        .rate_limiter(rate_limiter)
        .build()
    )

    # Subscriber-facing commands (private chat)
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("topics", topics_command))
    app.add_handler(CommandHandler("interests", topics_command))
    app.add_handler(CommandHandler("mysubs", mysubs_command))
    app.add_handler(CommandHandler("subscriptions", mysubs_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CommandHandler("unsubscribe", stop_command))
    app.add_handler(CommandHandler("help", help_command))

    # Utility and administrative commands
    app.add_handler(CommandHandler("id", id_command))
    app.add_handler(CommandHandler("chatid", id_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("sleep", sleep_command))

    # Interest picker and post controls
    app.add_handler(CallbackQueryHandler(handle_callback_query))

    # Supergroup topic listener: new posts only, no commands, no service messages
    group_filter = (
        filters.ChatType.GROUPS
        & (~filters.COMMAND)
        & (~filters.StatusUpdate.ALL)
    )
    app.add_handler(
        MessageHandler(filters.UpdateType.MESSAGE & group_filter, handle_topic_message)
    )
    if config.relay_edits:
        app.add_handler(
            MessageHandler(filters.UpdateType.EDITED_MESSAGE & group_filter, handle_topic_message)
        )

    # Anything else sent privately gets a nudge towards the picker
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & (~filters.COMMAND),
            fallback_private_message,
        )
    )

    app.add_error_handler(error_handler)
    return app


async def publish_command_menu(app: Application) -> None:
    """Register the command menu so subscribers can discover the commands."""
    try:
        await app.bot.set_my_commands(
            PRIVATE_COMMANDS, scope=BotCommandScopeAllPrivateChats()
        )
    except Exception as e:
        logger.warning("Could not publish the command menu: %s", e)


def install_signal_handlers(controller: BotController) -> None:
    """Request a clean shutdown on SIGINT/SIGTERM where the platform allows it."""
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, controller.request_shutdown)
        except (NotImplementedError, RuntimeError):
            # Windows and some embedded loops do not support this.
            logger.debug("Signal handler for %s is not available on this platform.", sig_name)


async def run_bot(config: BotConfig) -> None:
    """Wire everything together and run until shutdown is requested."""
    store = SubscriptionStore(
        persistence_file=config.persistence_file,
        mongodb_uri=config.mongodb_uri,
        db_name=config.mongodb_db_name,
    )
    application = create_bot_application(config)
    controller = BotController(application, config, store)
    collector = MediaGroupCollector(
        window=config.media_group_window,
        flush_callback=make_album_flusher(application, config, store, controller),
    )

    application.bot_data.update({
        "config": config,
        "store": store,
        "controller": controller,
        "media_groups": collector,
    })

    try:
        await application.initialize()
    except InvalidToken:
        logger.error(
            "CRITICAL: Telegram rejected BOT_TOKEN. Check the value in your .env "
            "against the token @BotFather issued."
        )
        return
    except TelegramError as e:
        logger.error(
            "CRITICAL: Could not reach Telegram (%s). Check this host's network "
            "access and try again.", e
        )
        return

    logger.info("Connected as @%s", application.bot.username)
    await publish_command_menu(application)

    # The control API is what administrators open to start a bot session.
    control_api = ControlApiServer(controller, config, asyncio.get_running_loop())
    control_api.start()

    install_signal_handlers(controller)

    try:
        if config.start_mode == "auto":
            await controller.start_polling(actor="startup")
        else:
            logger.info(
                "START_MODE=manual: waiting for an administrator to open %s",
                config.control_url("/wake") or "/wake on the control API",
            )

        await controller.serve_forever()

    finally:
        logger.info("Shutting down...")
        collector.cancel_all()
        control_api.shutdown()
        await controller.shutdown()
        logger.info("Shutdown complete.")


def log_configuration_report(config: BotConfig) -> None:
    """Summarise the loaded configuration and flag anything likely to be wrong."""
    for warning in config.topic_warnings:
        logger.warning("Topic list: %s", warning)

    if not config.has_topics:
        logger.error(
            "CRITICAL: TELEGRAM_TOPICS is empty! The bot has nothing to offer "
            "subscribers.\nExample: TELEGRAM_TOPICS=12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻"
        )
    else:
        logger.info("Telegram Topic List loaded with %d topic(s):", len(config.topics))
        for topic in config.topics:
            logger.info(
                "  • thread %-5s %-28s category=%-14s key=%s",
                topic.thread_id, topic.name, topic.category, topic.key
            )

    if not config.admin_ids:
        logger.warning(
            "WARNING: No ADMIN_IDS configured in .env! "
            "/stats and /sleep will be unavailable to everyone."
        )
    else:
        logger.info("Configured %d administrator ID(s): %s", len(config.admin_ids), config.admin_ids)

    if not config.source_chat_id:
        logger.warning(
            "WARNING: SOURCE_CHAT_ID is not set. The bot will relay posts from "
            "ANY group it has been added to. Set it to your supergroup id "
            "(e.g. -1001234567890) to lock this down."
        )
    else:
        logger.info("Watching source supergroup: %s", config.source_chat_id)

    logger.info(
        "Delivery mode: %s | post controls: %s | concurrency: %d | start mode: %s",
        config.delivery_mode,
        "on" if config.attach_post_controls else "off",
        config.broadcast_concurrency,
        config.start_mode,
    )

    if config.auto_sleep_minutes:
        logger.info("Auto-sleep after %d idle minute(s).", config.auto_sleep_minutes)


def main() -> None:
    """Main execution entry point."""
    logger.info("Initializing Sakorl Telegram Notification Bot...")
    config = load_config()

    if not config.bot_token:
        logger.error(
            "CRITICAL: BOT_TOKEN is missing! Please configure BOT_TOKEN in your .env file.\n"
            "Example: BOT_TOKEN=123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ"
        )
        sys.exit(1)

    log_configuration_report(config)

    try:
        asyncio.run(run_bot(config))
    except KeyboardInterrupt:
        logger.info("Interrupted by user.")


if __name__ == "__main__":
    main()
