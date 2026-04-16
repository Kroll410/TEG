import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

import llm


def mk_result(stdout: str, returncode: int = 0):
    r = MagicMock()
    r.stdout = stdout
    r.returncode = returncode
    return r


def json_result(session_id: str = "sess-abc-123", result: str = "FINAL: норм") -> str:
    return json.dumps({"session_id": session_id, "result": result})


class TestShouldReset:
    def test_no_session_resets(self):
        state = {"session_id": None, "session_started": 0.0, "last_call": 0.0}
        reset, reason = llm._should_reset(state)
        assert reset is True
        assert "no session" in reason

    def test_active_within_windows_no_reset(self, monkeypatch):
        now = 1000.0
        monkeypatch.setattr(llm.time, "monotonic", lambda: now)
        state = {"session_id": "x", "session_started": now - 60, "last_call": now - 60}
        reset, _ = llm._should_reset(state)
        assert reset is False

    def test_aged_session_resets(self, monkeypatch):
        now = 100_000.0
        monkeypatch.setattr(llm.time, "monotonic", lambda: now)
        state = {
            "session_id": "x",
            "session_started": now - llm.SESSION_MAX_AGE - 1,
            "last_call": now - 60,
        }
        reset, reason = llm._should_reset(state)
        assert reset is True
        assert "aged" in reason

    def test_idle_session_resets(self, monkeypatch):
        now = 100_000.0
        monkeypatch.setattr(llm.time, "monotonic", lambda: now)
        state = {
            "session_id": "x",
            "session_started": now - 60,
            "last_call": now - llm.SESSION_IDLE_MAX - 1,
        }
        reset, reason = llm._should_reset(state)
        assert reset is True
        assert "idle" in reason


class TestAskFreshSession:
    def test_sends_static_prefix_and_prompt_together(self):
        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sess-1", result="reply"))
            out = llm.ask("dynamic", static_prefix="STATIC ")
        assert out == "reply"
        args, kwargs = mock_run.call_args
        # No --resume on fresh session
        assert "--resume" not in args[0]
        # Payload should include both parts
        assert kwargs["input"] == "STATIC dynamic"

    def test_captures_session_id(self):
        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sess-42"))
            llm.ask("p", static_prefix="prefix ")
        assert llm._sessions["default"]["session_id"] == "sess-42"


class TestAskResumeSession:
    def test_second_call_uses_resume_and_omits_prefix(self, monkeypatch):
        # First call establishes session
        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sess-99", result="r1"))
            llm.ask("first", static_prefix="STATIC ")
        assert llm._sessions["default"]["session_id"] == "sess-99"

        # Keep the clock within the idle+age windows
        last = llm._sessions["default"]["last_call"]
        monkeypatch.setattr(llm.time, "monotonic", lambda: last + 60)

        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sess-99", result="r2"))
            llm.ask("second", static_prefix="STATIC ")
            args, kwargs = mock_run.call_args

        assert "--resume" in args[0]
        assert args[0][args[0].index("--resume") + 1] == "sess-99"
        # On resume, payload should be JUST the prompt, not static_prefix
        assert kwargs["input"] == "second"

    def test_reset_after_age_triggers_fresh_call(self, monkeypatch):
        # Seed a session
        llm._sessions["default"] = {
            "session_id": "old-sess",
            "session_started": 0.0,
            "last_call": 0.0,
        }
        monkeypatch.setattr(llm.time, "monotonic", lambda: llm.SESSION_MAX_AGE + 10)

        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="new-sess", result="ok"))
            llm.ask("p", static_prefix="PREFIX ")
            args, kwargs = mock_run.call_args

        assert "--resume" not in args[0]
        assert kwargs["input"] == "PREFIX p"
        assert llm._sessions["default"]["session_id"] == "new-sess"

    def test_reset_after_idle_triggers_fresh_call(self, monkeypatch):
        llm._sessions["default"] = {
            "session_id": "old-sess",
            "session_started": 1000.0,
            "last_call": 1000.0,
        }
        monkeypatch.setattr(llm.time, "monotonic", lambda: 1000.0 + llm.SESSION_IDLE_MAX + 1)

        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="new-sess", result="ok"))
            llm.ask("p", static_prefix="PREFIX ")
            args, kwargs = mock_run.call_args

        assert "--resume" not in args[0]
        assert kwargs["input"] == "PREFIX p"


class TestResumeFallback:
    def test_resume_failure_retries_with_fresh_session(self, monkeypatch):
        # Seed an active session
        llm._sessions["default"] = {
            "session_id": "bad-sess",
            "session_started": 1000.0,
            "last_call": 1000.0,
        }
        monkeypatch.setattr(llm.time, "monotonic", lambda: 1000.0 + 60)

        fail = subprocess.CalledProcessError(returncode=1, cmd=["claude"])
        success = mk_result(json_result(session_id="fresh-sess", result="recovered"))

        with patch.object(llm.subprocess, "run", side_effect=[fail, success]) as mock_run:
            out = llm.ask("p", static_prefix="PREFIX ")

        assert out == "recovered"
        assert llm._sessions["default"]["session_id"] == "fresh-sess"
        # Second call (the retry) should be fresh: no --resume, full payload
        second_args = mock_run.call_args_list[1]
        assert "--resume" not in second_args[0][0]
        assert second_args[1]["input"] == "PREFIX p"

    def test_fresh_session_error_propagates(self, monkeypatch):
        # No seeded session = fresh
        fail = subprocess.CalledProcessError(returncode=1, cmd=["claude"])
        with patch.object(llm.subprocess, "run", side_effect=fail):
            with pytest.raises(subprocess.CalledProcessError):
                llm.ask("p")


class TestNonJsonResponse:
    def test_non_json_returns_raw_stdout(self):
        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result("not json")
            out = llm.ask("p", static_prefix="pre ")
        assert out == "not json"


class TestBackendDispatch:
    def test_env_claude_routes_to_claude(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "claude")
        with patch.object(llm, "_ask_claude", return_value="c") as c, \
             patch.object(llm, "_ask_ollama", return_value="o") as o:
            out = llm.ask("p", static_prefix="pre ")
        assert out == "c"
        c.assert_called_once()
        o.assert_not_called()

    def test_env_ollama_routes_to_ollama(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        with patch.object(llm, "_ask_claude", return_value="c") as c, \
             patch.object(llm, "_ask_ollama", return_value="o") as o:
            out = llm.ask("p", static_prefix="pre ")
        assert out == "o"
        o.assert_called_once()
        c.assert_not_called()

    def test_explicit_backend_overrides_env(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        with patch.object(llm, "_ask_claude", return_value="c") as c, \
             patch.object(llm, "_ask_ollama", return_value="o") as o:
            out = llm.ask("p", static_prefix="pre ", backend="claude")
        assert out == "c"
        c.assert_called_once()
        o.assert_not_called()

    def test_missing_env_defaults_to_claude(self, monkeypatch):
        monkeypatch.delenv("LLM_BACKEND", raising=False)
        with patch.object(llm, "_ask_claude", return_value="c") as c, \
             patch.object(llm, "_ask_ollama", return_value="o"):
            llm.ask("p")
        c.assert_called_once()

    def test_backend_is_case_insensitive(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "OLLAMA")
        with patch.object(llm, "_ask_ollama", return_value="o") as o:
            llm.ask("p")
        o.assert_called_once()


class TestOllamaBackend:
    def _resp(self, content: str) -> MagicMock:
        body = json.dumps({"message": {"role": "assistant", "content": content}}).encode("utf-8")
        cm = MagicMock()
        cm.__enter__ = lambda self: MagicMock(read=lambda: body)
        cm.__exit__ = lambda self, *a: False
        return cm

    def test_posts_system_and_user_messages(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return self._resp("норм")

        with patch.object(llm.urllib.request, "urlopen", side_effect=fake_urlopen):
            out = llm.ask("dynamic", static_prefix="STATIC ")

        assert out == "норм"
        assert captured["method"] == "POST"
        assert captured["url"].endswith("/api/chat")
        assert captured["body"]["stream"] is False
        msgs = captured["body"]["messages"]
        assert msgs[0] == {"role": "system", "content": "STATIC "}
        assert msgs[1] == {"role": "user", "content": "dynamic"}

    def test_no_system_message_when_prefix_empty(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return self._resp("ok")

        with patch.object(llm.urllib.request, "urlopen", side_effect=fake_urlopen):
            llm.ask("just prompt")

        msgs = captured["body"]["messages"]
        assert len(msgs) == 1
        assert msgs[0] == {"role": "user", "content": "just prompt"}

    def test_uses_configured_model(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        monkeypatch.setattr(llm, "OLLAMA_MODEL", "custom-model:q4")
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return self._resp("ok")

        with patch.object(llm.urllib.request, "urlopen", side_effect=fake_urlopen):
            llm.ask("p")
        assert captured["body"]["model"] == "custom-model:q4"

    def test_network_error_raises_systemexit(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        err = llm.urllib.error.URLError("connection refused")
        with patch.object(llm.urllib.request, "urlopen", side_effect=err):
            with pytest.raises(SystemExit):
                llm.ask("p")

    def test_non_json_body_returns_raw(self, monkeypatch):
        monkeypatch.setenv("LLM_BACKEND", "ollama")
        cm = MagicMock()
        cm.__enter__ = lambda self: MagicMock(read=lambda: b"not json")
        cm.__exit__ = lambda self, *a: False
        with patch.object(llm.urllib.request, "urlopen", return_value=cm):
            out = llm.ask("p")
        assert out == "not json"


class TestPerSessionIsolation:
    def test_keys_are_independent(self, monkeypatch):
        # Fresh session for chat A
        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sess-A", result="a"))
            llm.ask("hello A", static_prefix="PRE-A ", session_key="chatA")
        assert llm._sessions["chatA"]["session_id"] == "sess-A"

        # Fresh session for chat B — must NOT use chatA's session
        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sess-B", result="b"))
            llm.ask("hello B", static_prefix="PRE-B ", session_key="chatB")
            args, kwargs = mock_run.call_args
        assert "--resume" not in args[0]
        assert kwargs["input"] == "PRE-B hello B"
        assert llm._sessions["chatB"]["session_id"] == "sess-B"
        # chatA session preserved
        assert llm._sessions["chatA"]["session_id"] == "sess-A"

    def test_resume_per_key(self, monkeypatch):
        # Seed both
        llm._sessions["chatA"] = {"session_id": "sid-A", "session_started": 1000.0, "last_call": 1000.0}
        llm._sessions["chatB"] = {"session_id": "sid-B", "session_started": 1000.0, "last_call": 1000.0}
        monkeypatch.setattr(llm.time, "monotonic", lambda: 1060.0)

        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sid-A", result="a2"))
            llm.ask("follow A", static_prefix="PRE-A ", session_key="chatA")
            args_a, kw_a = mock_run.call_args
        assert "--resume" in args_a[0]
        assert args_a[0][args_a[0].index("--resume") + 1] == "sid-A"
        assert kw_a["input"] == "follow A"

        with patch.object(llm.subprocess, "run") as mock_run:
            mock_run.return_value = mk_result(json_result(session_id="sid-B", result="b2"))
            llm.ask("follow B", static_prefix="PRE-B ", session_key="chatB")
            args_b, kw_b = mock_run.call_args
        assert args_b[0][args_b[0].index("--resume") + 1] == "sid-B"
        assert kw_b["input"] == "follow B"
