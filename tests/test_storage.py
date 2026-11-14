import os
from core.storage import SubscriptionStore

SCHOLARSHIPS = 12
HACKATHONS = 15
JOBS = 16


def make_store(tmp_path) -> SubscriptionStore:
    return SubscriptionStore(persistence_file=os.path.join(str(tmp_path), "subscriptions.json"))


def test_upsert_user_creates_and_refreshes_record(tmp_path):
    store = make_store(tmp_path)

    created = store.upsert_user(111, "sokha", "Sokha")
    assert created.user_id == 111
    assert created.display_name == "@sokha"
    assert created.topics == []

    # A later contact refreshes the profile and clears a stale blocked flag.
    store.mark_blocked(111, True)
    refreshed = store.upsert_user(111, "sokha_new", "Sokha")
    assert refreshed.username == "sokha_new"
    assert refreshed.blocked is False
    assert len(store.all_subscribers()) == 1


def test_display_name_falls_back_without_username(tmp_path):
    store = make_store(tmp_path)

    store.upsert_user(222, None, "Dara")
    assert store.get(222).display_name == "Dara"

    store.upsert_user(333, None, "")
    assert store.get(333).display_name == "333"


def test_subscribe_and_unsubscribe(tmp_path):
    store = make_store(tmp_path)
    store.upsert_user(111, "sokha", "Sokha")

    assert store.subscribe(111, SCHOLARSHIPS) is True
    assert store.subscribe(111, SCHOLARSHIPS) is False  # already a member
    assert store.get_topics(111) == [SCHOLARSHIPS]

    assert store.unsubscribe(111, SCHOLARSHIPS) is True
    assert store.unsubscribe(111, SCHOLARSHIPS) is False
    assert store.get_topics(111) == []


def test_subscribe_requires_a_known_user(tmp_path):
    store = make_store(tmp_path)

    # Telegram forbids messaging a user who never opened the chat, so a
    # subscription cannot exist without a subscriber record.
    assert store.subscribe(999, SCHOLARSHIPS) is False
    assert store.get_topics(999) == []


def test_toggle_flips_membership(tmp_path):
    store = make_store(tmp_path)
    store.upsert_user(111, "sokha", "Sokha")

    assert store.toggle(111, HACKATHONS) is True
    assert store.get_topics(111) == [HACKATHONS]
    assert store.toggle(111, HACKATHONS) is False
    assert store.get_topics(111) == []


def test_set_topics_replaces_and_dedupes(tmp_path):
    store = make_store(tmp_path)
    store.upsert_user(111, "sokha", "Sokha")
    store.subscribe(111, JOBS)

    result = store.set_topics(111, [SCHOLARSHIPS, HACKATHONS, SCHOLARSHIPS])
    assert result == [SCHOLARSHIPS, HACKATHONS]
    assert store.get_topics(111) == [SCHOLARSHIPS, HACKATHONS]

    assert store.set_topics(111, []) == []
    assert store.get_topics(111) == []


def test_newsletter_list_excludes_blocked_and_unsubscribed(tmp_path):
    store = make_store(tmp_path)
    for user_id, username in ((111, "sokha"), (222, "dara"), (333, "mey")):
        store.upsert_user(user_id, username, username.title())

    store.subscribe(111, SCHOLARSHIPS)
    store.subscribe(222, SCHOLARSHIPS)
    store.subscribe(333, HACKATHONS)
    store.mark_blocked(222, True)

    recipients = store.newsletter_list(SCHOLARSHIPS)
    assert [sub.user_id for sub in recipients] == [111]
    assert [sub.user_id for sub in store.newsletter_list(HACKATHONS)] == [333]
    assert store.newsletter_list(JOBS) == []


def test_counts_and_totals(tmp_path):
    store = make_store(tmp_path)
    for user_id in (111, 222, 333, 444):
        store.upsert_user(user_id, f"user{user_id}", "User")

    store.set_topics(111, [SCHOLARSHIPS, HACKATHONS])
    store.set_topics(222, [SCHOLARSHIPS])
    store.set_topics(333, [SCHOLARSHIPS])
    store.mark_blocked(333, True)
    # 444 contacted the bot but subscribed to nothing.

    counts = store.counts_by_topic([SCHOLARSHIPS, HACKATHONS, JOBS])
    assert counts == {SCHOLARSHIPS: 2, HACKATHONS: 1, JOBS: 0}

    totals = store.totals()
    assert totals["known_users"] == 4
    assert totals["active_subscribers"] == 2
    assert totals["blocked"] == 1
    assert totals["idle"] == 1


def test_bump_delivered(tmp_path):
    store = make_store(tmp_path)
    store.upsert_user(111, "sokha", "Sokha")
    store.upsert_user(222, "dara", "Dara")

    store.bump_delivered([111, 111, 222, 999])

    assert store.get(111).delivered_count == 2
    assert store.get(222).delivered_count == 1


def test_persistence_survives_restart(tmp_path):
    path = os.path.join(str(tmp_path), "subscriptions.json")
    store = SubscriptionStore(persistence_file=path)
    store.upsert_user(111, "sokha", "Sokha")
    store.set_topics(111, [SCHOLARSHIPS, HACKATHONS])
    store.upsert_user(222, "dara", "Dara")
    store.mark_blocked(222, True)

    reloaded = SubscriptionStore(persistence_file=path)

    assert reloaded.get_topics(111) == [SCHOLARSHIPS, HACKATHONS]
    assert reloaded.get(111).username == "sokha"
    assert reloaded.get(222).blocked is True
    assert [sub.user_id for sub in reloaded.newsletter_list(SCHOLARSHIPS)] == [111]


def test_missing_persistence_file_starts_empty(tmp_path):
    store = SubscriptionStore(persistence_file=os.path.join(str(tmp_path), "nested", "none.json"))

    assert store.all_subscribers() == []
    # Writing creates the directory tree on demand.
    store.upsert_user(111, "sokha", "Sokha")
    assert os.path.exists(os.path.join(str(tmp_path), "nested", "none.json"))


def test_mongo_integration_load_and_save(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    mock_col = MagicMock()
    # Simulate existing documents in MongoDB
    mock_col.find.return_value = [
        {"_id": 999, "user_id": 999, "username": "mongo_user", "first_name": "Mongo", "topics": [12], "blocked": False, "delivered_count": 5}
    ]

    mock_client = MagicMock()
    mock_client.__getitem__.return_value.__getitem__.return_value = mock_col

    monkeypatch.setattr("pymongo.MongoClient", lambda *a, **kw: mock_client)

    path = os.path.join(str(tmp_path), "sub_mongo.json")
    store = SubscriptionStore(persistence_file=path, mongodb_uri="mongodb://fake:27017")

    # Should have loaded from mock MongoDB
    assert store.get(999) is not None
    assert store.get(999).username == "mongo_user"
    assert store.get_topics(999) == [12]

    # Now upsert a new user and ensure it called replace_one on mongo collection
    store.upsert_user(888, "new_mongo_user", "NewUser")
    assert mock_col.replace_one.called
    upsert_call_args = mock_col.replace_one.call_args[0]
    assert upsert_call_args[0] == {"_id": 888}
    assert upsert_call_args[1]["user_id"] == 888

