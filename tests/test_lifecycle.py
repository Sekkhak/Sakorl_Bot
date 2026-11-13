import asyncio
import os
import time
import pytest
from config import BotConfig
from core.lifecycle import STATE_IDLE, STATE_RUNNING, BotController
from core.storage import SubscriptionStore
from core.topics import TopicRegistry, parse_topics
from tests.fakes import StubApplication


def make_config(**overrides) -> BotConfig:
    topics, _ = parse_topics("12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")
    defaults = {"bot_token": "123456:TEST_TOKEN", "topics": TopicRegistry(topics=topics)}
    defaults.update(overrides)
    return BotConfig(**defaults)


@pytest.fixture
def store(tmp_path):
    subscriptions = SubscriptionStore(
        persistence_file=os.path.join(str(tmp_path), "subs.json")
    )
    subscriptions.upsert_user(111, "sokha", "Sokha")
    subscriptions.set_topics(111, [12])
    subscriptions.upsert_user(222, "dara", "Dara")
    subscriptions.set_topics(222, [12, 15])
    return subscriptions


@pytest.mark.asyncio
async def test_start_and_stop_polling(store):
    app = StubApplication()
    controller = BotController(app, make_config(), store)

    assert controller.state == STATE_IDLE
    assert controller.is_running is False

    started = await controller.start_polling(actor="control-link")
    assert started["ok"] is True
    assert started["changed"] is True
    assert controller.state == STATE_RUNNING
    assert app.running is True
    assert app.updater.running is True
    assert controller.woken_by == "control-link"

    stopped = await controller.stop_polling(actor="admin")
    assert stopped["changed"] is True
    assert controller.state == STATE_IDLE
    assert app.updater.running is False


@pytest.mark.asyncio
async def test_repeated_calls_are_idempotent(store):
    """Several administrators may open the wake link at the same time."""
    app = StubApplication()
    controller = BotController(app, make_config(), store)

    await controller.start_polling()
    second = await controller.start_polling()
    assert second["ok"] is True
    assert second["changed"] is False
    assert controller.is_running is True

    await controller.stop_polling()
    second_stop = await controller.stop_polling()
    assert second_stop["ok"] is True
    assert second_stop["changed"] is False


@pytest.mark.asyncio
async def test_concurrent_wake_requests_start_once(store):
    app = StubApplication()
    controller = BotController(app, make_config(), store)

    results = await asyncio.gather(*(controller.start_polling() for _ in range(5)))

    assert sum(1 for r in results if r["changed"]) == 1
    assert controller.is_running is True


@pytest.mark.asyncio
async def test_failed_start_returns_to_idle(store):
    app = StubApplication(fail_on_start=True)
    controller = BotController(app, make_config(), store)

    result = await controller.start_polling()

    assert result["ok"] is False
    assert controller.state == STATE_IDLE
    assert "cannot start" in result["detail"]


@pytest.mark.asyncio
async def test_drop_pending_updates_is_passed_through(store):
    app = StubApplication()
    controller = BotController(app, make_config(drop_pending_updates=True), store)

    await controller.start_polling()

    assert app.updater.polling_kwargs["drop_pending_updates"] is True


@pytest.mark.asyncio
async def test_snapshot_reports_newsletter_sizes(store):
    app = StubApplication()
    controller = BotController(app, make_config(delivery_mode="forward"), store)

    idle_snapshot = controller.snapshot()
    assert idle_snapshot["state"] == STATE_IDLE
    assert idle_snapshot["uptime_human"] == "n/a"
    assert idle_snapshot["delivery_mode"] == "forward"
    assert [t["subscribers"] for t in idle_snapshot["topics"]] == [2, 1]
    assert idle_snapshot["audience"]["active_subscribers"] == 2

    await controller.start_polling()
    running_snapshot = controller.snapshot()
    assert running_snapshot["state"] == STATE_RUNNING
    assert running_snapshot["uptime_human"] != "n/a"


@pytest.mark.asyncio
async def test_idle_timer_stops_polling(store):
    app = StubApplication()
    controller = BotController(app, make_config(auto_sleep_minutes=1), store)
    await controller.start_polling()

    # Pretend the last post arrived two minutes ago.
    controller.last_activity = time.time() - 120
    serving = asyncio.create_task(controller.serve_forever(tick=0.05))
    await asyncio.sleep(0.3)

    assert controller.is_running is False
    assert app.updater.running is False

    controller.request_shutdown()
    await asyncio.wait_for(serving, timeout=2)


@pytest.mark.asyncio
async def test_activity_defers_the_idle_timer(store):
    app = StubApplication()
    controller = BotController(app, make_config(auto_sleep_minutes=1), store)
    await controller.start_polling()

    controller.last_activity = time.time() - 120
    controller.touch()  # a new post resets the clock

    serving = asyncio.create_task(controller.serve_forever(tick=0.05))
    await asyncio.sleep(0.2)

    assert controller.is_running is True

    controller.request_shutdown()
    await asyncio.wait_for(serving, timeout=2)


@pytest.mark.asyncio
async def test_serve_forever_returns_on_shutdown_request(store):
    app = StubApplication()
    controller = BotController(app, make_config(), store)
    await controller.start_polling()

    serving = asyncio.create_task(controller.serve_forever(tick=0.05))
    await asyncio.sleep(0.1)
    controller.request_shutdown()
    await asyncio.wait_for(serving, timeout=2)

    # Shutdown stops polling and tears the application down.
    await controller.shutdown()
    assert controller.is_running is False
    assert app.shutdown_calls == 1
