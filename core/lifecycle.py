"""
Telegram Bot server lifecycle.

The host is not expected to run 24/7. This module owns the polling lifecycle
so that it can be started and stopped on demand - either automatically at boot
(START_MODE=auto) or when an administrator opens the control link
(START_MODE=manual), without tearing down the web process that serves that
link.

`BotController` must be constructed while the event loop is running: the HTTP
control thread schedules its coroutines onto that loop.
"""

import asyncio
import logging
import time
from typing import Dict, Optional
from telegram import Update
from telegram.ext import Application
from config import BotConfig
from core.relay import RelayResult, RelayStats
from core.storage import SubscriptionStore

logger = logging.getLogger(__name__)

STATE_IDLE = "idle"
STATE_STARTING = "starting"
STATE_RUNNING = "running"
STATE_STOPPING = "stopping"


def format_duration(seconds: Optional[float]) -> str:
    """Render a duration as a compact human readable string."""
    if seconds is None or seconds < 0:
        return "n/a"
    seconds = int(seconds)
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


class BotController:
    """Starts, stops and reports on the Telegram polling loop."""

    def __init__(
        self,
        application: Application,
        config: BotConfig,
        store: SubscriptionStore
    ):
        self.application = application
        self.config = config
        self.store = store
        self.stats = RelayStats()

        self.state: str = STATE_IDLE
        self.boot_at: float = time.time()
        self.started_at: Optional[float] = None
        self.stopped_at: Optional[float] = None
        self.last_activity: float = time.time()
        self.woken_by: Optional[str] = None

        self._lock = asyncio.Lock()
        self._shutdown = asyncio.Event()

    # ------------------------------------------------------------------
    # Polling control
    # ------------------------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self.state == STATE_RUNNING

    async def start_polling(self, actor: str = "system") -> Dict[str, object]:
        """
        Begin consuming Telegram updates.

        Safe to call repeatedly: a second call while already running is a no-op
        so several administrators can hit the wake link at the same time.
        """
        async with self._lock:
            if self.state == STATE_RUNNING:
                return {"ok": True, "changed": False, "state": self.state,
                        "detail": "Bot is already running."}

            self.state = STATE_STARTING
            try:
                if not self.application.running:
                    await self.application.start()

                updater = self.application.updater
                if updater and not updater.running:
                    await updater.start_polling(
                        drop_pending_updates=self.config.drop_pending_updates,
                        allowed_updates=Update.ALL_TYPES,
                    )

                self.state = STATE_RUNNING
                self.started_at = time.time()
                self.last_activity = time.time()
                self.woken_by = actor
                logger.info("Polling started (requested by: %s)", actor)
                return {"ok": True, "changed": True, "state": self.state,
                        "detail": "Bot is now listening for new posts."}

            except Exception as e:
                self.state = STATE_IDLE
                logger.exception("Failed to start polling: %s", e)
                return {"ok": False, "changed": False, "state": self.state,
                        "detail": f"Could not start polling: {e}"}

    async def stop_polling(self, actor: str = "system") -> Dict[str, object]:
        """
        Stop consuming Telegram updates while keeping the process alive.

        Posts made while stopped are still queued by Telegram for about 24
        hours, so they are picked up on the next wake unless
        DROP_PENDING_UPDATES is enabled.
        """
        async with self._lock:
            if self.state != STATE_RUNNING:
                return {"ok": True, "changed": False, "state": self.state,
                        "detail": "Bot is not running."}

            self.state = STATE_STOPPING
            try:
                updater = self.application.updater
                if updater and updater.running:
                    await updater.stop()
                if self.application.running:
                    await self.application.stop()

                self.state = STATE_IDLE
                self.stopped_at = time.time()
                logger.info("Polling stopped (requested by: %s)", actor)
                return {"ok": True, "changed": True, "state": self.state,
                        "detail": "Bot has stopped listening."}

            except Exception as e:
                self.state = STATE_RUNNING
                logger.exception("Failed to stop polling: %s", e)
                return {"ok": False, "changed": False, "state": self.state,
                        "detail": f"Could not stop polling: {e}"}

    # ------------------------------------------------------------------
    # Activity tracking
    # ------------------------------------------------------------------
    def touch(self) -> None:
        """Record that something happened, which defers the idle timer."""
        self.last_activity = time.time()

    def record_relay(self, result: RelayResult) -> None:
        """Fold a completed fan-out into the session statistics."""
        self.stats.record(result)
        self.touch()

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def snapshot(self) -> Dict[str, object]:
        """
        Build a status report.

        Called from the HTTP control thread as well as from Telegram handlers,
        so it only reads plain attributes and lock-protected store data.
        """
        uptime = time.time() - self.started_at if self.started_at and self.is_running else None
        counts = self.store.counts_by_topic(self.config.topics.thread_ids())
        totals = self.store.totals()

        return {
            "state": self.state,
            "start_mode": self.config.start_mode,
            "delivery_mode": self.config.delivery_mode,
            "woken_by": self.woken_by,
            "process_uptime": time.time() - self.boot_at,
            "process_uptime_human": format_duration(time.time() - self.boot_at),
            "uptime": uptime,
            "uptime_human": format_duration(uptime),
            "idle_for_human": format_duration(time.time() - self.last_activity),
            "auto_sleep_minutes": self.config.auto_sleep_minutes,
            "topics": [
                {
                    "thread_id": topic.thread_id,
                    "name": topic.name,
                    "category": topic.category,
                    "key": topic.key,
                    "subscribers": counts.get(topic.thread_id, 0),
                }
                for topic in self.config.topics
            ],
            "audience": totals,
            "relayed_posts": self.stats.relayed_posts,
            "delivered_messages": self.stats.delivered_messages,
            "failed_messages": self.stats.failed_messages,
            "last_topic": self.stats.last_topic,
            "last_relay_at": self.stats.last_relay_at,
        }

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def request_shutdown(self) -> None:
        """Ask `serve_forever` to return (used by signal handlers)."""
        self._shutdown.set()

    async def serve_forever(self, tick: float = 30.0) -> None:
        """
        Block until shutdown is requested, enforcing the idle sleep timer.

        AUTO_SLEEP_MINUTES lets an unattended deployment stop polling after a
        quiet period; the control link can always wake it again.
        """
        while not self._shutdown.is_set():
            try:
                await asyncio.wait_for(self._shutdown.wait(), timeout=tick)
            except asyncio.TimeoutError:
                pass

            if self._shutdown.is_set():
                break

            if self.config.auto_sleep_minutes and self.is_running:
                idle_seconds = time.time() - self.last_activity
                if idle_seconds >= self.config.auto_sleep_minutes * 60:
                    logger.info(
                        "Idle for %s; stopping polling to save resources.",
                        format_duration(idle_seconds)
                    )
                    await self.stop_polling(actor="idle-timer")

    async def shutdown(self) -> None:
        """Tear the application down cleanly."""
        await self.stop_polling(actor="shutdown")
        try:
            await self.application.shutdown()
        except Exception as e:
            logger.warning("Error during application shutdown: %s", e)
