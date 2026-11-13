import pytest
from config import (
    BotConfig,
    load_config,
    parse_admin_ids,
    parse_bool,
    parse_choice,
    parse_float,
    parse_int,
)
from core.topics import TopicRegistry, parse_topics

CONFIG_ENV_VARS = (
    "BOT_TOKEN", "ADMIN_IDS", "TELEGRAM_TOPICS", "SOURCE_CHAT_ID", "DELIVERY_MODE",
    "ATTACH_POST_CONTROLS", "BROADCAST_CONCURRENCY", "BROADCAST_DELAY", "RELAY_EDITS",
    "MAX_BACKLOG_MINUTES", "MEDIA_GROUP_WINDOW", "START_MODE", "CONTROL_TOKEN",
    "PUBLIC_BASE_URL", "AUTO_SLEEP_MINUTES", "DROP_PENDING_UPDATES", "COMMUNITY_NAME",
    "WELCOME_EXTRA", "PERSISTENCE_FILE",
)


@pytest.fixture
def clean_env(monkeypatch):
    """Start from a blank environment so a developer's .env cannot leak in."""
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_parse_admin_ids():
    assert parse_admin_ids("12345, 67890; 112233") == [12345, 67890, 112233]
    assert parse_admin_ids("") == []
    assert parse_admin_ids("12345, oops, 67890") == [12345, 67890]


def test_parse_scalars():
    assert parse_bool("TRUE") is True
    assert parse_bool("on") is True
    assert parse_bool("no") is False
    assert parse_bool("", default=True) is True
    assert parse_bool(None, default=True) is True

    assert parse_int("12", default=5) == 12
    assert parse_int("oops", default=5) == 5
    assert parse_int("0", default=8, minimum=1) == 8

    assert parse_float("1.5", default=0.5) == 1.5
    assert parse_float("nope", default=0.5) == 0.5
    assert parse_float("-1", default=0.5, minimum=0.0) == 0.5

    assert parse_choice("FORWARD", ("copy", "forward"), "copy") == "forward"
    assert parse_choice("carrier-pigeon", ("copy", "forward"), "copy") == "copy"
    assert parse_choice(None, ("copy", "forward"), "copy") == "copy"


def test_load_config_reads_environment(clean_env):
    clean_env.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    clean_env.setenv("ADMIN_IDS", "1, 2; 3")
    clean_env.setenv("TELEGRAM_TOPICS", "12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")
    clean_env.setenv("SOURCE_CHAT_ID", "-1001234567890")
    clean_env.setenv("DELIVERY_MODE", "forward")
    clean_env.setenv("AUTO_SLEEP_MINUTES", "30")
    clean_env.setenv("CONTROL_TOKEN", "s3cret")
    clean_env.setenv("PUBLIC_BASE_URL", "https://sakorl-bot.example.com/")
    clean_env.setenv("COMMUNITY_NAME", "Sakorl")

    config = load_config()

    assert config.bot_token == "123456:TEST_TOKEN"
    assert config.admin_ids == [1, 2, 3]
    assert config.is_admin(2) is True
    assert config.is_admin(99) is False
    assert config.delivery_mode == "forward"
    assert config.auto_sleep_minutes == 30
    assert config.community_name == "Sakorl"
    assert config.has_topics is True
    assert config.topics.by_thread_id(12).name == "Scholarships"
    assert config.topic_warnings == []


def test_load_config_applies_defaults(clean_env):
    clean_env.setenv("BOT_TOKEN", "123456:TEST_TOKEN")

    config = load_config()

    assert config.delivery_mode == "copy"
    assert config.start_mode == "auto"
    assert config.attach_post_controls is True
    assert config.broadcast_concurrency == 8
    assert config.relay_edits is False
    assert config.auto_sleep_minutes == 0
    assert config.has_topics is False
    assert config.source_chat_id is None
    assert config.persistence_file == "data/subscriptions.json"


def test_load_config_rejects_bad_values(clean_env):
    clean_env.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    clean_env.setenv("DELIVERY_MODE", "telepathy")
    clean_env.setenv("START_MODE", "whenever")
    clean_env.setenv("BROADCAST_CONCURRENCY", "0")
    clean_env.setenv("MEDIA_GROUP_WINDOW", "not-a-number")

    config = load_config()

    assert config.delivery_mode == "copy"
    assert config.start_mode == "auto"
    assert config.broadcast_concurrency == 8
    assert config.media_group_window == 1.5


def test_load_config_surfaces_topic_warnings(clean_env):
    clean_env.setenv("BOT_TOKEN", "123456:TEST_TOKEN")
    clean_env.setenv("TELEGRAM_TOPICS", "12|Good;oops|Bad")

    config = load_config()

    assert len(config.topics) == 1
    assert len(config.topic_warnings) == 1


def make_config(**overrides) -> BotConfig:
    topics, _ = parse_topics("12|Scholarships|Field|🎓")
    defaults = {
        "bot_token": "123456:TEST_TOKEN",
        "topics": TopicRegistry(topics=topics),
    }
    defaults.update(overrides)
    return BotConfig(**defaults)


def test_watches_chat():
    # No source configured: relay from any group the bot is in.
    assert make_config().watches_chat(-1009999999999) is True

    by_id = make_config(source_chat_id="-1001234567890")
    assert by_id.watches_chat(-1001234567890) is True
    assert by_id.watches_chat(-1009999999999) is False

    # Username targets are matched in the group handler, not here.
    assert make_config(source_chat_id="@sakorl_community").watches_chat(-1) is True


def test_control_url():
    assert make_config().control_url() is None

    plain = make_config(public_base_url="https://sakorl-bot.example.com/")
    assert plain.control_url("/wake") == "https://sakorl-bot.example.com/wake"

    secured = make_config(
        public_base_url="https://sakorl-bot.example.com",
        control_token="s3cret",
    )
    assert secured.control_url("/wake") == "https://sakorl-bot.example.com/wake?token=s3cret"
    assert secured.control_url("/status") == "https://sakorl-bot.example.com/status?token=s3cret"
