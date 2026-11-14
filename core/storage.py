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
    event loop. Supports dual persistence to local JSON and MongoDB.
    """

    def __init__(
        self,
        persistence_file: str = "data/subscriptions.json",
        mongodb_uri: Optional[str] = None,
        db_name: str = "sakorl",
        collection_name: str = "subscribers",
    ):
        self.persistence_file = persistence_file
        self.db_name = db_name
        self.collection_name = collection_name
        self._subscribers: Dict[int, Subscriber] = {}
        self._lock = threading.RLock()
        self._mongo_client = None
        self._mongo_col = None

        uri = mongodb_uri
        if uri is None and "PYTEST_CURRENT_TEST" not in os.environ:
            uri = os.getenv("MONGODB_URI", "").strip() or None

        if uri:
            self._init_mongo(uri, self.db_name, self.collection_name)

        self._load()

    def _init_mongo(self, uri: str, db_name: str, collection_name: str) -> None:
        try:
            from pymongo import MongoClient
            client = MongoClient(
                uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                socketTimeoutMS=5000,
            )
            client.admin.command("ping")
            self._mongo_client = client
            self._mongo_col = client[db_name][collection_name]
            logger.info("Connected to MongoDB collection '%s.%s'", db_name, collection_name)
        except Exception as e:
            logger.warning("Could not connect to MongoDB (%s); continuing with local file persistence", e)
            self._mongo_client = None
            self._mongo_col = None

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _load(self) -> None:
        """Load saved subscriptions from MongoDB if available, otherwise from disk."""
        if self._mongo_col is not None:
            try:
                count = 0
                for doc in self._mongo_col.find({}):
                    uid = doc.get("user_id") or doc.get("_id")
                    if uid is None:
                        continue
                    clean_doc = {k: v for k, v in doc.items() if k != "_id"}
                    clean_doc["user_id"] = int(uid)
                    try:
                        self._subscribers[int(uid)] = Subscriber(**clean_doc)
                        count += 1
                    except Exception as e:
                        logger.warning("Failed to deserialize subscriber %s from MongoDB: %s", uid, e)
                logger.info(
                    "Loaded %d subscriber(s) from MongoDB (%s.%s)",
                    count, self.db_name, self.collection_name
                )
                self._save_to_file()
                return
            except Exception as e:
                logger.error("Failed to load subscriptions from MongoDB: %s. Falling back to local file", e)

        self._load_from_file()

    def _load_from_file(self) -> None:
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

    def _save_to_file(self) -> None:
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

    def _save_to_mongo(self, subscriber: Optional[Subscriber] = None) -> None:
        """Persist subscription changes to MongoDB."""
        if self._mongo_col is None:
            return
        try:
            if subscriber is not None:
                doc = subscriber.model_dump()
                doc["_id"] = subscriber.user_id
                self._mongo_col.replace_one({"_id": subscriber.user_id}, doc, upsert=True)
            else:
                from pymongo import ReplaceOne
                ops = []
                for sub in self._subscribers.values():
                    d = sub.model_dump()
                    d["_id"] = sub.user_id
                    ops.append(ReplaceOne({"_id": sub.user_id}, d, upsert=True))
                if ops:
                    self._mongo_col.bulk_write(ops, ordered=False)
        except Exception as e:
            logger.error("Failed to persist subscription(s) to MongoDB: %s", e)

    def _save(self, subscriber: Optional[Subscriber] = None) -> None:
        """Save subscription state to disk and MongoDB."""
        self._save_to_file()
        self._save_to_mongo(subscriber)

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
            self._save(subscriber)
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
            self._save(subscriber)
            return True

    def unsubscribe(self, user_id: int, thread_id: int) -> bool:
        """Remove the user from a topic's Newsletter List. Returns True if changed."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None or thread_id not in subscriber.topics:
                return False
            subscriber.topics.remove(thread_id)
            subscriber.updated_at = time.time()
            self._save(subscriber)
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
            self._save(subscriber)
            return now_subscribed

    def set_topics(self, user_id: int, thread_ids: Iterable[int]) -> List[int]:
        """Replace the user's whole subscription set (used by 'Select all'/'Clear')."""
        with self._lock:
            subscriber = self._subscribers.get(user_id)
            if subscriber is None:
                return []
            subscriber.topics = list(dict.fromkeys(int(tid) for tid in thread_ids))
            subscriber.updated_at = time.time()
            self._save(subscriber)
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
            self._save(subscriber)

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
