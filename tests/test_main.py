from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from telethon.tl.types import MessageEntityMention

import main


def make_msg(text="", entities=None, forward=None):
    return SimpleNamespace(text=text, entities=entities, forward=forward)


class TestMessageMentionsMe:
    def test_exact_mention(self, monkeypatch):
        monkeypatch.setattr(main, "MY_USERNAME", "kisee_17")
        text = "привіт @kisee_17 шо там"
        offset = text.index("@kisee_17")
        ent = MessageEntityMention(offset=offset, length=len("@kisee_17"))
        assert main.message_mentions_me(make_msg(text, [ent]))

    def test_case_insensitive(self, monkeypatch):
        monkeypatch.setattr(main, "MY_USERNAME", "kisee_17")
        text = "@KISEE_17"
        ent = MessageEntityMention(offset=0, length=len(text))
        assert main.message_mentions_me(make_msg(text, [ent]))

    def test_different_username(self, monkeypatch):
        monkeypatch.setattr(main, "MY_USERNAME", "kisee_17")
        text = "@someone_else шось"
        ent = MessageEntityMention(offset=0, length=len("@someone_else"))
        assert not main.message_mentions_me(make_msg(text, [ent]))

    def test_no_entities(self):
        assert not main.message_mentions_me(make_msg("no tag", None))

    def test_no_text(self):
        assert not main.message_mentions_me(make_msg(None, []))


class TestIsChannelForward:
    def test_channel_forward(self):
        fwd = SimpleNamespace(chat=SimpleNamespace(broadcast=True, title="News"))
        assert main.is_channel_forward(make_msg(forward=fwd))

    def test_non_broadcast_forward(self):
        fwd = SimpleNamespace(chat=SimpleNamespace(broadcast=False, title="User"))
        assert not main.is_channel_forward(make_msg(forward=fwd))

    def test_no_forward(self):
        assert not main.is_channel_forward(make_msg(forward=None))

    def test_forward_without_chat(self):
        fwd = SimpleNamespace(chat=None)
        assert not main.is_channel_forward(make_msg(forward=fwd))


class TestSenderLabel:
    def test_first_name(self):
        assert main.sender_label(SimpleNamespace(first_name="Роман", username="rom")) == "Роман"

    def test_fallback_username(self):
        assert main.sender_label(SimpleNamespace(first_name=None, username="rom")) == "rom"

    def test_default_someone(self):
        assert main.sender_label(SimpleNamespace(first_name=None, username=None)) == "someone"

    def test_none_entity(self):
        assert main.sender_label(None) == "someone"


def make_debouncer():
    return main.Debouncer(
        client=MagicMock(),
        chat=MagicMock(),
        engine=MagicMock(),
        chat_title="TestChat",
    )


class TestEscalationLevel:
    def test_empty_history_returns_zero(self):
        d = make_debouncer()
        assert d.escalation_level("Alice", {"привіт"}) == 0

    def test_same_sender_once_is_level_1(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [{"ts": now - 60, "sender": "Alice", "tokens": {"інше"}}]
        assert d.escalation_level("Alice", {"привіт"}) == 1

    def test_same_sender_twice_is_level_2(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [
            {"ts": now - 120, "sender": "Alice", "tokens": {"a"}},
            {"ts": now - 60, "sender": "Alice", "tokens": {"b"}},
        ]
        assert d.escalation_level("Alice", {"привіт"}) == 2

    def test_topic_overlap_level_1(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [{"ts": now - 60, "sender": "Bob", "tokens": {"python", "django", "web"}}]
        assert d.escalation_level("Alice", {"python", "django"}) == 1

    def test_topic_overlap_twice_level_2(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [
            {"ts": now - 120, "sender": "Bob", "tokens": {"python", "django"}},
            {"ts": now - 60, "sender": "Carol", "tokens": {"python", "django"}},
        ]
        assert d.escalation_level("Alice", {"python", "django"}) == 2

    def test_combined_sender_and_topic_level_2(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [
            {"ts": now - 120, "sender": "Alice", "tokens": {"x"}},
            {"ts": now - 60, "sender": "Bob", "tokens": {"python", "django"}},
        ]
        assert d.escalation_level("Alice", {"python", "django"}) == 2

    def test_stale_history_dropped(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [
            {"ts": now - main.ESCALATION_WINDOW - 10, "sender": "Alice", "tokens": {"x"}},
        ]
        assert d.escalation_level("Alice", {"y"}) == 0
        assert d.history == []

    def test_irrelevant_history_ignored(self, monkeypatch):
        d = make_debouncer()
        now = 1000.0
        monkeypatch.setattr(main.time, "monotonic", lambda: now)
        d.history = [
            {"ts": now - 60, "sender": "Bob", "tokens": {"unrelated", "stuff"}},
        ]
        assert d.escalation_level("Alice", {"python", "django"}) == 0
