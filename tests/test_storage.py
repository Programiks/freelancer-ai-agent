"""SQLite storage, on a temporary database file."""
import time

from agent.storage import Storage
from tests.conftest import make_project


def test_each_project_is_new_only_once(tmp_path):
    db = Storage(tmp_path / "agent.db")
    a, b = make_project(id=1), make_project(id=2)
    assert db.unseen([a, b]) == [a, b]
    db.mark_seen([a])
    assert db.unseen([a, b]) == [b]
    assert db.get_project(1) == a  # the whole project survives the round trip through JSON


def test_drafts(tmp_path):
    db = Storage(tmp_path / "agent.db")
    db.save_draft(1, 100, 3, "Hi")
    db.update_draft(1, amount=80, status="sent")
    d = db.get_draft(1)
    assert (d["amount"], d["period"], d["text"], d["status"]) == (80, 3, "Hi", "sent")


def test_event_counts_distinct_projects(tmp_path):
    db = Storage(tmp_path / "agent.db")
    for pid, kind in [(1, "shown"), (1, "talk"), (1, "talk"), (2, "shown"), (2, "rejected")]:
        db.log_event(pid, kind)
    counts = db.event_counts(int(time.time()) - 60)
    assert counts["shown"] == 2
    assert counts["talk"] == 1  # the same project discussed twice counts once
    assert counts["touched"] == 2


def test_cards_and_chats(tmp_path):
    db = Storage(tmp_path / "agent.db")
    db.set_message(7, 555)
    db.set_status(7, "rejected")
    assert [(p, m) for p, m, _ in db.rejected_cards()] == [(7, 555)]
    db.drop_card(7)
    assert db.rejected_cards() == []
    db.save_chat(42, client_name="Randy", topic_id=9)
    assert db.chat_by_topic(9)["thread_id"] == 42
    db.set_meta("k", "v")
    assert db.get_meta("k") == "v"


def test_forget_makes_a_project_new_again(tmp_path):
    db = Storage(tmp_path / "agent.db")
    a = make_project(id=1)
    db.mark_seen([a])
    db.forget({1})
    assert db.unseen([a]) == [a]  # a card that failed to post comes back on the next search
