import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


TEST_CHAT_TITLE = "TestChat"


@pytest.fixture
def style_dir(tmp_path, monkeypatch):
    """Per-slug style_cache_<slug>.json + style_profile_<slug>.md in a tmp dir; chdir to it.

    Returns (tmp_path, chat_title) — pass chat_title to ReplyEngine(chat_title).
    """
    from tg_common import slugify
    slug = slugify(TEST_CHAT_TITLE)
    cache = {
        "chat_title": TEST_CHAT_TITLE,
        "slug": slug,
        "windows": [
            {
                "ts": "2026-01-01T00:00:00+00:00",
                "reply_to": {"from": "Alice", "text": "привіт"},
                "context_before": [{"from": "Alice", "text": "як справи"}],
                "context_after": [],
                "user_reply": ["норм", "збс"],
            },
            {
                "ts": "2026-01-02T00:00:00+00:00",
                "reply_to": None,
                "context_before": [{"from": "Bob", "text": "шо нового"}],
                "context_after": [],
                "user_reply": ["кал"],
            },
        ],
    }
    (tmp_path / f"style_cache_{slug}.json").write_text(json.dumps(cache), encoding="utf-8")
    (tmp_path / f"style_profile_{slug}.md").write_text(
        "# test profile\nReplies are short, Ukrainian with surzhyk.", encoding="utf-8"
    )
    (tmp_path / f"style_profile_{slug}_compact.md").write_text(
        "## Voice\n- lowercase\n- surzhyk\n## Examples\nBURST 1: hi → YOU: \"норм\"",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def reset_llm_state():
    """Reset llm.py module-level session state between tests."""
    import llm
    llm._sessions.clear()
    yield
    llm._sessions.clear()
