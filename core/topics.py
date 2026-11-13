"""
Telegram Topic List definitions.

The Telegram Topic List is declared in the environment file and is the single
source of truth for which forum topics the bot watches and which interests the
user is offered when they first contact the bot. Each topic owns a Newsletter
List (see core.storage), which holds the subscribed Telegram users.
"""

import re
from typing import Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

# Messages posted in a forum's "General" topic (and every message in a plain,
# non-forum supergroup) carry no message_thread_id. They are normalised to 0 so
# that a single integer always identifies a topic.
GENERAL_TOPIC_THREAD_ID = 0

MAX_SLUG_LENGTH = 24
DEFAULT_CATEGORY = "Interests"
DEFAULT_EMOJI = "📌"


class Topic(BaseModel):
    """A single entry of the Telegram Topic List."""

    thread_id: int
    name: str
    category: str = DEFAULT_CATEGORY
    emoji: str = DEFAULT_EMOJI
    key: str = ""

    @property
    def label(self) -> str:
        """Human readable label used on buttons and in message bodies."""
        return f"{self.emoji} {self.name}".strip()

    @property
    def is_general(self) -> bool:
        return self.thread_id == GENERAL_TOPIC_THREAD_ID


def slugify(value: str, max_length: int = MAX_SLUG_LENGTH) -> str:
    """
    Convert a topic name into a short, URL and callback-data safe key.

    Keys are used for `?start=sub_<key>` deep links, so they must stay well
    below Telegram's 64 byte callback_data / 64 character payload limits.
    """
    lowered = (value or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:max_length].strip("-")


def _split_entries(raw: str) -> List[str]:
    """Split the raw TELEGRAM_TOPICS value into individual topic entries."""
    normalised = (raw or "").replace("\r", "\n").replace(";", "\n")
    return [entry.strip() for entry in normalised.split("\n") if entry.strip()]


def _parse_entry(entry: str) -> Tuple[Optional[Topic], Optional[str]]:
    """
    Parse a single topic entry.

    Supported formats:
      thread_id | Name | Category | Emoji     (full form, category/emoji optional)
      thread_id : Name                        (compact form)

    Returns:
      (topic, None) on success
      (None, error_message) on failure
    """
    fields = [part.strip() for part in entry.split("|")]

    # Compact "thread_id:Name" form (only when no pipe separator is present).
    if len(fields) == 1 and ":" in entry:
        thread_part, name_part = entry.split(":", 1)
        fields = [thread_part.strip(), name_part.strip()]

    if len(fields) < 2 or not fields[0] or not fields[1]:
        return None, f"Entry '{entry}' is missing a thread id or a name."

    try:
        thread_id = int(fields[0])
    except ValueError:
        return None, f"Entry '{entry}' has a non-numeric thread id ('{fields[0]}')."

    if thread_id < 0:
        return None, f"Entry '{entry}' has a negative thread id."

    name = fields[1]
    category = fields[2] if len(fields) > 2 and fields[2] else DEFAULT_CATEGORY
    emoji = fields[3] if len(fields) > 3 and fields[3] else DEFAULT_EMOJI

    return Topic(thread_id=thread_id, name=name, category=category, emoji=emoji), None


def parse_topics(raw: str) -> Tuple[List[Topic], List[str]]:
    """
    Parse the Telegram Topic List from the environment value.

    Duplicate thread ids are rejected (a thread id maps to exactly one
    Newsletter List) and duplicate slugs are de-duplicated with a numeric
    suffix so deep links stay unambiguous.

    Returns:
      (topics, warnings) - warnings describe skipped or adjusted entries.
    """
    topics: List[Topic] = []
    warnings: List[str] = []
    seen_threads: Dict[int, str] = {}
    seen_keys: Dict[str, int] = {}

    for entry in _split_entries(raw):
        topic, error = _parse_entry(entry)
        if error or topic is None:
            warnings.append(f"Skipped topic: {error}")
            continue

        if topic.thread_id in seen_threads:
            warnings.append(
                f"Skipped topic '{topic.name}': thread id {topic.thread_id} "
                f"is already used by '{seen_threads[topic.thread_id]}'."
            )
            continue

        base_key = slugify(topic.name) or f"topic-{topic.thread_id}"
        key = base_key
        if key in seen_keys:
            seen_keys[base_key] += 1
            key = f"{base_key}-{seen_keys[base_key]}"
            warnings.append(
                f"Topic '{topic.name}' shares a key with another topic; "
                f"its deep-link key became '{key}'."
            )
        seen_keys.setdefault(key, 1)

        topic.key = key
        seen_threads[topic.thread_id] = topic.name
        topics.append(topic)

    return topics, warnings


def thread_id_for_message(message) -> int:
    """
    Resolve the topic of origin for an incoming group message.

    `message_thread_id` is only meaningful for forum topic messages; in plain
    supergroups the same field is reused for reply threads, so `is_topic_message`
    decides. Anything that is not a forum topic message belongs to General (0).
    """
    if not message:
        return GENERAL_TOPIC_THREAD_ID
    if not getattr(message, "is_topic_message", False):
        return GENERAL_TOPIC_THREAD_ID
    return int(getattr(message, "message_thread_id", None) or GENERAL_TOPIC_THREAD_ID)


class TopicRegistry(BaseModel):
    """Lookup helpers over the configured Telegram Topic List."""

    topics: List[Topic] = Field(default_factory=list)

    def __len__(self) -> int:
        return len(self.topics)

    def __iter__(self):
        return iter(self.topics)

    @property
    def all(self) -> List[Topic]:
        return list(self.topics)

    def thread_ids(self) -> List[int]:
        return [topic.thread_id for topic in self.topics]

    def by_thread_id(self, thread_id: Optional[int]) -> Optional[Topic]:
        """Find the topic that owns a thread id (None/absent means General)."""
        target = GENERAL_TOPIC_THREAD_ID if thread_id is None else int(thread_id)
        for topic in self.topics:
            if topic.thread_id == target:
                return topic
        return None

    def by_key(self, key: str) -> Optional[Topic]:
        cleaned = (key or "").strip().lower()
        for topic in self.topics:
            if topic.key == cleaned:
                return topic
        return None

    def resolve(self, token: str) -> Optional[Topic]:
        """Resolve a topic from a deep-link key or a numeric thread id."""
        cleaned = (token or "").strip()
        if not cleaned:
            return None
        if cleaned.lstrip("-").isdigit():
            return self.by_thread_id(int(cleaned))
        return self.by_key(cleaned)

    def grouped(self) -> Dict[str, List[Topic]]:
        """Group topics by category, preserving declaration order."""
        groups: Dict[str, List[Topic]] = {}
        for topic in self.topics:
            groups.setdefault(topic.category, []).append(topic)
        return groups

    def labels_for(self, thread_ids) -> List[str]:
        """Map a collection of thread ids to display labels, skipping unknown ones."""
        wanted = list(thread_ids or [])
        return [topic.label for topic in self.topics if topic.thread_id in wanted]
