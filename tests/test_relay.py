import asyncio
import os
from types import SimpleNamespace
import pytest
from telegram.error import BadRequest, Forbidden, RetryAfter
from config import BotConfig
from core.relay import (
    STATUS_BLOCKED,
    STATUS_DELIVERED,
    STATUS_FAILED,
    MediaGroupCollector,
    RelayResult,
    RelayStats,
    deliver_to_subscriber,
    relay_post,
)
from core.storage import SubscriptionStore
from core.topics import TopicRegistry, parse_topics
from tests.fakes import FakeBot

SOURCE_CHAT_ID = -1001234567890
SCHOLARSHIPS = 12
HACKATHONS = 15


def make_config(**overrides) -> BotConfig:
    topics, _ = parse_topics("12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")
    defaults = {
        "bot_token": "123456:TEST_TOKEN",
        "topics": TopicRegistry(topics=topics),
        "broadcast_delay": 0.0,
        "source_chat_id": str(SOURCE_CHAT_ID),
    }
    defaults.update(overrides)
    return BotConfig(**defaults)


def make_store(tmp_path, subscriptions) -> SubscriptionStore:
    """Build a store pre-populated with {user_id: [thread_ids]}."""
    store = SubscriptionStore(persistence_file=os.path.join(str(tmp_path), "subs.json"))
    for user_id, thread_ids in subscriptions.items():
        store.upsert_user(user_id, f"user{user_id}", "User")
        store.set_topics(user_id, thread_ids)
    return store


# ----------------------------------------------------------------------
# Single-recipient delivery
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_deliver_copies_message_by_default(tmp_path):
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot()

    status = await deliver_to_subscriber(bot, store, 111, SOURCE_CHAT_ID, [42])

    assert status == STATUS_DELIVERED
    assert bot.copied == [{
        "chat_id": 111,
        "from_chat_id": SOURCE_CHAT_ID,
        "message_id": 42,
        "reply_markup": None,
    }]
    assert bot.forwarded == []


@pytest.mark.asyncio
async def test_deliver_forwards_in_forward_mode(tmp_path):
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot()

    status = await deliver_to_subscriber(
        bot, store, 111, SOURCE_CHAT_ID, [42], delivery_mode="forward"
    )

    assert status == STATUS_DELIVERED
    assert bot.forwarded[0]["message_id"] == 42
    assert bot.copied == []


@pytest.mark.asyncio
async def test_deliver_flags_user_who_blocked_the_bot(tmp_path):
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot(errors={111: Forbidden("Forbidden: bot was blocked by the user")})

    status = await deliver_to_subscriber(bot, store, 111, SOURCE_CHAT_ID, [42])

    assert status == STATUS_BLOCKED
    assert store.get(111).blocked is True
    # A flagged user is skipped by later broadcasts.
    assert store.newsletter_list(SCHOLARSHIPS) == []


@pytest.mark.asyncio
async def test_deliver_flags_permanently_unreachable_user(tmp_path):
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot(errors={111: BadRequest("Chat not found")})

    status = await deliver_to_subscriber(bot, store, 111, SOURCE_CHAT_ID, [42])

    assert status == STATUS_BLOCKED
    assert store.get(111).blocked is True


@pytest.mark.asyncio
async def test_deliver_reports_failure_without_flagging(tmp_path):
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot(errors={111: BadRequest("Message can't be copied")})

    status = await deliver_to_subscriber(bot, store, 111, SOURCE_CHAT_ID, [42])

    assert status == STATUS_FAILED
    assert store.get(111).blocked is False


@pytest.mark.asyncio
async def test_deliver_retries_after_flood_control(tmp_path):
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot(errors={111: RetryAfter(0)}, transient=[111])

    status = await deliver_to_subscriber(bot, store, 111, SOURCE_CHAT_ID, [42])

    assert status == STATUS_DELIVERED
    assert bot.attempts[111] == 2


# ----------------------------------------------------------------------
# Newsletter List fan-out
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_relay_post_fans_out_to_the_right_newsletter_list(tmp_path):
    config = make_config()
    store = make_store(tmp_path, {
        111: [SCHOLARSHIPS],
        222: [SCHOLARSHIPS, HACKATHONS],
        333: [HACKATHONS],       # different topic
        444: [],                 # contacted the bot but subscribed to nothing
    })
    bot = FakeBot()
    topic = config.topics.by_thread_id(SCHOLARSHIPS)

    result = await relay_post(bot, config, store, topic, SOURCE_CHAT_ID, [42])

    assert result.recipients == 2
    assert result.delivered == 2
    assert result.failed == 0
    assert result.blocked == 0
    assert sorted(call["chat_id"] for call in bot.copied) == [111, 222]
    assert result.post_link == "https://t.me/c/1234567890/12/42"
    assert store.get(111).delivered_count == 1
    assert store.get(333).delivered_count == 0


@pytest.mark.asyncio
async def test_relay_post_attaches_controls(tmp_path):
    config = make_config(attach_post_controls=True)
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot()
    topic = config.topics.by_thread_id(SCHOLARSHIPS)

    await relay_post(bot, config, store, topic, SOURCE_CHAT_ID, [42])

    markup = bot.copied[0]["reply_markup"]
    assert markup is not None
    flattened = [button for row in markup.inline_keyboard for button in row]
    assert any(button.url == "https://t.me/c/1234567890/12/42" for button in flattened)
    assert any((button.callback_data or "") == "sub:off:12" for button in flattened)


@pytest.mark.asyncio
async def test_relay_post_without_controls(tmp_path):
    config = make_config(attach_post_controls=False)
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot()
    topic = config.topics.by_thread_id(SCHOLARSHIPS)

    await relay_post(bot, config, store, topic, SOURCE_CHAT_ID, [42])

    assert bot.copied[0]["reply_markup"] is None


@pytest.mark.asyncio
async def test_relay_post_with_empty_newsletter_list(tmp_path):
    config = make_config()
    store = make_store(tmp_path, {})
    bot = FakeBot()
    topic = config.topics.by_thread_id(SCHOLARSHIPS)

    result = await relay_post(bot, config, store, topic, SOURCE_CHAT_ID, [42])

    assert result.recipients == 0
    assert result.delivered == 0
    assert bot.copied == []
    assert result.post_link is None


@pytest.mark.asyncio
async def test_relay_post_counts_blocked_recipients(tmp_path):
    config = make_config()
    store = make_store(tmp_path, {111: [SCHOLARSHIPS], 222: [SCHOLARSHIPS]})
    bot = FakeBot(errors={222: Forbidden("Forbidden: bot was blocked by the user")})
    topic = config.topics.by_thread_id(SCHOLARSHIPS)

    result = await relay_post(bot, config, store, topic, SOURCE_CHAT_ID, [42])

    assert result.recipients == 2
    assert result.delivered == 1
    assert result.blocked == 1
    assert store.get(222).blocked is True


@pytest.mark.asyncio
async def test_relay_album_is_delivered_as_a_group(tmp_path):
    config = make_config()
    store = make_store(tmp_path, {111: [SCHOLARSHIPS]})
    bot = FakeBot()
    topic = config.topics.by_thread_id(SCHOLARSHIPS)

    result = await relay_post(bot, config, store, topic, SOURCE_CHAT_ID, [42, 43, 44])

    assert result.message_count == 3
    assert result.delivered == 1
    assert bot.copied == []
    assert bot.copied_groups == [{
        "chat_id": 111,
        "from_chat_id": SOURCE_CHAT_ID,
        "message_ids": [42, 43, 44],
    }]
    # The link points at the first item of the album.
    assert result.post_link.endswith("/12/42")


# ----------------------------------------------------------------------
# Album buffering
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_media_group_collector_batches_in_message_order():
    topics, _ = parse_topics("12|Scholarships|Field|🎓")
    topic = topics[0]
    chat = SimpleNamespace(id=SOURCE_CHAT_ID, username=None)
    flushed = []

    async def flush(flushed_topic, flushed_chat, message_ids):
        flushed.append((flushed_topic.thread_id, flushed_chat.id, list(message_ids)))

    collector = MediaGroupCollector(window=0.05, flush_callback=flush)
    collector.add("group-1", topic, chat, SimpleNamespace(message_id=44))
    collector.add("group-1", topic, chat, SimpleNamespace(message_id=42))
    collector.add("group-1", topic, chat, SimpleNamespace(message_id=43))

    assert flushed == []  # still buffering
    await asyncio.sleep(0.2)

    assert flushed == [(12, SOURCE_CHAT_ID, [42, 43, 44])]


@pytest.mark.asyncio
async def test_media_group_collector_keeps_groups_separate():
    topics, _ = parse_topics("12|Scholarships|Field|🎓")
    topic = topics[0]
    chat = SimpleNamespace(id=SOURCE_CHAT_ID, username=None)
    flushed = []

    async def flush(_topic, _chat, message_ids):
        flushed.append(list(message_ids))

    collector = MediaGroupCollector(window=0.05, flush_callback=flush)
    collector.add("group-1", topic, chat, SimpleNamespace(message_id=1))
    collector.add("group-2", topic, chat, SimpleNamespace(message_id=9))
    await asyncio.sleep(0.2)

    assert sorted(flushed) == [[1], [9]]


@pytest.mark.asyncio
async def test_media_group_collector_cancel_all():
    topics, _ = parse_topics("12|Scholarships|Field|🎓")
    chat = SimpleNamespace(id=SOURCE_CHAT_ID, username=None)
    flushed = []

    async def flush(_topic, _chat, message_ids):
        flushed.append(list(message_ids))

    collector = MediaGroupCollector(window=0.05, flush_callback=flush)
    collector.add("group-1", topics[0], chat, SimpleNamespace(message_id=1))
    collector.cancel_all()
    await asyncio.sleep(0.2)

    assert flushed == []


# ----------------------------------------------------------------------
# Session statistics
# ----------------------------------------------------------------------
def test_relay_stats_accumulates_and_trims_history():
    stats = RelayStats()
    for index in range(25):
        stats.record(RelayResult(
            topic_name=f"Topic {index}",
            thread_id=index,
            recipients=3,
            delivered=2,
            blocked=1,
        ))

    assert stats.relayed_posts == 25
    assert stats.delivered_messages == 50
    assert stats.blocked_users == 25
    assert stats.last_topic == "Topic 24"
    assert len(stats.history) == 20
