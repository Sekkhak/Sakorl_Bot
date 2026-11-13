import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from telegram import Chat, Update
from telegram.ext import ContextTypes
from config import BotConfig
from core.storage import SubscriptionStore
from core.topics import TopicRegistry, parse_topics
from handlers import group as group_module
from handlers.group import handle_topic_message
from tests.fakes import FakeBot, StubController

SOURCE_CHAT_ID = -1001234567890
SCHOLARSHIPS = 12
HACKATHONS = 15


@pytest.fixture(autouse=True)
def clear_relay_cache():
    """The duplicate guard is module level; keep tests independent."""
    group_module._relayed.clear()
    yield
    group_module._relayed.clear()


@pytest.fixture
def test_config():
    topics, _ = parse_topics("12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")
    return BotConfig(
        bot_token="123456:TEST_TOKEN",
        source_chat_id=str(SOURCE_CHAT_ID),
        topics=TopicRegistry(topics=topics),
        broadcast_delay=0.0,
    )


@pytest.fixture
def test_store(tmp_path):
    store = SubscriptionStore(persistence_file=os.path.join(str(tmp_path), "subs.json"))
    store.upsert_user(111, "sokha", "Sokha")
    store.set_topics(111, [SCHOLARSHIPS])
    store.upsert_user(222, "dara", "Dara")
    store.set_topics(222, [HACKATHONS])
    return store


@pytest.fixture
def mock_context(test_config, test_store):
    context = MagicMock(spec=ContextTypes.DEFAULT_TYPE)
    context.bot = FakeBot()
    context.bot_data = {
        "config": test_config,
        "store": test_store,
        "controller": StubController(),
        "media_groups": MagicMock(),
    }
    return context


def group_update(
    message_id: int = 42,
    thread_id: int = SCHOLARSHIPS,
    chat_id: int = SOURCE_CHAT_ID,
    is_topic_message: bool = True,
    media_group_id=None,
    age_minutes: int = 0,
    sender_id: int = 999,
    chat_type: str = Chat.SUPERGROUP,
) -> Update:
    update = MagicMock(spec=Update)
    update.effective_chat = Chat(id=chat_id, type=chat_type, title="Sakorl Community")
    update.effective_message = SimpleNamespace(
        message_id=message_id,
        is_topic_message=is_topic_message,
        message_thread_id=thread_id,
        media_group_id=media_group_id,
        from_user=SimpleNamespace(id=sender_id),
        date=datetime.now(timezone.utc) - timedelta(minutes=age_minutes),
        edit_date=None,
    )
    update.edited_message = None
    return update


@pytest.mark.asyncio
async def test_post_is_relayed_to_its_topic_newsletter_list(mock_context, test_store):
    await handle_topic_message(group_update(thread_id=SCHOLARSHIPS), mock_context)

    bot = mock_context.bot
    assert [call["chat_id"] for call in bot.copied] == [111]
    assert bot.copied[0]["message_id"] == 42

    controller = mock_context.bot_data["controller"]
    assert controller.touches == 1
    assert len(controller.results) == 1
    assert controller.results[0].topic_name == "Scholarships"
    assert controller.results[0].delivered == 1


@pytest.mark.asyncio
async def test_each_topic_reaches_only_its_own_subscribers(mock_context):
    await handle_topic_message(group_update(message_id=50, thread_id=HACKATHONS), mock_context)

    assert [call["chat_id"] for call in mock_context.bot.copied] == [222]


@pytest.mark.asyncio
async def test_unlisted_topic_is_ignored(mock_context):
    await handle_topic_message(group_update(thread_id=99), mock_context)

    assert mock_context.bot.copied == []
    assert mock_context.bot_data["controller"].results == []


@pytest.mark.asyncio
async def test_general_topic_is_ignored_when_not_configured(mock_context):
    # A plain (non-forum) message maps to thread 0, which is not in the list.
    await handle_topic_message(group_update(is_topic_message=False), mock_context)

    assert mock_context.bot.copied == []


@pytest.mark.asyncio
async def test_general_topic_is_relayed_when_configured(mock_context, test_store):
    topics, _ = parse_topics("0|Announcements|Field|📣")
    mock_context.bot_data["config"].topics = TopicRegistry(topics=topics)
    test_store.set_topics(111, [0])

    await handle_topic_message(group_update(is_topic_message=False), mock_context)

    assert [call["chat_id"] for call in mock_context.bot.copied] == [111]


@pytest.mark.asyncio
async def test_messages_from_other_chats_are_ignored(mock_context):
    await handle_topic_message(group_update(chat_id=-1009999999999), mock_context)

    assert mock_context.bot.copied == []
    assert mock_context.bot_data["controller"].touches == 0


@pytest.mark.asyncio
async def test_any_group_is_relayed_when_no_source_is_configured(mock_context):
    mock_context.bot_data["config"].source_chat_id = None

    await handle_topic_message(group_update(chat_id=-1009999999999), mock_context)

    assert [call["chat_id"] for call in mock_context.bot.copied] == [111]


@pytest.mark.asyncio
async def test_source_chat_can_be_matched_by_username(mock_context):
    mock_context.bot_data["config"].source_chat_id = "@sakorl_community"
    update = group_update()
    update.effective_chat = Chat(
        id=SOURCE_CHAT_ID, type=Chat.SUPERGROUP, username="sakorl_community"
    )

    await handle_topic_message(update, mock_context)

    assert [call["chat_id"] for call in mock_context.bot.copied] == [111]


@pytest.mark.asyncio
async def test_private_chats_are_not_relayed(mock_context):
    await handle_topic_message(group_update(chat_type=Chat.PRIVATE), mock_context)

    assert mock_context.bot.copied == []


@pytest.mark.asyncio
async def test_the_bots_own_posts_are_not_relayed(mock_context):
    await handle_topic_message(group_update(sender_id=mock_context.bot.id), mock_context)

    assert mock_context.bot.copied == []


@pytest.mark.asyncio
async def test_stale_backlog_is_skipped(mock_context):
    mock_context.bot_data["config"].max_backlog_minutes = 60

    await handle_topic_message(group_update(age_minutes=120), mock_context)
    assert mock_context.bot.copied == []

    await handle_topic_message(group_update(message_id=43, age_minutes=5), mock_context)
    assert len(mock_context.bot.copied) == 1


@pytest.mark.asyncio
async def test_duplicate_updates_are_relayed_once(mock_context):
    await handle_topic_message(group_update(message_id=42), mock_context)
    await handle_topic_message(group_update(message_id=42), mock_context)

    assert len(mock_context.bot.copied) == 1


@pytest.mark.asyncio
async def test_album_items_are_buffered_instead_of_relayed(mock_context):
    collector = mock_context.bot_data["media_groups"]

    await handle_topic_message(group_update(message_id=42, media_group_id="g1"), mock_context)
    await handle_topic_message(group_update(message_id=43, media_group_id="g1"), mock_context)

    assert mock_context.bot.copied == []
    assert collector.add.call_count == 2
    first_call_args = collector.add.call_args_list[0].args
    assert first_call_args[0] == "g1"
    assert first_call_args[1].name == "Scholarships"
