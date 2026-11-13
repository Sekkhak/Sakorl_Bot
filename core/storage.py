"""
Newsletter List storage.

Every topic of the Telegram Topic List owns a Newsletter List: the set of
Telegram users who asked to be notified about that topic. Subscriptions are
held in memory for fast fan-out and persisted atomically to a JSON file so
they survive the server being shut down between sessions.

A subscriber is keyed by `user_id`, not by username: Telegram only accepts a
numeric chat id (or an @username of a *public* chat) when sending a message,
and usernames can be changed or removed at any time. The username is stored
alongside for display and admin reporting.
"""

import json
import logging
import os
import threading
import time
from typing import Dict, Iterable, List, Optional
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class Subscriber(BaseModel):
    user_id: int
    username: Optional[str] = None
    first_name: str = ""
    topics: List[int] = Field(default_factory=list)  # subscribed topic thread ids
    blocked: bool = False  # user blocked the bot / deactivated their account
    delivered_count: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)

    @property
    def display_name(self) -> str:
        if self.username:
            return f"@{self.username}"
        return self.first_name or str(self.user_id)


class SubscriptionStore:
    """
    Manages the Newsletter List of every topic.

    The store is guarded by a lock because the HTTP control API reads counters
    from its own thread while the Telegram handlers mutate subscriptions on the
    event loop.
    """

    def __init__(self, persistence_file: str = "data/subscriptions.json"):
        self.persistence_file = persistence_file
        self._subscribers: Dict[int, Subscriber] = {}
        self._lock = threading.RLock()
        self._load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _load(self) -> None:
        """Load saved subscriptions from disk if the file exists."""
        if not os.path.exists(self.persistence_file):
            return
        try:
            with open(self.persistence_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            for uid_str, sub_dict in data.items():
                try:
                    self._subscribers[int(uid_str)] = Subscriber(**sub_dict)
                except Exception as e:
                    logger.warning("Failed to deserialize subscriber %s: %s", uid_str, e)
            logger.info(
                "Loaded %d subscriber(s) from %s",
                len(self._subscribers), self.persistence_file
            )
        except Exception as e:
            logger.error("Failed to load subscriptions file %s: %s", self.persistence_file, e)

    def _save(self) -> None:
        """Save the current subscription state to disk atomically."""
        try:
            directory = os.path.dirname(self.persistence_file)
            if directory:
                os.makedirs(directory, exist_ok=True)
            temp_file = f"{self.persistence_file}.tmp"
            data = {str(uid): sub.model_dump() for uid, sub in self._subscribers.items()}
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(temp_file, self.persistence_file)
        except Exception as e:
            logger.error("Failed to persist subscriptions to disk: %s", e)

    # ------------------------------------------------------------------
    # Subscriber records
    # ------------------------------------------------------------------
    def get(self, user_id: int) -> Optional[Subscriber]:
        """Return a subscriber record, or None if the user never contacted the bot."""
        with self._lock:
            return self._subscribers.get(user_id)

    def upsert_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: str = ""
    ) -> Subscriber:
        """
        Register a user who contacted the bot, or refresh their profile data.

        Telegram requires the user to start the private chat before the bot may
        message them, so this is the moment a user becomes reachable.
        """
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None:
                subscriber = Subscriber(
                    user_id=user_id,
                    username=username,
                    first_name=first_name,
                )
                self._subscribers[user_id] = subscriber
            else:
                subscriber.username = username or subscriber.username
                subscriber.first_name = first_name or subscriber.first_name
                # Contacting the bot again proves the chat is open.
                subscriber.blocked = False
            subscriber.updated_at = time.time()
            self._save()
            return subscriber

    # ------------------------------------------------------------------
    # Newsletter List membership
    # ------------------------------------------------------------------
    def subscribe(self, user_id: int, thread_id: int) -> bool:
        """Add the user to a topic's Newsletter List. Returns True if changed."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None or thread_id in subscriber.topics:
                return False
            subscriber.topics.append(thread_id)
            subscriber.updated_at = time.time()
            self._save()
            return True

    def unsubscribe(self, user_id: int, thread_id: int) -> bool:
        """Remove the user from a topic's Newsletter List. Returns True if changed."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None or thread_id not in subscriber.topics:
                return False
            subscriber.topics.remove(thread_id)
            subscriber.updated_at = time.time()
            self._save()
            return True

    def toggle(self, user_id: int, thread_id: int) -> bool:
        """Flip membership of a topic's Newsletter List. Returns the new state."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None:
                return False
            if thread_id in subscriber.topics:
                subscriber.topics.remove(thread_id)
                now_subscribed = False
            else:
                subscriber.topics.append(thread_id)
                now_subscribed = True
            subscriber.updated_at = time.time()
            self._save()
            return now_subscribed

    def set_topics(self, user_id: int, thread_ids: Iterable[int]) -> List[int]:
        """Replace the user's whole subscription set (used by 'Select all'/'Clear')."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None:
                return []
            subscriber.topics = list(dict.fromkeys(int(tid) for tid in thread_ids))
            subscriber.updated_at = time.time()
            self._save()
            return list(subscriber.topics)

    def get_topics(self, user_id: int) -> List[int]:
        """Return the thread ids the user is subscribed to."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            return list(subscriber.topics) if subscriber else []

    def newsletter_list(self, thread_id: int) -> List[Subscriber]:
        """
        Return the deliverable Newsletter List of a topic.

        Users who blocked the bot are excluded so a single blocked user cannot
        slow down or break the fan-out.
        """
        with self._lock:
            return [
                sub for sub in self._subscribers.values()
                if thread_id in sub.topics and not sub.blocked
            ]

    # ------------------------------------------------------------------
    # Delivery bookkeeping & reporting
    # ------------------------------------------------------------------
    def mark_blocked(self, user_id: int, blocked: bool = True) -> None:
        """Flag a user as unreachable (they blocked the bot or deleted the account)."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None or subscriber.blocked == blocked:
                return
            subscriber.blocked = blocked
            subscriber.updated_at = time.time()
            self._save()

    def bump_delivered(self, user_ids: Iterable[int]) -> None:
        """Increment delivery counters once per broadcast instead of per message."""
        with self._lock:
            changed = False
            for user_id in user_ids:
                subscriber = self._subscribers.get(user_id)
                if subscriber:
                    subscriber.delivered_count += 1
                    changed = True
            if changed:
                self._save()

    def counts_by_topic(self, thread_ids: Iterable[int]) -> Dict[int, int]:
        """Count deliverable subscribers per topic, for /stats and the status page."""
        with self._lock:
            counts = {int(tid): 0 for tid in thread_ids}
            for sub in self._subscribers.values():
                if sub.blocked:
                    continue
                for tid in sub.topics:
                    if tid in counts:
                        counts[tid] += 1
            return counts

    def totals(self) -> Dict[str, int]:
        """Aggregate figures for the admin status views."""
        with self._lock:
            total = len(self._subscribers)
            blocked = sum(1 for sub in self._subscribers.values() if sub.blocked)
            subscribed = sum(
                1 for sub in self._subscribers.values()
                if sub.topics and not sub.blocked
            )
            return {
                "known_users": total,
                "active_subscribers": subscribed,
                "blocked": blocked,
                "idle": total - subscribed - blocked,
            }

    def all_subscribers(self) -> List[Subscriber]:
        with self._lock:
            return list(self._subscribers.values())
