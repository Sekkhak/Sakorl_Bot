import os
from typing import List, Optional
from pydantic import BaseModel, Field
from dotenv import load_dotenv
from core.topics import Topic, TopicRegistry, parse_topics

# Load environment variables from .env file
load_dotenv()

DELIVERY_MODES = ("copy", "forward")
START_MODES = ("auto", "manual")


class BotConfig(BaseModel):
    bot_token: str
    admin_ids: List[int] = Field(default_factory=list)

    # Source supergroup that owns the Telegram Topic List
    source_chat_id: Optional[str] = None
    topics: TopicRegistry = Field(default_factory=TopicRegistry)
    topic_warnings: List[str] = Field(default_factory=list)

    # Newsletter delivery behaviour
    delivery_mode: str = "copy"
    attach_post_controls: bool = True
    broadcast_concurrency: int = 8
    broadcast_delay: float = 0.05
    relay_edits: bool = False
    max_backlog_minutes: int = 0
    media_group_window: float = 1.5

    # Server lifecycle (the host need not run 24/7)
    start_mode: str = "auto"
    control_token: str = ""
    public_base_url: str = ""
    auto_sleep_minutes: int = 0
    drop_pending_updates: bool = False

    # Presentation & Persistence
    community_name: str = "our community"
    welcome_extra: str = ""
    persistence_file: str = "data/subscriptions.json"
    mongodb_uri: Optional[str] = None
    mongodb_db_name: str = "sakorl"

    def is_admin(self, user_id: int) -> bool:
        """Check if a given user ID is in the admin whitelist."""
        return user_id in self.admin_ids

    @property
    def has_topics(self) -> bool:
        return len(self.topics) > 0

    def watches_chat(self, chat_id: int) -> bool:
        """
        Check whether a chat is the configured source supergroup.

        When SOURCE_CHAT_ID is left empty the bot relays from any group it has
        been added to, which is convenient for a single-group deployment.
        """
        if not self.source_chat_id:
            return True
        configured = self.source_chat_id.strip()
        if configured.startswith("@"):
            # Username targets can only be matched once Telegram resolves them,
            # which happens in the group handler against chat.username.
            return True
        return configured == str(chat_id)

    def control_url(self, path: str = "/wake") -> Optional[str]:
        """Build the admin control link that starts the Telegram Bot server."""
        if not self.public_base_url:
            return None
        base = self.public_base_url.rstrip("/")
        url = f"{base}{path}"
        if self.control_token:
            url = f"{url}?token={self.control_token}"
        return url


def parse_admin_ids(raw_ids: str) -> List[int]:
    """Parse comma or space separated admin IDs."""
    if not raw_ids:
        return []
    ids = []
    for item in raw_ids.replace(";", ",").split(","):
        cleaned = item.strip()
        if cleaned:
            try:
                ids.append(int(cleaned))
            except ValueError:
                pass
    return ids


def parse_bool(raw_value: str, default: bool = False) -> bool:
    """Parse a boolean environment value."""
    if raw_value is None or raw_value.strip() == "":
        return default
    return raw_value.strip().lower() in ("true", "1", "yes", "on", "enabled")


def parse_int(raw_value: str, default: int, minimum: Optional[int] = None) -> int:
    """Parse an integer environment value, falling back to a default."""
    try:
        value = int(str(raw_value).strip())
    except (TypeError, ValueError):
        return default
    if minimum is not None and value < minimum:
        return default
    return value


def parse_float(raw_value: str, default: float, minimum: Optional[float] = None) -> float:
    """Parse a float environment value, falling back to a default."""
    try:
        value = float(str(raw_value).strip())
    except (TypeError, ValueError):
        return default
    if minimum is not None and value < minimum:
        return default
    return value


def parse_choice(raw_value: str, choices, default: str) -> str:
    """Parse an enumerated environment value."""
    cleaned = (raw_value or "").strip().lower()
    return cleaned if cleaned in choices else default


def load_config() -> BotConfig:
    """Load and validate bot configuration from environment variables."""
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token:
        # We don't raise an immediate crash here to allow tests and utility runs,
        # but the main bot runner will validate this.
        bot_token = ""

    admin_ids = parse_admin_ids(os.getenv("ADMIN_IDS", ""))

    topics_list: List[Topic]
    topics_list, topic_warnings = parse_topics(os.getenv("TELEGRAM_TOPICS", ""))

    return BotConfig(
        bot_token=bot_token,
        admin_ids=admin_ids,
        source_chat_id=os.getenv("SOURCE_CHAT_ID", "").strip() or None,
        topics=TopicRegistry(topics=topics_list),
        topic_warnings=topic_warnings,
        delivery_mode=parse_choice(os.getenv("DELIVERY_MODE"), DELIVERY_MODES, "copy"),
        attach_post_controls=parse_bool(os.getenv("ATTACH_POST_CONTROLS"), True),
        broadcast_concurrency=parse_int(os.getenv("BROADCAST_CONCURRENCY"), 8, minimum=1),
        broadcast_delay=parse_float(os.getenv("BROADCAST_DELAY"), 0.05, minimum=0.0),
        relay_edits=parse_bool(os.getenv("RELAY_EDITS"), False),
        max_backlog_minutes=parse_int(os.getenv("MAX_BACKLOG_MINUTES"), 0, minimum=0),
        media_group_window=parse_float(os.getenv("MEDIA_GROUP_WINDOW"), 1.5, minimum=0.1),
        start_mode=parse_choice(os.getenv("START_MODE"), START_MODES, "auto"),
        control_token=os.getenv("CONTROL_TOKEN", "").strip(),
        public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip(),
        auto_sleep_minutes=parse_int(os.getenv("AUTO_SLEEP_MINUTES"), 0, minimum=0),
        drop_pending_updates=parse_bool(os.getenv("DROP_PENDING_UPDATES"), False),
        community_name=os.getenv("COMMUNITY_NAME", "our community").strip() or "our community",
        welcome_extra=os.getenv("WELCOME_EXTRA", ""),
        persistence_file=os.getenv("PERSISTENCE_FILE", "data/subscriptions.json").strip(),
        mongodb_uri=os.getenv("MONGODB_URI", "").strip() or None,
        mongodb_db_name=os.getenv("MONGODB_DB_NAME", "sakorl").strip() or "sakorl",
    )
