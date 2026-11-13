from core.links import build_subscribe_deep_link, build_topic_message_link


def test_private_supergroup_topic_link():
    link = build_topic_message_link("-1001234567890", message_id=42, thread_id=15)
    assert link == "https://t.me/c/1234567890/15/42"


def test_private_supergroup_general_topic_omits_thread_segment():
    link = build_topic_message_link("-1001234567890", message_id=42, thread_id=0)
    assert link == "https://t.me/c/1234567890/42"


def test_public_supergroup_link_by_at_handle():
    link = build_topic_message_link("@sakorl_community", message_id=7, thread_id=3)
    assert link == "https://t.me/sakorl_community/3/7"


def test_resolved_username_takes_precedence():
    link = build_topic_message_link(
        "-1001234567890", message_id=5, thread_id=2, chat_username="sakorl_community"
    )
    assert link == "https://t.me/sakorl_community/2/5"


def test_unaddressable_chat_returns_none():
    assert build_topic_message_link("12345", message_id=5, thread_id=2) is None
    assert build_topic_message_link("", message_id=5, thread_id=2) is None


def test_subscribe_deep_links():
    assert build_subscribe_deep_link("sakorl_bot", "jobs") == "https://t.me/sakorl_bot?start=sub_jobs"
    assert build_subscribe_deep_link("@sakorl_bot") == "https://t.me/sakorl_bot?start=subscribe"
    assert build_subscribe_deep_link(None, "jobs") is None
