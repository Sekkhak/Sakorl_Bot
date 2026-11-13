import os
from unittest.mock import AsyncMock, MagicMock
import pytest
from telegram import (
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from telegram.ext import ContextTypes
from config import BotConfig
from core.storage import SubscriptionStore
from core.topics import TopicRegistry, parse_topics
from handlers.callbacks import handle_callback_query
from handlers.commands import (
    fallback_private_message,
    help_command,
    id_command,
    mysubs_command,
    start_command,
    stats_command,
    stop_command,
    topics_command,
)
from tests.fakes import StubController

SUBSCRIBER_ID = 555
ADMIN_ID = 12345
SCHOLARSHIPS = 12
HACKATHONS = 15


@pytest.fixture
def test_config():
    topics, _ = parse_topics("12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")
    return BotConfig(
        bot_token="123456:TEST_TOKEN",
        admin_ids=[ADMIN_ID],
        source_chat_id="-1001234567890",
        topics=TopicRegistry(topics=topics),
        community_name="Sakorl",
        public_base_url="https://sakorl-bot.example.com",
        control_token="s3cret",
    )


@pytest.fixture
def test_store(tmp_path):
    return SubscriptionStore(persistence_file=os.path.join(str(tmp_path), "subs.json"))


@pytest.fixture
def mock_context(test_config, test_store):
    context = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
    context.bot_data = {
        "config": test_config,
        "store": test_store,
        "controller": StubController(),
        "media_groups": MagicMock(),
    }
    context.bot = AsyncMock()
    context.bot.username = "sakorl_test_bot"
    context.args = []
    return context


def private_update(user_id: int = SUBSCRIBER_ID, first_name: str = "Sokha") -> Update:
    update = MagicMock(spec=Update)
    update.effective_user = User(
        id=user_id, first_name=first_name, is_bot=False, username="sokha"
    )
    update.effective_chat = Chat(id=user_id, type="private")
    message = AsyncMock(spec=Message)
    update.message = message
    update.effective_message = message
    update.callback_query = None
    return update


def callback_update(data: str, user_id: int = SUBSCRIBER_ID) -> Update:
    update = MagicMock(spec=Update)
    update.effective_user = User(id=user_id, first_name="Sokha", is_bot=False, username="sokha")
    update.effective_chat = Chat(id=user_id, type="private")

    query = AsyncMock(spec=CallbackQuery)
    query.data = data
    query.message = AsyncMock(spec=Message)
    query.message.reply_markup = None
    update.callback_query = query
    return update


def reply_text_of(mock_reply) -> str:
    """Read the text passed to reply_text, positionally or by keyword."""
    args, kwargs = mock_reply.call_args
    return args[0] if args else kwargs.get("text", "")


# ----------------------------------------------------------------------
# /start and the welcome message
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_start_sends_welcome_and_interest_picker(mock_context, test_store):
    update = private_update()

    await start_command(update, mock_context)

    welcome = reply_text_of(update.message.reply_text)
    assert "Welcome" in welcome
    assert "Sokha" in welcome
    assert "Sakorl" in welcome

    # The picker is sent as a separate message with the topic keyboard.
    mock_context.bot.send_message.assert_called_once()
    picker_kwargs = mock_context.bot.send_message.call_args.kwargs
    assert "What are you interested in?" in picker_kwargs["text"]
    assert picker_kwargs["reply_markup"] is not None

    # The user is now a known, reachable subscriber record.
    assert test_store.get(SUBSCRIBER_ID) is not None
    assert test_store.get_topics(SUBSCRIBER_ID) == []


@pytest.mark.asyncio
async def test_start_deep_link_subscribes_to_one_topic(mock_context, test_store):
    update = private_update()
    mock_context.args = ["sub_scholarships"]

    await start_command(update, mock_context)

    assert test_store.get_topics(SUBSCRIBER_ID) == [SCHOLARSHIPS]
    # The welcome message is followed by a confirmation for the linked topic.
    assert update.message.reply_text.call_count == 2
    assert "Scholarships" in reply_text_of(update.message.reply_text)


@pytest.mark.asyncio
async def test_start_deep_link_subscribes_to_everything(mock_context, test_store):
    update = private_update()
    mock_context.args = ["sub_all"]

    await start_command(update, mock_context)

    assert test_store.get_topics(SUBSCRIBER_ID) == [SCHOLARSHIPS, HACKATHONS]


@pytest.mark.asyncio
async def test_start_ignores_unknown_deep_link(mock_context, test_store):
    update = private_update()
    mock_context.args = ["sub_does_not_exist"]

    await start_command(update, mock_context)

    assert test_store.get_topics(SUBSCRIBER_ID) == []
    mock_context.bot.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_start_in_a_group_points_to_the_private_chat(mock_context, test_store):
    update = private_update()
    update.effective_chat = Chat(id=-1001234567890, type="supergroup", title="Sakorl")

    await start_command(update, mock_context)

    assert "https://t.me/sakorl_test_bot?start=subscribe" in reply_text_of(update.message.reply_text)
    # No subscriber record is created from a group message.
    assert test_store.get(SUBSCRIBER_ID) is None


@pytest.mark.asyncio
async def test_start_without_configured_topics(mock_context, test_store):
    mock_context.bot_data["config"].topics = TopicRegistry(topics=[])
    update = private_update()

    await start_command(update, mock_context)

    assert "Nothing to subscribe to yet" in mock_context.bot.send_message.call_args.kwargs["text"]


# ----------------------------------------------------------------------
# Subscription commands
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_topics_command_opens_the_picker(mock_context, test_store):
    update = private_update()

    await topics_command(update, mock_context)

    mock_context.bot.send_message.assert_called_once()
    assert test_store.get(SUBSCRIBER_ID) is not None


@pytest.mark.asyncio
async def test_mysubs_lists_current_subscriptions(mock_context, test_store):
    test_store.upsert_user(SUBSCRIBER_ID, "sokha", "Sokha")
    test_store.set_topics(SUBSCRIBER_ID, [HACKATHONS])
    update = private_update()

    await mysubs_command(update, mock_context)

    text = reply_text_of(update.message.reply_text)
    assert "Hackathons" in text
    assert "Scholarships" not in text


@pytest.mark.asyncio
async def test_mysubs_when_nothing_is_selected(mock_context, test_store):
    update = private_update()

    await mysubs_command(update, mock_context)

    assert "not subscribed to any topic" in reply_text_of(update.message.reply_text)


@pytest.mark.asyncio
async def test_stop_clears_every_subscription(mock_context, test_store):
    test_store.upsert_user(SUBSCRIBER_ID, "sokha", "Sokha")
    test_store.set_topics(SUBSCRIBER_ID, [SCHOLARSHIPS, HACKATHONS])
    update = private_update()

    await stop_command(update, mock_context)

    assert test_store.get_topics(SUBSCRIBER_ID) == []
    assert "removed from every notification list" in reply_text_of(update.message.reply_text)


@pytest.mark.asyncio
async def test_help_lists_the_configured_topics(mock_context):
    update = private_update()

    await help_command(update, mock_context)

    text = reply_text_of(update.message.reply_text)
    assert "Scholarships" in text
    assert "Hackathons" in text
    assert "/topics" in text


@pytest.mark.asyncio
async def test_fallback_offers_the_picker_to_a_new_user(mock_context, test_store):
    update = private_update()

    await fallback_private_message(update, mock_context)

    assert "pick the topics" in reply_text_of(update.message.reply_text)
    mock_context.bot.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_fallback_nudges_an_existing_subscriber(mock_context, test_store):
    test_store.upsert_user(SUBSCRIBER_ID, "sokha", "Sokha")
    test_store.set_topics(SUBSCRIBER_ID, [SCHOLARSHIPS])
    update = private_update()

    await fallback_private_message(update, mock_context)

    assert "/mysubs" in reply_text_of(update.message.reply_text)
    mock_context.bot.send_message.assert_not_called()


# ----------------------------------------------------------------------
# Utility and admin commands
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_id_command_reports_the_topic_thread_id(mock_context):
    update = private_update()
    update.effective_chat = Chat(id=-1001234567890, type="supergroup", title="Sakorl Community")
    message = update.effective_message
    message.is_topic_message = True
    message.message_thread_id = 15
    message.reply_to_message = None

    await id_command(update, mock_context)

    text = reply_text_of(message.reply_text)
    assert "-1001234567890" in text
    assert "Topic Thread ID" in text
    assert "15|Topic Name|Field|📌" in text


@pytest.mark.asyncio
async def test_stats_is_restricted_to_admins(mock_context, test_store):
    update = private_update(user_id=SUBSCRIBER_ID)

    await stats_command(update, mock_context)

    update.effective_message.reply_text.assert_not_called()


@pytest.mark.asyncio
async def test_stats_reports_newsletter_sizes(mock_context, test_store):
    test_store.upsert_user(111, "a", "A")
    test_store.set_topics(111, [SCHOLARSHIPS])
    test_store.upsert_user(222, "b", "B")
    test_store.set_topics(222, [SCHOLARSHIPS, HACKATHONS])

    update = private_update(user_id=ADMIN_ID, first_name="Admin")

    await stats_command(update, mock_context)

    text = reply_text_of(update.effective_message.reply_text)
    assert "Newsletter Statistics" in text
    assert "Scholarships" in text
    assert "https://sakorl-bot.example.com/wake?token=s3cret" in text


# ----------------------------------------------------------------------
# Interest picker callbacks
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_callback_toggles_a_topic_on_and_off(mock_context, test_store):
    update = callback_update("sub:tog:12")

    await handle_callback_query(update, mock_context)
    assert test_store.get_topics(SUBSCRIBER_ID) == [SCHOLARSHIPS]
    update.callback_query.answer.assert_called_once()
    update.callback_query.edit_message_text.assert_called_once()

    update_again = callback_update("sub:tog:12")
    await handle_callback_query(update_again, mock_context)
    assert test_store.get_topics(SUBSCRIBER_ID) == []


@pytest.mark.asyncio
async def test_callback_select_and_clear_all(mock_context, test_store):
    await handle_callback_query(callback_update("sub:all"), mock_context)
    assert test_store.get_topics(SUBSCRIBER_ID) == [SCHOLARSHIPS, HACKATHONS]

    await handle_callback_query(callback_update("sub:none"), mock_context)
    assert test_store.get_topics(SUBSCRIBER_ID) == []


@pytest.mark.asyncio
async def test_callback_done_confirms_the_selection(mock_context, test_store):
    test_store.upsert_user(SUBSCRIBER_ID, "sokha", "Sokha")
    test_store.set_topics(SUBSCRIBER_ID, [SCHOLARSHIPS])
    update = callback_update("sub:done")

    await handle_callback_query(update, mock_context)

    args, kwargs = update.callback_query.edit_message_text.call_args
    text = args[0] if args else kwargs.get("text", "")
    assert "All set" in text
    assert "Scholarships" in text


@pytest.mark.asyncio
async def test_callback_unknown_topic_is_reported(mock_context, test_store):
    update = callback_update("sub:tog:999")

    await handle_callback_query(update, mock_context)

    update.callback_query.answer.assert_called_once()
    assert update.callback_query.answer.call_args.kwargs.get("show_alert") is True
    update.callback_query.edit_message_text.assert_not_called()


@pytest.mark.asyncio
async def test_callback_noop_does_not_create_a_record(mock_context, test_store):
    update = callback_update("sub:noop")

    await handle_callback_query(update, mock_context)

    update.callback_query.answer.assert_called_once()
    assert test_store.get(SUBSCRIBER_ID) is None


# ----------------------------------------------------------------------
# Unsubscribing from a delivered post
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_callback_unsubscribe_from_a_relayed_post(mock_context, test_store):
    test_store.upsert_user(SUBSCRIBER_ID, "sokha", "Sokha")
    test_store.set_topics(SUBSCRIBER_ID, [SCHOLARSHIPS, HACKATHONS])

    update = callback_update("sub:off:12")
    update.callback_query.message.reply_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔗 Open in group", url="https://t.me/c/1234567890/12/42")],
        [InlineKeyboardButton("🔕 Unsubscribe from Scholarships", callback_data="sub:off:12")],
    ])

    await handle_callback_query(update, mock_context)

    assert test_store.get_topics(SUBSCRIBER_ID) == [HACKATHONS]

    # The unsubscribe button is removed, the link back to the group survives.
    new_markup = update.callback_query.edit_message_reply_markup.call_args.kwargs["reply_markup"]
    remaining = [b for row in new_markup.inline_keyboard for b in row]
    assert len(remaining) == 1
    assert remaining[0].url == "https://t.me/c/1234567890/12/42"

    confirmation = mock_context.bot.send_message.call_args.kwargs["text"]
    assert "Scholarships" in confirmation


@pytest.mark.asyncio
async def test_callback_unsubscribe_when_already_removed(mock_context, test_store):
    test_store.upsert_user(SUBSCRIBER_ID, "sokha", "Sokha")
    update = callback_update("sub:off:12")

    await handle_callback_query(update, mock_context)

    assert update.callback_query.answer.call_args.kwargs.get("show_alert") is True
    mock_context.bot.send_message.assert_not_called()
