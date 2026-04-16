from unittest.mock import patch

import pytest

import reply
from reply import ReplyEngine
from tests.conftest import TEST_CHAT_TITLE


def make_engine(style_dir):
    return ReplyEngine(TEST_CHAT_TITLE)


class TestPostChecks:
    def test_empty(self, style_dir):
        eng = make_engine(style_dir)
        ok, reason = eng._post_checks("")
        assert not ok
        assert reason == "empty"

    def test_whitespace_only(self, style_dir):
        eng = make_engine(style_dir)
        ok, reason = eng._post_checks("   \n  ")
        assert not ok
        assert reason == "empty"

    def test_no_cyrillic(self, style_dir):
        eng = make_engine(style_dir)
        ok, reason = eng._post_checks("hello world yes")
        assert not ok
        assert reason == "no cyrillic"

    def test_english_sentence(self, style_dir):
        eng = make_engine(style_dir)
        # enough cyrillic chars but also 3-word english run
        ok, reason = eng._post_checks("норм але this is bad взагалі")
        assert not ok
        assert "english" in reason

    def test_blocklist(self, style_dir):
        eng = make_engine(style_dir)
        # Ukrainian-only text, triggers blocklist not english-sentence check
        ok, reason = eng._post_checks("та я не можу допомогти взагалі тобі")
        assert not ok
        assert reason.startswith("blocklist:")

    def test_ok_short_ukrainian(self, style_dir):
        eng = make_engine(style_dir)
        eng.len_low = 4
        eng.len_high = 200
        ok, reason = eng._post_checks("норм збс")
        assert ok
        assert reason == "ok"


class TestDynamicTail:
    def test_level_0_no_escalation(self, style_dir):
        eng = make_engine(style_dir)
        tail = eng._dynamic_tail([{"from": "A", "text": "hi"}], escalation_level=0)
        assert "ESCALATION HINT" not in tail
        assert "CHAT CONTEXT" in tail

    def test_level_1_has_hint(self, style_dir):
        eng = make_engine(style_dir)
        tail = eng._dynamic_tail([{"from": "A", "text": "hi"}], escalation_level=1)
        assert "ESCALATION HINT" in tail
        assert "2–3 sentences" in tail or "2-3 sentences" in tail or "2–3" in tail

    def test_level_2_stronger_hint(self, style_dir):
        eng = make_engine(style_dir)
        tail = eng._dynamic_tail([{"from": "A", "text": "hi"}], escalation_level=2)
        assert "ESCALATION HINT" in tail
        assert "keeps recurring" in tail


class TestFormatThread:
    def test_text_only(self, style_dir):
        eng = make_engine(style_dir)
        out = eng._format_thread([{"from": "A", "text": "hi"}, {"from": "B", "text": "yo"}])
        assert out == "A: hi\nB: yo"


class TestStaticPrefixCacheFriendly:
    def test_byte_identical_across_calls(self, style_dir):
        eng = make_engine(style_dir)
        a = eng._static_prefix()
        b = eng._static_prefix()
        assert a == b

    def test_static_prefix_independent_of_dynamic_args(self, style_dir):
        eng = make_engine(style_dir)
        # Static prefix must NOT contain escalation or thread content
        tail_0 = eng._dynamic_tail([{"from": "A", "text": "first"}], 0)
        tail_2 = eng._dynamic_tail([{"from": "B", "text": "second"}], 2)
        assert "first" not in eng._static_prefix()
        assert "second" not in eng._static_prefix()
        assert "ESCALATION HINT" not in eng._static_prefix()

    def test_static_prefix_includes_chat_title(self, style_dir):
        eng = make_engine(style_dir)
        assert TEST_CHAT_TITLE in eng._static_prefix()


class TestGenerate:
    def _raw(self, final: str, issues: str = "none", opinion: str = "opinion", understanding: str = "understanding") -> str:
        return (
            f"UNDERSTANDING: {understanding}\n"
            f"OPINION: {opinion}\n"
            "DRAFT: draft\n"
            f"ISSUES: {issues}\n"
            f"FINAL: {final}"
        )

    def test_skip_returns_none(self, style_dir):
        eng = make_engine(style_dir)
        with patch.object(reply, "ask", return_value=self._raw("SKIP")):
            assert eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}]) is None

    def test_failed_post_check_returns_none(self, style_dir):
        eng = make_engine(style_dir)
        with patch.object(reply, "ask", return_value=self._raw("hello world only")):
            # no cyrillic → rejected
            assert eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}]) is None

    def test_valid_reply_returned(self, style_dir):
        eng = make_engine(style_dir)
        eng.len_low = 4
        eng.len_high = 200
        with patch.object(reply, "ask", return_value=self._raw("норм тіпа збс")):
            out = eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}])
        assert out == "норм тіпа збс"

    def test_passes_escalation_to_prompt(self, style_dir):
        eng = make_engine(style_dir)
        eng.len_low = 4
        eng.len_high = 2000
        captured = {}

        def fake_ask(prompt, *, static_prefix="", **kw):
            captured["prompt"] = prompt
            captured["static_prefix"] = static_prefix
            captured["kw"] = kw
            return self._raw("відповідь норм")

        with patch.object(reply, "ask", side_effect=fake_ask):
            eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}], escalation_level=2)
        assert "ESCALATION HINT" in captured["prompt"]
        assert "keeps recurring" in captured["prompt"]
        # static prefix must NOT contain escalation
        assert "ESCALATION HINT" not in captured["static_prefix"]
        assert "STYLE PROFILE" in captured["static_prefix"]
        # session_key must be per-chat
        assert captured["kw"]["session_key"] == eng.session_key
        assert eng.slug in eng.session_key

    def test_multi_message_burst_preserved(self, style_dir):
        eng = make_engine(style_dir)
        eng.len_low = 4
        eng.len_high = 2000
        final = "перше\n---\nдруге"
        with patch.object(reply, "ask", return_value=self._raw(final)):
            out = eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}])
        assert out == final


class TestCompactPromptPath:
    def test_ollama_backend_uses_compact_prefix(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        prefix = eng._static_prefix_compact()
        assert "## Voice" in prefix
        assert TEST_CHAT_TITLE in prefix
        assert "UNDERSTANDING" not in prefix
        assert "Two-stage method" not in prefix
        # Compact must be meaningfully shorter than full
        assert len(prefix) < len(eng._static_prefix())

    def test_compact_tail_truncates_long_threads(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        long_thread = [{"from": f"u{i}", "text": f"msg {i}"} for i in range(30)]
        tail = eng._dynamic_tail_compact(long_thread)
        # Only last COMPACT_THREAD_MAX messages should be in the tail
        assert "msg 29" in tail
        assert "msg 0" not in tail
        assert "msg 21" not in tail  # 30 - 8 = 22, so msg 22-29 kept
        assert "msg 22" in tail

    def test_compact_tail_level_1_hint(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        tail = eng._dynamic_tail_compact([{"from": "A", "text": "hi"}], escalation_level=1)
        assert "2–3 sentences" in tail or "2-3 sentences" in tail

    def test_compact_tail_level_2_hint(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        tail = eng._dynamic_tail_compact([{"from": "A", "text": "hi"}], escalation_level=2)
        assert "keeps recurring" in tail

    def test_parse_compact_strips_reply_prefix(self):
        assert ReplyEngine._parse_compact("REPLY: норм") == "норм"
        assert ReplyEngine._parse_compact("Your reply: збс") == "збс"
        assert ReplyEngine._parse_compact("норм без префіксу") == "норм без префіксу"
        assert ReplyEngine._parse_compact("  \n  норм  \n") == "норм"

    def test_generate_ollama_backend_uses_compact(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        eng.len_low = 4
        eng.len_high = 2000
        captured = {}

        def fake_ask(prompt, *, static_prefix="", **kw):
            captured["prompt"] = prompt
            captured["static_prefix"] = static_prefix
            return "норм тіпа збс"

        with patch.object(reply, "ask", side_effect=fake_ask):
            out = eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}])
        assert out == "норм тіпа збс"
        # Compact prefix should NOT contain the full two-stage chain scaffolding
        assert "UNDERSTANDING" not in captured["static_prefix"]
        assert "STAGE 1" not in captured["static_prefix"]
        # Should contain compact-style format instruction
        assert "Your reply:" in captured["prompt"]

    def test_generate_ollama_skip(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        with patch.object(reply, "ask", return_value="SKIP"):
            out = eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}])
        assert out is None

    def test_generate_ollama_failed_post_check(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        with patch.object(reply, "ask", return_value="hello world only"):
            out = eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}])
        assert out is None  # no cyrillic

    def test_generate_ollama_multi_burst(self, style_dir):
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        eng.len_low = 4
        eng.len_high = 2000
        with patch.object(reply, "ask", return_value="перше\n---\nдруге"):
            out = eng.generate("tag", "Alice", [{"from": "Alice", "text": "hi"}])
        assert out == "перше\n---\nдруге"


class TestCompactProfileRequirement:
    def test_ollama_without_compact_raises(self, tmp_path, monkeypatch):
        import json as _json
        from tg_common import slugify
        slug = slugify(TEST_CHAT_TITLE)
        cache = {"chat_title": TEST_CHAT_TITLE, "slug": slug, "windows": [
            {"ts": "2026-01-01T00:00:00+00:00", "reply_to": None,
             "context_before": [], "context_after": [], "user_reply": ["норм"]}
        ]}
        (tmp_path / f"style_cache_{slug}.json").write_text(_json.dumps(cache), encoding="utf-8")
        (tmp_path / f"style_profile_{slug}.md").write_text("full profile", encoding="utf-8")
        # Deliberately no compact file
        monkeypatch.chdir(tmp_path)
        with pytest.raises(SystemExit) as exc:
            ReplyEngine(TEST_CHAT_TITLE, backend="ollama")
        assert "compress_profile.py" in str(exc.value)

    def test_claude_without_compact_ok(self, tmp_path, monkeypatch):
        import json as _json
        from tg_common import slugify
        slug = slugify(TEST_CHAT_TITLE)
        cache = {"chat_title": TEST_CHAT_TITLE, "slug": slug, "windows": [
            {"ts": "2026-01-01T00:00:00+00:00", "reply_to": None,
             "context_before": [], "context_after": [], "user_reply": ["норм"]}
        ]}
        (tmp_path / f"style_cache_{slug}.json").write_text(_json.dumps(cache), encoding="utf-8")
        (tmp_path / f"style_profile_{slug}.md").write_text("full profile", encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        # Claude backend does not require compact profile
        eng = ReplyEngine(TEST_CHAT_TITLE, backend="claude")
        assert eng.profile_compact is None
