"""Phase 2 — per-persona interests & recurring stances.

Persistent state that gives the Director something to drift toward over weeks,
not just flat per-call logic. Two layers:

  INTERESTS — token counts accumulated from every sent reply. Zero LLM cost.
              Decays 1.5% per day so old fixations fade. When an interest
              token reappears in a thread, the Director gets a signal to
              ENERGIZE (bias to longer length / sharper energy).

  STANCES   — 3-8 short micro-positions distilled by an LLM pass over the
              bot's recent replies. Triggered every N replies. Structured
              observations like "keeps teasing ivan about his gym" — the
              Director uses them to pick CALLBACK when relevant.

Data file: `interests_<persona_slug>.json`. One per persona (not per chat),
keyed on `persona.origin_slug`, matching how memory and style profiles are
organized.
"""
import json
import logging
import os
import re
import threading
from datetime import datetime, timezone

from llm import ask
from reply import tokenize

log = logging.getLogger("teg.interests")

STANCE_DISTILL_EVERY = int(os.environ.get("TEG_STANCE_EVERY", "25"))
HISTORY_CAP = 100
TOKEN_CAP = 150
INTEREST_TOP_K = 10
STANCE_MAX = 8
DECAY_PER_DAY = 0.985  # ~1.5% daily decay on token counts
DISTILL_MIN_HISTORY = 5

_file_locks: dict[str, threading.Lock] = {}
_distill_locks: dict[str, threading.Lock] = {}


def _lock_for(slug: str, pool: dict) -> threading.Lock:
    lock = pool.get(slug)
    if lock is None:
        lock = threading.Lock()
        pool[slug] = lock
    return lock


def _path(slug: str) -> str:
    return f"interests_{slug}.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty() -> dict:
    return {"tokens": {}, "stances": [], "history": [], "replies_since_distill": 0}


def load(slug: str) -> dict:
    path = _path(slug)
    if not os.path.exists(path):
        return _empty()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        for k, v in _empty().items():
            data.setdefault(k, v)
        return data
    except Exception as e:
        log.warning("[%s] interests load failed (%s) — starting empty", slug, e)
        return _empty()


def save(slug: str, data: dict) -> None:
    try:
        with open(_path(slug), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("[%s] interests save failed: %s", slug, e)


def _apply_decay(tokens: dict, now: datetime) -> None:
    to_drop = []
    for tok, meta in tokens.items():
        last = meta.get("last_seen")
        if not last:
            continue
        try:
            dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
        except Exception:
            continue
        days = max(0.0, (now - dt).total_seconds() / 86400.0)
        if days > 0:
            meta["count"] = meta.get("count", 0) * (DECAY_PER_DAY ** days)
        if meta["count"] < 0.5:
            to_drop.append(tok)
    for tok in to_drop:
        del tokens[tok]


def _cap_tokens(tokens: dict) -> None:
    if len(tokens) <= TOKEN_CAP:
        return
    sorted_toks = sorted(tokens.items(), key=lambda kv: kv[1].get("count", 0), reverse=True)
    tokens.clear()
    tokens.update(dict(sorted_toks[:TOKEN_CAP]))


def update_from_reply(slug: str, reply_text: str, incoming_text: str, sender_name: str = "") -> None:
    """Bump token counts from the bot's reply (weight 1.0) and the incoming
    message it was responding to (weight 0.3). Append to history (capped at
    HISTORY_CAP). Thread-safe per slug via a file-level lock."""
    with _lock_for(slug, _file_locks):
        data = load(slug)
        now_dt = datetime.now(timezone.utc)
        now = _now_iso()

        _apply_decay(data["tokens"], now_dt)

        for tok in tokenize(reply_text):
            meta = data["tokens"].setdefault(tok, {"count": 0, "last_seen": now})
            meta["count"] = meta.get("count", 0) + 1.0
            meta["last_seen"] = now
        for tok in tokenize(incoming_text):
            meta = data["tokens"].setdefault(tok, {"count": 0, "last_seen": now})
            meta["count"] = meta.get("count", 0) + 0.3
            meta["last_seen"] = now

        _cap_tokens(data["tokens"])

        data["history"].append({
            "ts": now,
            "sender": sender_name,
            "incoming": (incoming_text or "")[:300],
            "reply": (reply_text or "")[:500],
        })
        if len(data["history"]) > HISTORY_CAP:
            data["history"] = data["history"][-HISTORY_CAP:]
        data["replies_since_distill"] = data.get("replies_since_distill", 0) + 1

        save(slug, data)


def top_interests(slug: str, thread_text: str = "", limit: int = INTEREST_TOP_K) -> list[str]:
    """Top K interest tokens. Tokens that ALSO appear in the thread text get
    a 5x score boost so relevant interests bubble up for the Director."""
    data = load(slug)
    tokens = data.get("tokens", {})
    if not tokens:
        return []
    thread_toks = tokenize(thread_text) if thread_text else set()

    def score(item):
        tok, meta = item
        c = meta.get("count", 0)
        if tok in thread_toks:
            c *= 5
        return c

    ranked = sorted(tokens.items(), key=score, reverse=True)
    return [tok for tok, _ in ranked[:limit]]


def get_stances(slug: str) -> list[str]:
    data = load(slug)
    return [s.get("text", "") for s in data.get("stances", []) if s.get("text")]


def should_distill(slug: str) -> bool:
    data = load(slug)
    if data.get("replies_since_distill", 0) < STANCE_DISTILL_EVERY:
        return False
    if len(data.get("history", [])) < DISTILL_MIN_HISTORY:
        return False
    return True


DISTILL_STATIC_PREFIX = """You are distilling RECURRING STANCES for a chatbot personality based on their recent replies.

A STANCE is a short observation about a recurring micro-position, bit, opinion, or relationship the bot has developed in conversation. It is NOT a one-time reaction. It IS a pattern that repeats.

Good stance examples:
- "keeps teasing ivan about his startup"
- "grumbles whenever crypto comes up"
- "soft spot for 90s ukrainian rock"
- "rolls eyes at political takes"
- "always flirts back with olena"

Bad stances (generic, one-shot, or feelings):
- "is sarcastic"  (too generic — that's personality)
- "said something funny once"  (one-shot, not recurring)
- "was angry yesterday"  (a feeling, not a pattern)

You will receive:
- CURRENT STANCES: list we already have (preserve these UNLESS recent history contradicts them)
- RECENT REPLIES: the bot's last messages with what they responded to

Output an UPDATED list of 3-8 stances. Preserve stances still supported. Drop stances that no longer show up. Add new stances the recent history clearly supports.

Output ONLY a JSON array of short strings. No extra text, no code fences.

Example output:
["keeps teasing ivan about the gym", "grumbles about crypto", "soft on 90s rock"]
"""


def _parse_stance_array(raw: str) -> list[str] | None:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```\s*$", "", raw)
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if m:
        raw = m.group(0)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list):
        return None
    out = []
    for s in parsed:
        if isinstance(s, str) and s.strip():
            out.append(s.strip()[:200])
        if len(out) >= STANCE_MAX:
            break
    return out


def distill_stances(slug: str, timeout: int = 90) -> list[str] | None:
    """Run the distiller synchronously. Returns the new stance list or None.
    Callers should run this in a background thread/task — it makes one LLM
    call. Uses a per-slug lock so only one distiller runs at a time."""
    lock = _lock_for(slug, _distill_locks)
    if not lock.acquire(blocking=False):
        log.info("[%s] distill already in progress — skipping", slug)
        return None
    try:
        data = load(slug)
        history = data.get("history", [])[-40:]
        if len(history) < DISTILL_MIN_HISTORY:
            log.info("[%s] distill skipped: history=%d < %d",
                     slug, len(history), DISTILL_MIN_HISTORY)
            return None

        with _lock_for(slug, _file_locks):
            data = load(slug)
            data["replies_since_distill"] = 0
            save(slug, data)

        current = get_stances(slug)
        history_text = "\n".join(
            f"[from={h.get('sender','?')}] IN: {h.get('incoming','')}\nOUT: {h.get('reply','')}"
            for h in history
        )
        current_text = "\n".join(f"- {s}" for s in current) if current else "(no stances yet)"
        prompt = (
            f"=== CURRENT STANCES ===\n{current_text}\n\n"
            f"=== RECENT REPLIES ===\n{history_text}\n\n"
            f"Return the updated JSON array now."
        )

        try:
            raw = ask(
                prompt,
                static_prefix=DISTILL_STATIC_PREFIX,
                session_key=f"distill_{slug}",
                timeout=timeout,
            )
        except Exception as e:
            log.warning("[%s] distiller LLM failed: %s", slug, e)
            return None

        log.info("[%s] distiller raw: %r", slug, raw[:400])
        stances = _parse_stance_array(raw)
        if stances is None:
            log.warning("[%s] distiller JSON parse failed", slug)
            return None

        now = _now_iso()
        with _lock_for(slug, _file_locks):
            data = load(slug)
            data["stances"] = [{"text": s, "added": now} for s in stances]
            data["stances_updated"] = now
            save(slug, data)

        log.info("[%s] distiller produced %d stance(s): %s", slug, len(stances), stances)
        return stances
    finally:
        lock.release()
