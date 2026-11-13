from core.keyboards import (
    CB_CLEAR_ALL,
    CB_DONE,
    CB_NOOP,
    CB_SELECT_ALL,
    build_interest_picker,
    build_post_controls,
)
from core.topics import TopicRegistry, parse_topics

THREE_TOPICS = "12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻;16|Internships|Field|💼"


def registry_from(raw: str) -> TopicRegistry:
    topics, _ = parse_topics(raw)
    return TopicRegistry(topics=topics)


def flatten(markup):
    return [button for row in markup.inline_keyboard for button in row]


def test_picker_marks_selected_topics():
    registry = registry_from(THREE_TOPICS)
    markup = build_interest_picker(registry, selected=[15])

    by_data = {b.callback_data: b.text for b in flatten(markup)}
    assert by_data["sub:tog:15"].startswith("✅")
    assert by_data["sub:tog:12"].startswith("☑️")
    assert "Hackathons" in by_data["sub:tog:15"]


def test_picker_groups_by_category():
    registry = registry_from(THREE_TOPICS)
    markup = build_interest_picker(registry, selected=[])

    headers = [b.text for b in flatten(markup) if b.callback_data == CB_NOOP]
    assert headers == ["— Field —", "— Event Type —"]


def test_picker_omits_headers_for_a_single_category():
    registry = registry_from("12|Scholarships|Field|🎓;16|Internships|Field|💼")
    markup = build_interest_picker(registry, selected=[])

    assert [b for b in flatten(markup) if b.callback_data == CB_NOOP] == []


def test_picker_bulk_actions_depend_on_selection():
    registry = registry_from(THREE_TOPICS)

    nothing_selected = {b.callback_data for b in flatten(build_interest_picker(registry, []))}
    assert CB_SELECT_ALL in nothing_selected
    assert CB_CLEAR_ALL not in nothing_selected

    some_selected = {b.callback_data for b in flatten(build_interest_picker(registry, [12]))}
    assert CB_SELECT_ALL in some_selected
    assert CB_CLEAR_ALL in some_selected

    all_selected = {
        b.callback_data
        for b in flatten(build_interest_picker(registry, registry.thread_ids()))
    }
    assert CB_SELECT_ALL not in all_selected
    assert CB_CLEAR_ALL in all_selected


def test_picker_always_offers_save():
    registry = registry_from(THREE_TOPICS)
    markup = build_interest_picker(registry, selected=[])

    assert any(b.callback_data == CB_DONE for b in flatten(markup))


def test_post_controls_include_link_and_unsubscribe():
    registry = registry_from(THREE_TOPICS)
    topic = registry.by_thread_id(12)
    markup = build_post_controls(topic, "https://t.me/c/1234567890/12/42")

    buttons = flatten(markup)
    assert buttons[0].url == "https://t.me/c/1234567890/12/42"
    assert buttons[1].callback_data == "sub:off:12"
    assert "Scholarships" in buttons[1].text


def test_post_controls_without_a_link():
    registry = registry_from(THREE_TOPICS)
    markup = build_post_controls(registry.by_thread_id(12), None)

    buttons = flatten(markup)
    assert len(buttons) == 1
    assert buttons[0].callback_data == "sub:off:12"


def test_post_control_label_stays_within_telegram_limits():
    registry = registry_from("12|A topic with a remarkably long descriptive name|Field|🎓")
    markup = build_post_controls(registry.by_thread_id(12), None)

    assert len(flatten(markup)[0].text) <= 60
