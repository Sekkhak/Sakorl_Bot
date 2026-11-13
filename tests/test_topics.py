from types import SimpleNamespace
from core.topics import (
    GENERAL_TOPIC_THREAD_ID,
    TopicRegistry,
    parse_topics,
    slugify,
    thread_id_for_message,
)


def test_parse_topics_full_form():
    topics, warnings = parse_topics("12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")

    assert warnings == []
    assert [t.thread_id for t in topics] == [12, 15]
    assert topics[0].name == "Scholarships"
    assert topics[0].category == "Field"
    assert topics[0].key == "scholarships"
    assert topics[1].label == "💻 Hackathons"


def test_parse_topics_compact_form_and_newline_separator():
    topics, warnings = parse_topics("0:General Announcements\n7:Jobs")

    assert warnings == []
    assert [t.thread_id for t in topics] == [0, 7]
    assert topics[0].name == "General Announcements"
    assert topics[0].category == "Interests"
    assert topics[0].is_general is True
    assert topics[1].is_general is False


def test_parse_topics_fills_missing_optional_fields():
    topics, _ = parse_topics("5|Workshops|")

    assert topics[0].category == "Interests"
    assert topics[0].emoji == "📌"
    assert topics[0].label == "📌 Workshops"


def test_parse_topics_skips_invalid_entries():
    topics, warnings = parse_topics("abc|Bad thread;9|Good;9|Duplicate thread;|Missing id")

    assert [t.name for t in topics] == ["Good"]
    assert len(warnings) == 3


def test_parse_topics_dedupes_deep_link_keys():
    topics, warnings = parse_topics("1|Tech Events;2|Tech  Events")

    assert [t.key for t in topics] == ["tech-events", "tech-events-2"]
    assert len(warnings) == 1


def test_parse_topics_empty_value():
    topics, warnings = parse_topics("")

    assert topics == []
    assert warnings == []


def test_slugify_is_short_and_clean():
    slug = slugify("A Very Long Topic Name That Keeps Going Forever")

    assert len(slug) <= 24
    assert slug == slug.lower()
    assert not slug.startswith("-") and not slug.endswith("-")
    assert slugify("Grants & Funding!") == "grants-funding"


def test_registry_lookups():
    topics, _ = parse_topics(
        "0|General|Field|📣;12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻"
    )
    registry = TopicRegistry(topics=topics)

    assert len(registry) == 3
    assert registry.thread_ids() == [0, 12, 15]
    assert registry.by_thread_id(12).name == "Scholarships"
    assert registry.by_thread_id(999) is None
    assert registry.by_key("hackathons").thread_id == 15
    assert registry.by_key("unknown") is None

    # A missing thread id means the General topic.
    assert registry.by_thread_id(None).name == "General"


def test_registry_resolve_accepts_keys_and_ids():
    topics, _ = parse_topics("12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻")
    registry = TopicRegistry(topics=topics)

    assert registry.resolve("15").name == "Hackathons"
    assert registry.resolve("scholarships").thread_id == 12
    assert registry.resolve("SCHOLARSHIPS").thread_id == 12
    assert registry.resolve("") is None
    assert registry.resolve("nope") is None


def test_registry_grouping_preserves_declaration_order():
    topics, _ = parse_topics(
        "12|Scholarships|Field|🎓;15|Hackathons|Event Type|💻;16|Internships|Field|💼"
    )
    registry = TopicRegistry(topics=topics)
    groups = registry.grouped()

    assert list(groups.keys()) == ["Field", "Event Type"]
    assert [t.name for t in groups["Field"]] == ["Scholarships", "Internships"]


def test_registry_labels_for_skips_unknown_threads():
    topics, _ = parse_topics("0|General|Field|📣;12|Scholarships|Field|🎓")
    registry = TopicRegistry(topics=topics)

    assert registry.labels_for([12, 0, 999]) == ["📣 General", "🎓 Scholarships"]
    assert registry.labels_for([]) == []


def test_thread_id_for_message():
    assert thread_id_for_message(None) == GENERAL_TOPIC_THREAD_ID

    # A reply thread in a plain supergroup is not a forum topic.
    plain_reply = SimpleNamespace(is_topic_message=False, message_thread_id=55)
    assert thread_id_for_message(plain_reply) == GENERAL_TOPIC_THREAD_ID

    forum_post = SimpleNamespace(is_topic_message=True, message_thread_id=55)
    assert thread_id_for_message(forum_post) == 55

    general_post = SimpleNamespace(is_topic_message=True, message_thread_id=None)
    assert thread_id_for_message(general_post) == GENERAL_TOPIC_THREAD_ID
