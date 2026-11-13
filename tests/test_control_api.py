from core.control_api import (
    render_dashboard,
    render_landing_page,
    render_message_page,
    resolve_control_port,
)
from core.lifecycle import format_duration


def sample_snapshot(**overrides) -> dict:
    snapshot = {
        "state": "running",
        "start_mode": "auto",
        "delivery_mode": "copy",
        "uptime_human": "12m 3s",
        "process_uptime_human": "1h 2m",
        "idle_for_human": "30s",
        "relayed_posts": 4,
        "delivered_messages": 37,
        "audience": {"known_users": 12, "active_subscribers": 9, "blocked": 1, "idle": 2},
        "topics": [
            {"thread_id": 12, "name": "Scholarships", "category": "Field",
             "key": "scholarships", "subscribers": 7},
        ],
    }
    snapshot.update(overrides)
    return snapshot


def test_format_duration():
    assert format_duration(None) == "n/a"
    assert format_duration(-5) == "n/a"
    assert format_duration(45) == "45s"
    assert format_duration(125) == "2m 5s"
    assert format_duration(3700) == "1h 1m"
    assert format_duration(90000) == "1d 1h 0m"


def test_resolve_control_port(monkeypatch):
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("CONTROL_PORT", raising=False)
    assert resolve_control_port() == 8080

    monkeypatch.setenv("CONTROL_PORT", "9000")
    assert resolve_control_port() == 9000

    # The platform-injected PORT wins, because the process must bind to it.
    monkeypatch.setenv("PORT", "10000")
    assert resolve_control_port() == 10000

    monkeypatch.setenv("PORT", "not-a-port")
    assert resolve_control_port() == 8080


def test_dashboard_renders_state_and_topics():
    page = render_dashboard(sample_snapshot(), token="s3cret")

    assert page.startswith("<!doctype html>")
    assert "Scholarships" in page
    assert ">7<" in page  # subscriber count cell
    assert "/wake?token=s3cret" in page
    assert "/status?token=s3cret&amp;format=json" in page


def test_dashboard_without_a_token_builds_valid_urls():
    page = render_dashboard(sample_snapshot(), token="")

    assert 'href="/wake"' in page
    assert 'href="/status?format=json"' in page
    assert "token=" not in page


def test_dashboard_prompts_to_start_when_idle():
    page = render_dashboard(sample_snapshot(state="idle"), token="")

    assert "not listening yet" in page
    assert "Start the bot" in page


def test_dashboard_escapes_topic_names():
    snapshot = sample_snapshot(topics=[
        {"thread_id": 1, "name": "<script>x</script>", "category": "Field",
         "key": "x", "subscribers": 0},
    ])
    page = render_dashboard(snapshot, token="")

    assert "<script>x</script>" not in page
    assert "&lt;script&gt;" in page


def test_message_page_renders_state_badge():
    page = render_message_page("Bot is awake", "<p>Hello</p>", "running")

    assert "Bot is awake" in page
    assert "<p>Hello</p>" in page
    assert "#15803d" in page  # running badge colour


def test_landing_page_is_public_but_reveals_nothing():
    """The service root must be openable without the control token."""
    page = render_landing_page("idle")

    assert "The server is online" in page
    assert "not listening yet" in page
    assert "control link provided by your technical team" in page
    # No subscriber figures, no control buttons.
    assert "Subscribers" not in page
    assert "/wake" not in page

    running = render_landing_page("running")
    assert "delivering new posts" in running


def test_dashboard_handles_an_empty_topic_list():
    page = render_dashboard(sample_snapshot(topics=[]), token="")

    assert "No topics configured" in page
