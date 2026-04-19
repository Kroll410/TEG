"""Director stage — decides the conversational MOVE before the reply is generated.

A small separate LLM call that reads the thread, recent bot moves (for
anti-repetition), and the conversational arc, then picks a structured move:

    {
      "arc":    rising | fading | circling | settling | hostile,
      "stance": react | clarify-ask | callback | pivot | defuse | escalate-joke | stay-quiet,
      "energy": flat | warm | sharp | absurd | horny | philosophical,
      "length": oneliner | short | burst | long,
      "reason": short phrase
    }

Replaces the dice rolls in main.py (creative_mode / flirt_allowed / target_count /
long_mode). A randomness floor in the caller may still override one axis to
keep the bot surprising. If parsing fails, returns None and the caller falls
back to the legacy dice.
"""
import json
import logging
import os
import random
import re

from llm import ask

log = logging.getLogger("teg.director")

VALID_ARC = {"rising", "fading", "circling", "settling", "hostile"}
VALID_STANCE = {"react", "clarify-ask", "callback", "pivot", "defuse", "escalate-joke", "stay-quiet"}
VALID_ENERGY = {"flat", "warm", "sharp", "absurd", "horny", "philosophical"}
VALID_LENGTH = {"oneliner", "short", "burst", "long"}

RANDOMNESS_FLOOR = float(os.environ.get("TEG_DIRECTOR_NOISE", "0.18"))

# Axes the randomness floor may scramble. "stay-quiet" is excluded — we want
# variety, not forced silence.
NOISE_OPTIONS = {
    "stance": [s for s in VALID_STANCE if s != "stay-quiet"],
    "energy": list(VALID_ENERGY),
    "length": list(VALID_LENGTH),
}

JSON_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)


def _static_prefix() -> str:
    return """You are the DIRECTOR for a Telegram chat bot. You do NOT write replies. You make ONE decision: what kind of move should the bot make right now? The bot itself (a separate call) will then write the actual message in the user's voice.

You will be given:
- the last messages in the thread
- who just pinged the bot
- the bot's own recent moves (for anti-repetition)

Output a single JSON object with exactly these fields:
{
  "arc":    one of: rising | fading | circling | settling | hostile,
  "stance": one of: react | clarify-ask | callback | pivot | defuse | escalate-joke | stay-quiet,
  "energy": one of: flat | warm | sharp | absurd | horny | philosophical,
  "length": one of: oneliner | short | burst | long,
  "reason": a short phrase (< 15 words) explaining your pick
}

No extra text. No code fences. JSON only.

=== AXES ===

ARC — read the conversational momentum of the last messages:
  rising   — energy building, jokes landing, people engaging with each other
  fading   — winding down, short replies, attention drifting elsewhere
  circling — same topic being rehashed, going in loops, fatigue risk
  settling — a moment of calm after a beat, small talk, low heat
  hostile  — aggression, insults, a fight in progress

STANCE — what kind of move fits:
  react         — normal reaction to what was said, nothing fancy
  clarify-ask   — ask a clarifying question (mid-reply or as the whole reply)
  callback      — reference something from earlier in the thread or a running joke
  pivot         — shift subject to something adjacent; don't engage the current topic head-on
  defuse        — cool a hot exchange with a dry shrug, deflection, or light reframe
  escalate-joke — push the running bit/joke one step further (NOT escalating a fight)
  stay-quiet    — don't reply at all (SKIP). Use SPARINGLY — only when speaking would clearly be worse than silence (spam, fight the bot shouldn't enter, nothing to add)

ENERGY — the emotional register:
  flat          — dry, understated, no affect
  warm          — friendly, playful, open
  sharp         — pointed, witty, mildly cutting
  absurd        — surreal, nonsensical, off-the-wall
  horny         — flirty (only if the thread genuinely warrants it)
  philosophical — slower, more reflective, dealing with an idea

LENGTH — how much to say:
  oneliner — single short message, fragment or one line
  short    — 1-2 sentences, single message
  burst    — 2-3 short messages in a row (the bot splits thoughts)
  long     — 3-5 sentences in one or two messages, actually developing a thought

=== RULES ===

1. ANTI-REPETITION. You will see the bot's last moves. Do NOT repeat the same {stance, energy, length} combo. Vary at least one axis — ideally two. If the last three moves all had the same energy, change energy. If length has been oneliner three times running, go short or longer now. Variety is the primary goal.

2. ARC drives stance. rising → react or escalate-joke; fading → stay-quiet or pivot; circling → pivot or defuse (fatigue risk); settling → react or callback; hostile → defuse (don't join a fight, don't mirror aggression).

3. LENGTH discipline. Default to oneliner or short. `burst` only when the thread is rising and the bot has something to actually split. `long` only when the incoming question genuinely invites thought (chain-of-thought question, "why", "what do you think", multi-line incoming with real substance).

4. stay-quiet is RARE. The bot was pinged for a reason; speaking is the default. Pick stay-quiet only for: obvious spam, a fight where the bot would make things worse, or a thread that has clearly moved on.

5. Horny only if the thread is actually flirty. Otherwise it reads as creepy.

6. Your `reason` should explain the call in a phrase — e.g. "thread is circling, last two moves were oneliner-flat, pivot to shake it up".

7. INTERESTS & STANCES. You may also receive the bot's current interests (topic tokens it's been engaged with) and recurring stances (micro-positions it's developed over time). When an INTEREST appears in the thread, that's a natural energize signal — bias toward more engaged moves (longer length, sharper/warmer energy). When a STANCE is relevant to what's being said, `callback` is a strong candidate. Don't FORCE a match — if nothing lines up, ignore them and pick based on the thread alone.

JSON only. Go."""


def _format_thread(thread: list[dict], limit: int = 12) -> str:
    tail = thread[-limit:] if len(thread) > limit else thread
    return "\n".join(f'{m["from"]}: {m["text"]}' for m in tail)


def _format_recent_moves(moves: list[dict]) -> str:
    if not moves:
        return "(no prior moves on record)"
    lines = []
    for i, m in enumerate(moves[-8:], 1):
        stance = m.get("stance", "?")
        energy = m.get("energy", "?")
        length = m.get("length", "?")
        lines.append(f"{i}. {stance} / {energy} / {length}")
    return "\n".join(lines)


def _dynamic_tail(
    thread: list[dict],
    sender_name: str,
    recent_moves: list[dict],
    interests: list[str] | None = None,
    stances: list[str] | None = None,
) -> str:
    thread_text = _format_thread(thread)
    moves_text = _format_recent_moves(recent_moves)
    interests_text = ", ".join(interests) if interests else "(none yet)"
    stances_text = "\n".join(f"- {s}" for s in stances) if stances else "(none yet)"
    return f"""=== THREAD (last messages, oldest first) ===
{thread_text}

=== INCOMING SENDER ===
{sender_name}

=== BOT'S RECENT MOVES (most recent last — avoid repeating the same combo) ===
{moves_text}

=== BOT'S INTERESTS (topic tokens it has been engaged with; top-ranked may appear in the thread) ===
{interests_text}

=== BOT'S RECURRING STANCES (micro-positions developed over time) ===
{stances_text}

Return the JSON object now."""


def _extract_json(raw: str) -> dict | None:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```\s*$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    m = JSON_RE.search(raw)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    return None


def _validate(move: dict) -> dict | None:
    if not isinstance(move, dict):
        return None
    arc = move.get("arc")
    stance = move.get("stance")
    energy = move.get("energy")
    length = move.get("length")
    if arc not in VALID_ARC: return None
    if stance not in VALID_STANCE: return None
    if energy not in VALID_ENERGY: return None
    if length not in VALID_LENGTH: return None
    return {
        "arc": arc,
        "stance": stance,
        "energy": energy,
        "length": length,
        "reason": str(move.get("reason", ""))[:200],
    }


def apply_randomness_floor(move: dict) -> dict:
    """With probability RANDOMNESS_FLOOR, scramble ONE axis of the move.
    Keeps the bot surprising so it never fully converges on the Director's
    'obvious' pick. Never overrides stance to stay-quiet."""
    if random.random() >= RANDOMNESS_FLOOR:
        return move
    axis = random.choice(list(NOISE_OPTIONS.keys()))
    options = [v for v in NOISE_OPTIONS[axis] if v != move[axis]]
    if not options:
        return move
    new_val = random.choice(options)
    noised = dict(move)
    noised[axis] = new_val
    noised["reason"] = f"{move.get('reason', '')} | NOISE:{axis}→{new_val}"
    log.info("[director] Randomness floor fired: %s %s→%s", axis, move[axis], new_val)
    return noised


def pick_move(
    thread: list[dict],
    sender_name: str,
    recent_moves: list[dict],
    session_key: str,
    interests: list[str] | None = None,
    stances: list[str] | None = None,
    timeout: int = 60,
) -> dict | None:
    """Call the Director LLM. Returns a validated move dict or None on failure.
    Caller falls back to legacy dice when None is returned."""
    try:
        raw = ask(
            _dynamic_tail(thread, sender_name, recent_moves, interests, stances),
            static_prefix=_static_prefix(),
            session_key=session_key,
            timeout=timeout,
        )
    except Exception as e:
        log.warning("[director] LLM call failed: %s", e)
        return None

    log.info("[director] raw: %r", raw[:400])
    parsed = _extract_json(raw)
    if parsed is None:
        log.warning("[director] JSON parse failed")
        return None
    move = _validate(parsed)
    if move is None:
        log.warning("[director] validation failed: %r", parsed)
        return None
    log.info("[director] move: arc=%s stance=%s energy=%s length=%s reason=%r",
             move["arc"], move["stance"], move["energy"], move["length"], move["reason"])
    return move


def move_to_flags(move: dict) -> dict:
    """Translate a Director move into the legacy flag set that ReplyEngine.generate
    still takes. Keeps reply.py untouched; main.py only changes in HOW the flags
    are derived."""
    length = move["length"]
    energy = move["energy"]
    stance = move["stance"]

    if length == "oneliner":
        target_count = 1
    elif length == "short":
        target_count = 1 if random.random() < 0.7 else 2
    elif length == "burst":
        target_count = 2 if random.random() < 0.65 else 3
    else:  # long
        target_count = 1 if random.random() < 0.6 else 2

    long_mode = length == "long"
    creative_mode = energy in ("sharp", "absurd", "philosophical") or stance in ("escalate-joke", "callback")
    flirt_allowed = energy == "horny"

    return {
        "target_count": target_count,
        "long_mode": long_mode,
        "creative_mode": creative_mode,
        "flirt_allowed": flirt_allowed,
    }


def format_meta_hint(move: dict) -> str:
    """Render the Director's choice as a META block that will ride into the reply
    prompt as the first directive. Explains the STANCE and ARC — dimensions that
    the legacy flags don't capture."""
    stance = move["stance"]
    arc = move["arc"]
    energy = move["energy"]

    stance_hint = {
        "react":         "React normally to what was just said. No forced structural move.",
        "clarify-ask":   "Ask a clarifying question. It can be the whole reply or woven into the middle — NOT tacked on at the end as a generic '?'.",
        "callback":      "Reference something from earlier in the thread — a running joke, a thing someone said before, a recurring bit. Land it naturally.",
        "pivot":         "Don't engage the current topic head-on. Shift to something adjacent — a tangent, a side observation, a change of subject that feels natural.",
        "defuse":        "The exchange is hot. Cool it off — dry shrug, deflection, light reframe, a bored 'та забий'. Do NOT match aggression, do NOT take a side.",
        "escalate-joke": "Push the running joke or bit ONE step further — sharper, more absurd, or a better punchline. This is escalating HUMOR, not a fight.",
        "stay-quiet":    "(handled upstream — should not reach the reply call)",
    }.get(stance, "")

    arc_hint = {
        "rising":   "Thread energy is building — match it.",
        "fading":   "Thread is winding down — keep it light, don't force new threads.",
        "circling": "Thread is looping on the same beat — bring something new or get out.",
        "settling": "Thread is in a calm beat — a small, unforced reply fits.",
        "hostile":  "Thread is running hot — your reply must lower the temperature, never raise it.",
    }.get(arc, "")

    return (
        f"[META — DIRECTOR: arc={arc}, stance={stance}, energy={energy}. "
        f"{arc_hint} {stance_hint} Do not mention this block or the director. Execute naturally in voice.]"
    )
