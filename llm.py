"""Dispatcher for non-interactive LLM calls.

Selects backend via LLM_BACKEND env var (claude | ollama). Both return the
model's text response as a stripped string, so callers don't care which was used.

--- Claude backend ---
Wraps the `claude` CLI. Uses the user's existing Claude Code auth.
Per-key sessions via `--resume` so the static prefix (style profile + rules) is
sent only once per session. A session is reset when either:
  - it has been alive for SESSION_MAX_AGE (4h), or
  - SESSION_IDLE_MAX (10min) has passed since the last call.

--- Ollama backend ---
Posts to a local Ollama HTTP server (default http://localhost:11434). Ollama
handles KV cache reuse implicitly when the system-message prefix is byte-identical
across calls, so no session bookkeeping is needed on our side.
"""
import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request

SESSION_MAX_AGE = 4 * 60 * 60
SESSION_IDLE_MAX = 15 * 60

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct-q4_K_M")
CLAUDE_MODEL = os.environ.get("LLM_CLAUDE_MODEL", "sonnet")

log = logging.getLogger("teg.llm")

_CLAUDE_BIN = shutil.which("claude")

_sessions: dict[str, dict] = {}


def _current_backend(override: str | None) -> str:
    return (override or os.environ.get("LLM_BACKEND", "claude")).lower()


def ask(
    prompt: str,
    *,
    static_prefix: str = "",
    model: str | None = None,
    timeout: int = 180,
    session_key: str = "default",
    backend: str | None = None,
) -> str:
    """Send a prompt to the selected backend and return the text response.

    `static_prefix` is the stable context (profile, rules). On Claude, a fresh
    session sees `static_prefix + prompt`; a resumed session sees just `prompt`.
    On Ollama, `static_prefix` becomes the system message and `prompt` the user
    message — the server caches the KV for byte-identical system prefixes.

    `backend` overrides the LLM_BACKEND env var for a single call (used by
    compress_profile.py which wants Claude regardless of runtime config).
    """
    chosen = _current_backend(backend)
    if chosen == "ollama":
        return _ask_ollama(prompt, static_prefix=static_prefix, timeout=timeout)
    return _ask_claude(
        prompt,
        static_prefix=static_prefix,
        model=model or CLAUDE_MODEL,
        timeout=timeout,
        session_key=session_key,
    )


# ---------------- Claude backend ----------------


def _get_state(key: str) -> dict:
    state = _sessions.get(key)
    if state is None:
        state = {"session_id": None, "session_started": 0.0, "last_call": 0.0}
        _sessions[key] = state
    return state


def reset_sessions(prefix: str) -> int:
    """Drop all Claude sessions whose key starts with `prefix`. Next call on
    each key will start a fresh session (no --resume, full static prefix)."""
    keys = [k for k in _sessions if k.startswith(prefix)]
    for k in keys:
        del _sessions[k]
    return len(keys)


def _should_reset(state: dict) -> tuple[bool, str]:
    if state["session_id"] is None:
        return True, "no session"
    now = time.monotonic()
    if now - state["session_started"] >= SESSION_MAX_AGE:
        return True, f"session aged {(now - state['session_started']) / 60:.0f}min"
    if now - state["last_call"] >= SESSION_IDLE_MAX:
        return True, f"idle {(now - state['last_call']) / 60:.0f}min"
    return False, ""


def _ask_claude(
    prompt: str,
    *,
    static_prefix: str,
    model: str,
    timeout: int,
    session_key: str,
) -> str:
    if not _CLAUDE_BIN:
        raise SystemExit("`claude` CLI not found in PATH. Install Claude Code first.")

    state = _get_state(session_key)
    reset, reason = _should_reset(state)
    now = time.monotonic()

    args = [_CLAUDE_BIN, "-p", "--tools", "", "--model", model, "--output-format", "json"]
    if reset:
        state["session_id"] = None
        state["session_started"] = now
        payload = (static_prefix + prompt) if static_prefix else prompt
        log.info("[claude:%s] Fresh session (%s), full prompt (%d chars)",
                 session_key, reason, len(payload))
    else:
        args += ["--resume", state["session_id"]]
        payload = prompt
        log.info("[claude:%s] Resuming session %s, tail only (%d chars)",
                 session_key, state["session_id"][:8], len(payload))

    try:
        result = subprocess.run(
            args,
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=True,
        )
    except subprocess.CalledProcessError as e:
        stderr_tail = (e.stderr or "").strip()[-1200:]
        stdout_tail = (e.stdout or "").strip()[-600:]
        log.warning("[claude:%s] CLI exit=%d (fresh=%s) stderr=%r stdout=%r",
                    session_key, e.returncode, reset, stderr_tail, stdout_tail)
        if not reset and state["session_id"] is not None:
            log.warning("[claude:%s] Resume failed (%s), retrying with fresh session",
                        session_key, e.returncode)
            state["session_id"] = None
            state["session_started"] = now
            fresh_args = [_CLAUDE_BIN, "-p", "--tools", "", "--model", model, "--output-format", "json"]
            fresh_payload = (static_prefix + prompt) if static_prefix else prompt
            try:
                result = subprocess.run(
                    fresh_args,
                    input=fresh_payload,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=timeout,
                    check=True,
                )
            except subprocess.CalledProcessError as e2:
                log.warning("[claude:%s] Fresh retry also failed: exit=%d stderr=%r stdout=%r",
                            session_key, e2.returncode,
                            (e2.stderr or "").strip()[-1200:],
                            (e2.stdout or "").strip()[-600:])
                raise
        else:
            raise

    state["last_call"] = now
    stdout = result.stdout.strip()

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        log.warning("[claude:%s] response was not valid JSON, returning raw stdout", session_key)
        return stdout

    new_sid = data.get("session_id")
    if new_sid:
        state["session_id"] = new_sid
    return (data.get("result") or "").strip()


# ---------------- Ollama backend ----------------


def _ask_ollama(prompt: str, *, static_prefix: str, timeout: int) -> str:
    messages = []
    if static_prefix:
        messages.append({"role": "system", "content": static_prefix})
    messages.append({"role": "user", "content": prompt})

    body = json.dumps({
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.8,
            "num_predict": 256,
        },
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{OLLAMA_HOST}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    log.info("[ollama] model=%s prompt=%d chars, prefix=%d chars",
             OLLAMA_MODEL, len(prompt), len(static_prefix))

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.URLError as e:
        raise SystemExit(
            f"Ollama request failed: {e}. Is the server running at {OLLAMA_HOST}?"
        ) from e

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("[ollama] response was not valid JSON, returning raw body")
        return raw.strip()

    content = (data.get("message") or {}).get("content", "")
    return content.strip()
