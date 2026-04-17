import asyncio
import json
import logging
import os
import random
import re
import time
from io import BytesIO

from telethon import events
from telethon.errors.rpcbaseerrors import BadRequestError
from telethon.tl.types import (
    DocumentAttributeAnimated,
    DocumentAttributeVideo,
    MessageEntityMention,
    MessageEntityMentionName,
)

from llm import reset_sessions
from reply import ReplyEngine, tokenize
from tg_common import MY_USERNAME, TARGET_CHAT_TITLES, make_client, resolve_target_chat, slugify
from vision import VISION_ENABLED, describe_image

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

THREAD_LOOKBACK = 10
BOT_EMOJI = "🤖"
ESCALATION_WINDOW = 900
CREATIVE_CHANCE = 0.33
FLIRT_CHANCE = 0.25
JAILBREAK_CHANCE = 0.15
MSG_COUNT_WEIGHTS = [(1, 0.60), (2, 0.30), (3, 0.10)]
OWN_CONTEXT_N = 10
FATIGUE_WINDOW = 12
FATIGUE_OVERLAP_THRESHOLD = 7
FATIGUE_WARN_TTL = 600
COOLDOWN_SECONDS = 300
DIRECTIVE_DEFAULT_TTL = 3600
DIRECTIVE_TTL_RE = re.compile(r"^\s*for\s+(\d+)\s*([smh])\b\s+(.+)", re.IGNORECASE | re.DOTALL)
DIRECTIVE_CLEAR_WORDS = {"clear", "reset", "clear all", "забудь", "сброс"}
ACTION_SAY_RE = re.compile(
    r"^(?:say|tell|скажи|напиши|напишы|скажы)\s+(.+)",
    re.IGNORECASE | re.DOTALL,
)
ACTION_REMIND_RE = re.compile(
    r"^(?:remind(?:\s+me)?|нагадай|напомни)\s+(.+)",
    re.IGNORECASE | re.DOTALL,
)
ACTION_TIME_RE = re.compile(
    r"^(?:in|через|за)\s+(\d+)\s*(s|m|h|sec|min|hour|с|сек|м|мин|хв|хвилин|год|ч|час|часов)\b[,:\s]*(.*)",
    re.IGNORECASE | re.DOTALL,
)
ACTION_UNIT_SECS = {
    "s": 1, "sec": 1, "с": 1, "сек": 1,
    "m": 60, "min": 60, "м": 60, "мин": 60, "хв": 60, "хвилин": 60,
    "h": 3600, "hour": 3600, "год": 3600, "ч": 3600, "час": 3600, "часов": 3600,
}

FORGET_CONTEXT_PHRASES = (
    "забудь контекст", "забудь всьо", "забудь все", "забудь всё",
    "забудь все що було", "забудь всё что было",
    "забудь шо було", "забудь що було",
    "амнезія", "амнезия", "amnesia",
    "forget context", "forget everything", "forget it all",
    "wipe context", "wipe memory", "reset context", "reset memory",
    "обнули контекст", "обнули память", "обнули пам'ять",
    "скинь контекст", "скинь пам'ять", "скинь память",
    "очисти контекст", "очисти пам'ять", "очисти память",
    "стерти пам'ять", "стерти память", "стерти контекст",
)
FORGET_ACK_TONES = [
    "dry-blank — single fragment of deletion ('стер', 'забув', 'чисто в голові')",
    "relieved — like you're glad to forget ('фух, голова чиста', 'ох, все чисто')",
    "sarcastic — as if it was annoying anyway ('нарешті, стер', 'давно пора було')",
    "deadpan — matter-of-fact ('все, зачистив', 'памʼять чиста', 'контекст здох')",
    "shrug — whatever ('ну ок, забув', 'лану, стер')",
    "surzhyk-flat — mixed register ('все, забил нахуй', 'ок, стер')",
]

MEMORY_REMEMBER_RE = re.compile(
    r"^\s*(?:remember(?:\s+that)?|memorize|запам[\'ʼ’]ятай(?:\s+що)?|запомни(?:\s+что)?|note\s+that)\b[:,\s]+(.+)",
    re.IGNORECASE | re.DOTALL,
)
MEMORY_FORGET_RE = re.compile(
    r"^\s*(?:forget\s+(?:that|about)|забудь\s+(?:що|шо|про))\b[:,\s]+(.+)",
    re.IGNORECASE | re.DOTALL,
)
MEMORY_CLEAR_ALL_TOKENS = {"all", "everything", "все", "всё", "всьо", "усе", "усі факти"}
MEMORY_ACK_TONES_ADD = [
    "dry-logged — short like you noted it ('записав', 'запамʼятав', 'в голові')",
    "deadpan — flat ('ок, буду знати', 'принято до уваги', 'засвоїв')",
    "sarcastic-compliant — mock-serious ('так точно, внесено в архів', 'записав у блокнотик')",
    "casual — friendly ('ок, буду памʼятати', 'лан, запишу')",
    "surzhyk-flat — mixed register ('ок, вже в башці', 'лан, зарубав на носу')",
]
MEMORY_ACK_TONES_REMOVE = [
    "dry-erased — single fragment ('стер', 'викинув', 'нема')",
    "deadpan — matter-of-fact ('ок, забув', 'видалив з памʼяті')",
    "sarcastic — light mockery ('нарешті, забув', 'так і думав, непотріб')",
    "casual — warm ('ок, забув про це', 'лан, викинув')",
    "surzhyk-flat — mixed ('все, стер нахуй', 'забил на це')",
]

SELF_LOOP_OWN_WINDOW = 10
SELF_LOOP_TOKEN_MIN_SHARE = 5
SELF_LOOP_MIN_SHARED_TOKENS = 2

LATEST_CHANGES_BULLETS = (
    "прокидається з чистою головою після 5 хв тиші (новий клодовий сеанс)",
    "дзеркалить настрій треду і підсилює його — грубо стає ще грубіше, ласково ще ласкавіше",
    "забуває контекст на команду ('забудь контекст', 'амнезія', 'forget context')",
    "сам себе забуває коли 10 останніх своїх повідомлень крутяться на одній темі",
    "запамʼятовує факти про людей — 'запамʼятай що я ненавиджу котів' і воно осідає",
    "забуває ці факти на 'забудь про Х' / 'forget about X'",
)


def is_forget_context_trigger(text: str) -> bool:
    if not text:
        return False
    t = text.lower()
    t = re.sub(rf"@{re.escape(MY_USERNAME)}\b", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+", " ", t).strip(" ,.!?;:—-")
    if not t or len(t) > 100:
        return False
    return any(phrase in t for phrase in FORGET_CONTEXT_PHRASES)


def parse_memory_action(text: str) -> tuple[str, str] | None:
    """Detect a remember/forget-fact command. Returns (action, content) or None."""
    body = (text or "").strip()
    if not body:
        return None
    body = re.sub(rf"@{re.escape(MY_USERNAME)}\b", "", body, flags=re.IGNORECASE).strip()
    m = MEMORY_REMEMBER_RE.match(body)
    if m:
        return "remember", m.group(1).strip()
    m = MEMORY_FORGET_RE.match(body)
    if m:
        return "forget", m.group(1).strip()
    return None


def detect_self_loop(own_msgs: list[dict]) -> bool:
    """True when bot's last ~10 own messages cluster on a shared topic
    (same tokens recur across most of them)."""
    if len(own_msgs) < SELF_LOOP_OWN_WINDOW:
        return False
    window = own_msgs[-SELF_LOOP_OWN_WINDOW:]
    counts: dict[str, int] = {}
    for m in window:
        for tok in tokenize(m["text"]):
            counts[tok] = counts.get(tok, 0) + 1
    shared = sum(1 for c in counts.values() if c >= SELF_LOOP_TOKEN_MIN_SHARE)
    return shared >= SELF_LOOP_MIN_SHARED_TOKENS


def _memory_path(slug: str) -> str:
    return f"memory_{slug}.json"


def load_memory(slug: str) -> dict:
    path = _memory_path(slug)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log.warning("[%s] memory load failed (%s) — starting empty", slug, e)
        return {}


def save_memory(slug: str, data: dict) -> None:
    try:
        with open(_memory_path(slug), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("[%s] memory save failed: %s", slug, e)


def _memory_key(name: str) -> str:
    return slugify(name) or (name or "").lower() or "anon"


def add_fact(slug: str, person_name: str, fact: str) -> int:
    fact = (fact or "").strip()
    if not fact:
        return 0
    data = load_memory(slug)
    key = _memory_key(person_name)
    entry = data.get(key) or {"display": person_name, "facts": []}
    entry["display"] = person_name
    if fact not in entry["facts"]:
        entry["facts"].append(fact)
    data[key] = entry
    save_memory(slug, data)
    return len(entry["facts"])


def remove_facts(slug: str, person_name: str, query: str) -> int:
    data = load_memory(slug)
    key = _memory_key(person_name)
    entry = data.get(key)
    if not entry:
        return 0
    facts = entry.get("facts", [])
    q = (query or "").strip().lower()
    if not q or q in MEMORY_CLEAR_ALL_TOKENS:
        removed = len(facts)
        entry["facts"] = []
    else:
        before = len(facts)
        entry["facts"] = [f for f in facts if q not in f.lower()]
        removed = before - len(entry["facts"])
    if entry["facts"]:
        data[key] = entry
    else:
        data.pop(key, None)
    save_memory(slug, data)
    return removed


def format_facts_for_prompt(slug: str, thread: list[dict], sender_name: str) -> str:
    data = load_memory(slug)
    if not data:
        return ""
    names_seen = {sender_name}
    for m in thread:
        names_seen.add(m.get("from", ""))
    lines = []
    for name in names_seen:
        if not name:
            continue
        entry = data.get(_memory_key(name))
        if not entry or not entry.get("facts"):
            continue
        facts_joined = "; ".join(entry["facts"])
        display = entry.get("display", name)
        lines.append(f"- {display}: {facts_joined}")
    return "\n".join(lines)


def parse_action(text: str) -> dict | None:
    """Detect a 'say' or 'remind' action directive.
    Returns {'type': 'say'|'remind', 'delay_s': int, 'content': str} or None."""
    body = (text or "").strip()
    m = ACTION_REMIND_RE.match(body)
    if m:
        rest = m.group(1).strip()
        t = ACTION_TIME_RE.match(rest)
        if t:
            n, unit, content = int(t.group(1)), t.group(2).lower(), t.group(3).strip()
            return {"type": "remind", "delay_s": n * ACTION_UNIT_SECS.get(unit, 60), "content": content}
        return {"type": "remind", "delay_s": 0, "content": rest}
    m = ACTION_SAY_RE.match(body)
    if m:
        rest = m.group(1).strip()
        t = ACTION_TIME_RE.match(rest)
        if t:
            n, unit, content = int(t.group(1)), t.group(2).lower(), t.group(3).strip()
            return {"type": "say", "delay_s": n * ACTION_UNIT_SECS.get(unit, 60), "content": content}
        return {"type": "say", "delay_s": 0, "content": rest}
    return None
DIRECTIVE_ACK_TONES = [
    "dry/curt — a single word or two, zero emotion ('ок', 'ясно', 'угу', 'принято', 'добре', 'ладно')",
    "resigned/begrudging — like you're tired of being told ('ну ладно', 'оке, раз просиш', 'блять ну добре')",
    "sarcastic-playful — mock-obedient tone ('слухаюсь, пане', 'єсть, командір', 'як скажеш, босе', 'так точно')",
    "deadpan-affirmative — just confirm, flat ('буде зроблено', 'приймаю', 'записав', 'понятно')",
    "casual-agreeable — friendly, quick ('та ок', 'договорились', 'ок, поняв')",
    "ironic-compliant — you clearly think this is unnecessary but you'll comply ('ладно, постараюсь', 'ок, лагідніше буду', 'ну окей')",
    "mock-formal — overly polite in a cheeky way ('вас понял, прийом', 'з повагою, слухаюсь')",
    "surzhyk-grumble — one word in Russian+Ukrainian mix ('ладна', 'понял, шо вже')",
]
DIRECTIVE_ACK_CLEAR_TONES = [
    "dry-blank — single phrase of deletion ('стер', 'забув', 'чисто')",
    "relieved — like you're glad to forget ('фух, забув', 'ок, голова чиста')",
    "sarcastic — as if the directives were annoying ('нарешті, стер')",
    "deadpan — matter-of-fact ('все, зачистив', 'памʼять чиста')",
    "shrug — whatever ('ну ок, стер', 'лану, забув')",
    "surzhyk-flat — mixed register ('все, забил', 'ок, стер нахуй')",
]
ACTION_ACK_TONES = [
    "dry-compliant — terse, just confirms ('ок, зараз', 'буде', 'зроблю', 'принято')",
    "resigned-playful — like a tired assistant ('ну окей, зараз', 'ладно, нагадаю', 'йой, нагадаю')",
    "mock-formal — overly obedient ('так точно, виконую', 'єсть, командір', 'слухаюсь')",
    "deadpan — flat and short ('добре, скажу', 'ок, напишу', 'нагадаю')",
    "casual-friendly — quick, warm ('та окей, зараз', 'без питань, скажу', 'ок, буде')",
    "ironic — like you think it's silly but you'll do it ('ну шо ж, напишу', 'ок, якщо треба')",
]


def detect_stuck(tag_tokens: set[str], thread: list[dict]) -> tuple[int, int]:
    window = thread[-FATIGUE_WINDOW:]
    overlap = 0
    for m in window:
        m_tokens = tokenize(m["text"])
        if len(m_tokens & tag_tokens) >= 2:
            overlap += 1
    return overlap, len(window)


def roll_msg_count() -> int:
    r = random.random()
    cum = 0.0
    for n, w in MSG_COUNT_WEIGHTS:
        cum += w
        if r < cum:
            return n
    return MSG_COUNT_WEIGHTS[-1][0]


def enforce_msg_count(draft: str, target: int) -> str:
    if target <= 0:
        return draft
    parts = [p.strip() for p in draft.split("\n---\n")] if "\n---\n" in draft else [draft.strip()]
    parts = [p for p in parts if p]
    if len(parts) <= target:
        return "\n---\n".join(parts)
    kept = parts[: target - 1]
    merged_tail = " ".join(parts[target - 1:])
    kept.append(merged_tail)
    return "\n---\n".join(kept)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler("teg.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("teg")


def message_mentions_me(message, me_id: int | None = None) -> bool:
    if not message.entities or not message.text:
        log.debug("mention-check: no entities/text (entities=%s text=%r)",
                  bool(message.entities), (message.text or "")[:80])
        return False
    needle = f"@{MY_USERNAME}".lower()
    seen = []
    for ent in message.entities:
        etype = type(ent).__name__
        if isinstance(ent, MessageEntityMention):
            tag = message.text[ent.offset : ent.offset + ent.length]
            seen.append(f"{etype}({tag!r})")
            if tag.lower() == needle:
                log.info("mention-check: matched @-mention %s in msg_id=%s", tag, message.id)
                return True
        elif isinstance(ent, MessageEntityMentionName):
            tag = message.text[ent.offset : ent.offset + ent.length]
            seen.append(f"{etype}(user_id={ent.user_id}, text={tag!r})")
            if me_id is not None and ent.user_id == me_id:
                log.info("mention-check: matched inline-mention user_id=%s (%r) in msg_id=%s",
                         ent.user_id, tag, message.id)
                return True
        else:
            seen.append(etype)
    log.info("mention-check: no match in msg_id=%s (needle=%s, entities=[%s])",
             message.id, needle, ", ".join(seen))
    return False


async def extract_image_bytes(msg, client) -> bytes | None:
    """Return JPEG/PNG bytes of a photo, or the static first-frame of a GIF.
    Skips plain videos. Returns None when the message has no readable image."""
    if msg.photo:
        buf = BytesIO()
        await msg.download_media(buf)
        return buf.getvalue() or None

    doc = getattr(msg, "document", None)
    if doc is None:
        return None
    attrs = doc.attributes or []
    is_animated = any(isinstance(a, DocumentAttributeAnimated) for a in attrs)
    is_video_only = any(isinstance(a, DocumentAttributeVideo) for a in attrs) and not is_animated
    mime = getattr(doc, "mime_type", "") or ""
    if is_video_only:
        return None
    if mime == "image/gif":
        buf = BytesIO()
        await msg.download_media(buf)
        data = buf.getvalue()
        if not data:
            return None
        if not PIL_AVAILABLE:
            log.warning("PIL not installed — GIF first-frame extraction unavailable (pip install Pillow)")
            return None
        try:
            img = Image.open(BytesIO(data))
            img.seek(0)
            out = BytesIO()
            img.convert("RGB").save(out, format="JPEG", quality=85)
            return out.getvalue()
        except Exception as e:
            log.warning("GIF first-frame failed: %s", e)
            return None
    if is_animated:
        thumbs = getattr(doc, "thumbs", None) or []
        if not thumbs:
            log.info("Animated doc has no thumbnails; skipping")
            return None
        buf = BytesIO()
        try:
            await client.download_media(msg, buf, thumb=-1)
        except Exception as e:
            log.warning("Animated thumb download failed: %s", e)
            return None
        return buf.getvalue() or None
    if mime.startswith("image/"):
        buf = BytesIO()
        await msg.download_media(buf)
        return buf.getvalue() or None
    return None


async def extract_outgoing_directive(msg) -> str | None:
    """For outgoing (msg.out) messages: if the message is a self-tag of @MY_USERNAME
    or a reply to a previous bot-sent message (identified by BOT_EMOJI in its text),
    return the directive text (with the tag stripped). Otherwise None."""
    text = msg.text
    if not text:
        return None
    needle = f"@{MY_USERNAME}".lower()
    if msg.entities:
        for ent in msg.entities:
            if isinstance(ent, MessageEntityMention):
                tag = text[ent.offset : ent.offset + ent.length]
                if tag.lower() == needle:
                    stripped = (text[: ent.offset] + text[ent.offset + ent.length :]).strip()
                    log.info("directive-check: self-tag in outgoing msg_id=%s, directive=%r",
                             msg.id, stripped[:200])
                    return stripped
    if msg.reply_to:
        try:
            replied = await msg.get_reply_message()
        except Exception as e:
            log.warning("directive-check: fetch replied failed for msg_id=%s: %s", msg.id, e)
            return None
        if replied and replied.text and BOT_EMOJI in replied.text:
            log.info("directive-check: reply to bot msg_id=%s in outgoing msg_id=%s, directive=%r",
                     replied.id, msg.id, text.strip()[:200])
            return text.strip()
    return None


async def is_reply_to_me(message, me_id: int | None) -> bool:
    if me_id is None or not message.reply_to:
        return False
    try:
        replied = await message.get_reply_message()
    except Exception as e:
        log.warning("reply-check: failed to fetch replied-to msg for msg_id=%s: %s",
                    message.id, e)
        return False
    if replied is None:
        log.info("reply-check: reply_to set on msg_id=%s but replied msg not available",
                 message.id)
        return False
    if replied.sender_id == me_id:
        log.info("reply-check: msg_id=%s is reply to my msg_id=%s", message.id, replied.id)
        return True
    log.info("reply-check: msg_id=%s replies to msg_id=%s from sender_id=%s (not me=%s)",
             message.id, replied.id, replied.sender_id, me_id)
    return False


def is_channel_forward(message) -> bool:
    fwd = getattr(message, "forward", None)
    if fwd is None:
        return False
    chat = getattr(fwd, "chat", None)
    return chat is not None and getattr(chat, "broadcast", False)


def sender_label(entity) -> str:
    if entity is None:
        return "someone"
    return getattr(entity, "first_name", None) or getattr(entity, "username", None) or "someone"


async def fetch_thread(client, chat, offset_id: int, limit: int, me_id: int | None = None) -> list[dict]:
    msgs = []
    async for m in client.iter_messages(chat, limit=limit, offset_id=offset_id):
        if m.text:
            is_me = me_id is not None and m.sender_id == me_id
            msgs.append({"id": m.id, "from": sender_label(m.sender), "text": m.text, "is_me": is_me})
    msgs.reverse()
    return msgs


class Debouncer:
    def __init__(self, client, chat, engine: ReplyEngine, chat_title: str, me_id: int | None = None, me_name: str = "оператор"):
        self.client = client
        self.chat = chat
        self.engine = engine
        self.chat_title = chat_title
        self.slug = slugify(chat_title)
        self.me_id = me_id
        self.me_name = me_name
        self.history: list[dict] = []
        self.warned_senders: dict[str, float] = {}
        self.cooldown_until: dict[str, float] = {}
        self.directives: list[dict] = []
        self.forget_anchor_id: int = 0
        self.send_lock = asyncio.Lock()

    def escalation_level(self, sender: str, tokens: set[str]) -> int:
        now = time.monotonic()
        self.history = [h for h in self.history if now - h["ts"] <= ESCALATION_WINDOW]
        same_sender = sum(1 for h in self.history if h["sender"].lower() == sender.lower())
        topic_overlap = sum(1 for h in self.history if len(h["tokens"] & tokens) >= 2)
        if same_sender >= 2 or topic_overlap >= 2 or (same_sender >= 1 and topic_overlap >= 1):
            return 2
        if same_sender >= 1 or topic_overlap >= 1:
            return 1
        return 0

    def active_directives(self) -> list[str]:
        now = time.monotonic()
        self.directives = [d for d in self.directives if d["expire"] > now]
        return [d["text"] for d in self.directives]

    async def handle_forget_context(self, msg, sender_name: str, reason: str = "command"):
        """Wipe Claude sessions for this chat and set anchor so bot's own
        pre-anchor messages are excluded from future prompts."""
        self.forget_anchor_id = max(self.forget_anchor_id, msg.id)
        n = reset_sessions(f"reply_{self.slug}_")
        log.info("[%s] FORGET-CONTEXT by %s (reason=%s, msg_id=%s): wiped %d Claude session(s), anchor=%d",
                 self.slug, sender_name, reason, msg.id, n, self.forget_anchor_id)
        self.fire(msg, sender_name, "forget")

    async def handle_memory(self, msg, sender_name: str, action: str, content: str):
        if action == "remember":
            n = add_fact(self.slug, sender_name, content)
            log.info("[%s] MEMORY +fact for %s: %r (total=%d)",
                     self.slug, sender_name, content[:160], n)
            self.fire(msg, sender_name, "memory-add")
        else:
            n = remove_facts(self.slug, sender_name, content)
            log.info("[%s] MEMORY -fact for %s (query=%r): removed=%d",
                     self.slug, sender_name, content[:160], n)
            self.fire(msg, sender_name, "memory-remove")

    async def handle_directive(self, msg, raw: str):
        text = (raw or "").strip()
        if not text:
            log.info("[%s] Directive empty — ignored", self.slug)
            return

        if is_forget_context_trigger(text):
            await self.handle_forget_context(msg, self.me_name, reason="operator")
            return

        mem = parse_memory_action(text)
        if mem:
            await self.handle_memory(msg, self.me_name, mem[0], mem[1])
            return

        action = parse_action(text)
        if action and action["content"]:
            log.info("[%s] Action detected: type=%s delay=%ds content=%r",
                     self.slug, action["type"], action["delay_s"], action["content"][:200])
            self.fire(msg, self.me_name, f"action:{action['type']}")
            asyncio.create_task(self._execute_action(action, msg))
            return

        cleared = False
        if text.lower() in DIRECTIVE_CLEAR_WORDS:
            n = len(self.directives)
            self.directives.clear()
            cleared = True
            log.info("[%s] Cleared %d directive(s) on user request", self.slug, n)
        else:
            ttl = DIRECTIVE_DEFAULT_TTL
            m = DIRECTIVE_TTL_RE.match(text)
            if m:
                n, unit, rest = int(m.group(1)), m.group(2).lower(), m.group(3).strip()
                ttl = n * {"s": 1, "m": 60, "h": 3600}[unit]
                if rest:
                    text = rest
            expire = time.monotonic() + ttl
            self.directives.append({"expire": expire, "text": text, "ttl": ttl})
            log.info("[%s] Directive added (ttl=%ds, total=%d): %r",
                     self.slug, ttl, len(self.directives), text[:200])
        self.fire(msg, self.me_name, "directive-cleared" if cleared else "directive")

    async def _execute_action(self, action: dict, trigger_msg):
        if action["delay_s"] > 0:
            log.info("[%s] Action scheduled: type=%s in %ds — content=%r",
                     self.slug, action["type"], action["delay_s"], action["content"][:120])
            await asyncio.sleep(action["delay_s"])
        else:
            await asyncio.sleep(1.5)

        content = action["content"]
        if action["type"] == "remind":
            meta = (
                f"[META — GENERATE A REMINDER MESSAGE. The user previously asked you to remind them about: "
                f"{content!r}. Produce ONE short reminder (1 sentence, lowercase, surzhyk, voice per profile) "
                f"that addresses the user and states the reminder content. Do NOT ack, do NOT quote the original "
                f"instruction, do NOT preface with 'you told me to' — just deliver the reminder itself. The reply "
                f"you produce will be sent directly as a Telegram message.]"
            )
            synthetic_tag = f"нагадування про: {content}"
        else:
            meta = (
                f"[META — GENERATE A CHAT MESSAGE TO POST. The user told you to say the following in the chat: "
                f"{content!r}. Rewrite it as ONE short message (1–2 sentences, lowercase, surzhyk, voice per "
                f"profile). Do NOT ack, do NOT quote the instruction — just produce the message itself. The reply "
                f"you produce will be sent directly as a Telegram message.]"
            )
            synthetic_tag = content

        try:
            thread = await fetch_thread(
                self.client, self.chat, trigger_msg.id + 1, 6, me_id=self.me_id,
            )
        except Exception as e:
            log.warning("[%s] action thread fetch failed: %s", self.slug, e)
            thread = []

        sender_slug = slugify(self.me_name)
        try:
            draft = await asyncio.to_thread(
                self.engine.generate,
                synthetic_tag, self.me_name, thread, 0,
                f"action_{self.slug}_{sender_slug}",
                False, False, 1, OWN_CONTEXT_N, False, 0,
                [meta],
            )
        except Exception as e:
            log.exception("[%s] action generation failed: %s", self.slug, e)
            return

        if not draft:
            log.warning("[%s] action draft empty; skipping send", self.slug)
            return

        parts = [p.strip() for p in draft.split("\n---\n") if p.strip()]
        parts = [f"{p} {BOT_EMOJI}" for p in parts]
        reply_to = trigger_msg.id if action["type"] == "remind" else None
        async with self.send_lock:
            log.info("[%s] Executing action: type=%s parts=%d reply_to=%s",
                     self.slug, action["type"], len(parts), reply_to)
            for i, part in enumerate(parts):
                if i > 0:
                    await asyncio.sleep(random.uniform(0.8, 2.0))
                target_reply = reply_to if i == 0 else None
                try:
                    await self.client.send_message(self.chat, part, reply_to=target_reply)
                except BadRequestError as e:
                    if target_reply is not None and "REPLY_MESSAGE_ID_INVALID" in str(e):
                        log.warning("[%s] action reply_to=%s invalid; sending without reply_to",
                                    self.slug, target_reply)
                        await self.client.send_message(self.chat, part)
                    else:
                        log.warning("[%s] action send failed: %s", self.slug, e)
                        break
                except Exception as e:
                    log.warning("[%s] action send failed: %s", self.slug, e)
                    break
            log.info("[%s] Action completed: type=%s", self.slug, action["type"])

    def fire(self, msg, sender_name: str, kind: str):
        asyncio.create_task(self._reply(msg, sender_name, kind))

    async def _reply(self, msg, sender_name: str, kind: str = "general"):
        caption = msg.text or ""
        tag_text = caption or "[photo]"
        log.info("[%s] Reply task for %s (kind=%s): %s", self.slug, sender_name, kind, tag_text[:200])

        now = time.monotonic()
        cooldown_exp = self.cooldown_until.get(sender_name.lower(), 0.0)
        if now < cooldown_exp:
            log.info("[%s] COOLDOWN active for %s (%.0fs remaining) — skipping ping",
                     self.slug, sender_name, cooldown_exp - now)
            return

        if VISION_ENABLED:
            try:
                img_bytes = await extract_image_bytes(msg, self.client)
            except Exception as e:
                log.warning("[%s] image extraction failed for msg_id=%s: %s",
                            self.slug, msg.id, e)
                img_bytes = None
            if img_bytes:
                log.info("[%s] Describing image (%d bytes) from msg_id=%s",
                         self.slug, len(img_bytes), msg.id)
                desc = await asyncio.to_thread(describe_image, img_bytes, caption)
                if desc:
                    log.info("[%s] Image description: %s", self.slug, desc[:300])
                    tag_text = (
                        f"[зображення: {desc}]\n{caption}".strip()
                        if caption else f"[зображення: {desc}]"
                    )
                else:
                    log.info("[%s] Vision returned no description", self.slug)

        thread = await fetch_thread(
            self.client, self.chat, msg.id + 1, THREAD_LOOKBACK + 5, me_id=self.me_id,
        )

        if self.forget_anchor_id > 0:
            before = len(thread)
            thread = [m for m in thread if not (m.get("is_me") and m.get("id", 0) <= self.forget_anchor_id)]
            dropped = before - len(thread)
            if dropped:
                log.info("[%s] Forget filter: excluded %d own msg(s) at or before anchor=%d",
                         self.slug, dropped, self.forget_anchor_id)

        own_msgs_now = [m for m in thread if m.get("is_me")]
        if kind not in ("forget",) and detect_self_loop(own_msgs_now):
            kept_last_id = own_msgs_now[-1]["id"]
            new_anchor = own_msgs_now[-2]["id"]
            self.forget_anchor_id = max(self.forget_anchor_id, new_anchor)
            n = reset_sessions(f"reply_{self.slug}_")
            log.info("[%s] SELF-LOOP detected (own=%d on shared topic) → auto-forget; "
                     "kept last own id=%d, anchor=%d, reset %d session(s)",
                     self.slug, len(own_msgs_now), kept_last_id, self.forget_anchor_id, n)
            thread = [m for m in thread if not (m.get("is_me") and m.get("id", 0) <= self.forget_anchor_id)]

        facts = format_facts_for_prompt(self.slug, thread, sender_name)
        if facts:
            log.info("[%s] Facts injected (%d chars): %s", self.slug, len(facts), facts[:300])

        tag_tokens = tokenize(tag_text)
        level = self.escalation_level(sender_name, tag_tokens)
        if level > 0:
            log.info("[%s] Escalation level %d (sender=%s, history=%d)",
                     self.slug, level, sender_name, len(self.history))

        overlap, win = detect_stuck(tag_tokens, thread)
        stuck = win >= 6 and overlap >= FATIGUE_OVERLAP_THRESHOLD
        warn_exp = self.warned_senders.get(sender_name.lower(), 0.0)
        if stuck and now < warn_exp:
            fatigue_level = 2
        elif stuck:
            fatigue_level = 1
        else:
            fatigue_level = 0
        log.info("[%s] Fatigue: overlap=%d/%d stuck=%s warned_in=%.0fs level=%d",
                 self.slug, overlap, win, stuck, max(0.0, warn_exp - now), fatigue_level)

        sender_slug = slugify(sender_name)
        session_key = f"reply_{self.slug}_{sender_slug}"
        is_action_reply = kind.startswith("action")
        is_forget_reply = kind == "forget"
        is_memory_reply = kind in ("memory-add", "memory-remove")
        is_directive_reply = (
            kind in ("directive", "directive-cleared")
            or is_action_reply or is_forget_reply or is_memory_reply
        )
        creative_mode = False if is_directive_reply else (random.random() < CREATIVE_CHANCE)
        flirt_allowed = False if is_directive_reply else (random.random() < FLIRT_CHANCE)
        jailbreak_comply = False if is_directive_reply else (random.random() < JAILBREAK_CHANCE)
        target_count = 1 if is_directive_reply else roll_msg_count()
        if fatigue_level >= 2:
            target_count = 1
            log.info("[%s] Fatigue L2 (mock) → forcing target_count=1", self.slug)
        own_context_n = OWN_CONTEXT_N
        directives = self.active_directives()
        if kind == "directive":
            tone = random.choice(DIRECTIVE_ACK_TONES)
            ack_hint = (
                f"[META — the user just set this directive by tagging/replying to you: "
                f"{caption!r}. Acknowledge it briefly in voice in THIS reply — 1 short sentence OR a single fragment, "
                f"lowercase, surzhyk. TONE THIS TIME: {tone}. VARY the exact phrasing — do NOT default to "
                f"'ок понял' every time. The seed phrases are examples, not a template; invent similar-register "
                f"variants you haven't used recently. Do NOT explain, do NOT quote the directive back, do NOT "
                f"expand into multiple sentences. From the NEXT reply onward, follow the directive normally.]"
            )
            directives = [ack_hint] + directives
        elif kind == "directive-cleared":
            tone = random.choice(DIRECTIVE_ACK_CLEAR_TONES)
            ack_hint = (
                f"[META — the user just cleared ALL previous directives by tagging/replying to you. "
                f"Acknowledge briefly in voice — 1 short sentence OR a single fragment, lowercase, surzhyk. "
                f"TONE THIS TIME: {tone}. VARY the exact phrasing — do NOT repeat 'ок забув' every time, "
                f"invent similar-register variants. Do NOT explain, do NOT list what was cleared.]"
            )
            directives = [ack_hint] + directives
        elif is_action_reply:
            action_type = kind.split(":", 1)[1] if ":" in kind else "action"
            verb = "нагадати пізніше" if action_type == "remind" else "написати/сказати"
            tone = random.choice(ACTION_ACK_TONES)
            ack_hint = (
                f"[META — the user just asked you to perform an action ({action_type}: {verb}). "
                f"This reply is ONLY the acknowledgment — the actual action will be delivered in a SEPARATE "
                f"follow-up message by the system. So in THIS reply: just confirm briefly in voice that you'll "
                f"do it — 1 short sentence OR a single fragment, lowercase, surzhyk. TONE THIS TIME: {tone}. "
                f"VARY the phrasing — do NOT default to 'ок' every time. Do NOT actually perform the action here, "
                f"do NOT quote the instruction, do NOT write the reminder/message content — just ack intent.]"
            )
            directives = [ack_hint] + directives
        elif is_forget_reply:
            tone = random.choice(FORGET_ACK_TONES)
            ack_hint = (
                f"[META — someone just told you to forget / wipe your context by tagging or replying to you. "
                f"Your memory of prior turns has just been cleared. Acknowledge briefly in voice — 1 short "
                f"sentence OR a single fragment, lowercase, surzhyk. TONE THIS TIME: {tone}. VARY the exact "
                f"phrasing — do NOT repeat 'ок забув' every time; invent similar-register variants. Do NOT "
                f"explain, do NOT list what you forgot, do NOT quote the user's command. From the NEXT reply "
                f"onward, act as if you have no memory of what you said before this.]"
            )
            directives = [ack_hint] + directives
        elif is_memory_reply:
            is_add = kind == "memory-add"
            tone = random.choice(MEMORY_ACK_TONES_ADD if is_add else MEMORY_ACK_TONES_REMOVE)
            verb = "запамʼятати" if is_add else "забути"
            ack_hint = (
                f"[META — the user just told you to {verb} something about a person (stored in your persistent "
                f"memory). Acknowledge briefly in voice — 1 short sentence OR a single fragment, lowercase, "
                f"surzhyk. TONE THIS TIME: {tone}. VARY the phrasing — do NOT repeat a canned line. Do NOT "
                f"repeat the fact back verbatim, do NOT explain what you stored/erased — just confirm intent.]"
            )
            directives = [ack_hint] + directives
        log.info("[%s] Roll: creative=%s flirt=%s jailbreak=%s target_count=%d own_context=%d fatigue=%d directives=%d kind=%s",
                 self.slug, creative_mode, flirt_allowed, jailbreak_comply, target_count, own_context_n, fatigue_level, len(directives), kind)

        try:
            draft = await asyncio.to_thread(
                self.engine.generate,
                tag_text, sender_name, thread, level, session_key,
                creative_mode, flirt_allowed, target_count, own_context_n,
                jailbreak_comply, fatigue_level, directives, facts,
            )
        except Exception as e:
            log.exception("[%s] Reply generation failed for %s: %s", self.slug, sender_name, e)
            return

        if draft is None:
            log.info("[%s] SKIP: no reply for %s", self.slug, sender_name)
            return

        enforced = enforce_msg_count(draft, target_count)
        if enforced != draft:
            log.info("[%s] Merged excess parts to respect target_count=%d", self.slug, target_count)
        parts = [p.strip() for p in enforced.split("\n---\n")] if "\n---\n" in enforced else [enforced]
        parts = [p for p in parts if p]
        parts = [f"{p} {BOT_EMOJI}" for p in parts]

        async with self.send_lock:
            log.info("[%s] Sending %d message(s) to %s (reply to msg %s)",
                     self.slug, len(parts), sender_name, msg.id)
            for i, part in enumerate(parts):
                if i > 0:
                    delay = min(4.0, 0.8 + 0.05 * len(part)) * random.uniform(0.8, 1.3)
                    log.info("[%s] Inter-message delay: %.1fs", self.slug, delay)
                    await asyncio.sleep(delay)
                reply_to = msg.id if i == 0 else None
                try:
                    await self.client.send_message(self.chat, part, reply_to=reply_to)
                except BadRequestError as e:
                    if reply_to is not None and "REPLY_MESSAGE_ID_INVALID" in str(e):
                        log.warning("[%s] reply_to=%s invalid (likely deleted); sending without reply_to",
                                    self.slug, reply_to)
                        await self.client.send_message(self.chat, part)
                    else:
                        raise

            send_ts = time.monotonic()
            self.history.append({"ts": send_ts, "sender": sender_name, "tokens": tag_tokens})
            self.history = self.history[-20:]
            sender_key = sender_name.lower()
            if fatigue_level >= 2:
                self.cooldown_until[sender_key] = send_ts + COOLDOWN_SECONDS
                self.warned_senders.pop(sender_key, None)
                log.info("[%s] COOLDOWN armed for %s: %ds (mock delivered)",
                         self.slug, sender_name, COOLDOWN_SECONDS)
            elif fatigue_level == 1:
                self.warned_senders[sender_key] = send_ts + FATIGUE_WARN_TTL
                log.info("[%s] Warning logged for %s: %ds TTL",
                         self.slug, sender_name, FATIGUE_WARN_TTL)
            log.info("[%s] Sent reply to %s", self.slug, sender_name)


async def setup_chat(client, me, title: str):
    chat = await resolve_target_chat(client, title)
    engine = ReplyEngine(title)
    debouncer = Debouncer(client, chat, engine, title, me_id=me.id, me_name=sender_label(me))

    @client.on(events.NewMessage(chats=chat))
    async def handler(event):
        msg = event.message
        preview = (msg.text or "")[:120]
        if msg.out:
            directive = await extract_outgoing_directive(msg)
            if directive is not None:
                await debouncer.handle_directive(msg, directive)
                return
            log.info("[%s] SKIP outgoing msg_id=%s (sent by me): %s",
                     debouncer.slug, msg.id, preview)
            return

        mention = message_mentions_me(msg, me_id=me.id)
        reply_to_me = False if mention else await is_reply_to_me(msg, me.id)
        channel_fwd = False if (mention or reply_to_me) else is_channel_forward(msg)
        if not (mention or reply_to_me or channel_fwd):
            log.info("[%s] SKIP msg_id=%s (no mention, no reply-to-me, no channel-fwd): %s",
                     debouncer.slug, msg.id, preview)
            return

        sender = await event.get_sender()
        sender_name = sender_label(sender)
        if mention:
            trigger = "MENTION"
            kind = "general"
        elif reply_to_me:
            trigger = "REPLY-TO-ME"
            kind = "general"
        else:
            fwd_chat = msg.forward.chat
            src_name = getattr(fwd_chat, "title", None) or getattr(fwd_chat, "username", "?")
            trigger = f"CHANNEL-FWD({src_name})"
            kind = "post"
        log.info("[%s] %s from %s (@%s) msg_id=%s: %s",
                 debouncer.slug, trigger, sender_name,
                 getattr(sender, "username", "?"), msg.id, (msg.text or "")[:300])

        if kind != "post":
            text = msg.text or ""
            if is_forget_context_trigger(text):
                await debouncer.handle_forget_context(msg, sender_name, reason="chat-command")
                return
            mem = parse_memory_action(text)
            if mem:
                await debouncer.handle_memory(msg, sender_name, mem[0], mem[1])
                return

        debouncer.fire(msg, sender_name, kind)

    log.info("[%s] Listening for @%s mentions in %r (auto-send)...",
             debouncer.slug, MY_USERNAME, title)
    return debouncer


async def announce_changes(debouncer):
    """Post a one-shot, voice-matched summary of new capabilities to the chat."""
    bullets = "\n".join(f"- {c}" for c in LATEST_CHANGES_BULLETS)
    meta = (
        f"[META — the bot has just been restarted with new capabilities. In ONE short message, tell the chat "
        f"what you can now do, in the user's voice (lowercase, surzhyk, 2-3 short sentences max). Paraphrase "
        f"these bullets — do NOT list them verbatim, do NOT sound like a changelog; mention the 2-3 most "
        f"interesting things casually, like you're flexing or warning the group. No @-mentions, no 'hi', no "
        f"'hello'. This message is NOT a reply to anyone — it's a standalone drop.\n"
        f"NEW THINGS:\n{bullets}]"
    )
    synthetic_tag = "що нового?"
    try:
        thread = await fetch_thread(
            debouncer.client, debouncer.chat, 0, 8, me_id=debouncer.me_id,
        )
    except Exception as e:
        log.warning("[%s] announce thread fetch failed: %s", debouncer.slug, e)
        thread = []

    try:
        draft = await asyncio.to_thread(
            debouncer.engine.generate,
            synthetic_tag, debouncer.me_name, thread, 0,
            f"announce_{debouncer.slug}",
            False, False, 1, OWN_CONTEXT_N, False, 0,
            [meta], "",
        )
    except Exception as e:
        log.exception("[%s] announce generation failed: %s", debouncer.slug, e)
        return

    if not draft:
        log.warning("[%s] announce draft empty; skipping", debouncer.slug)
        return

    parts = [p.strip() for p in draft.split("\n---\n") if p.strip()]
    parts = [f"{p} {BOT_EMOJI}" for p in parts]
    async with debouncer.send_lock:
        log.info("[%s] Posting startup announcement (%d part(s))", debouncer.slug, len(parts))
        for i, part in enumerate(parts):
            if i > 0:
                await asyncio.sleep(random.uniform(0.8, 2.0))
            try:
                await debouncer.client.send_message(debouncer.chat, part)
            except Exception as e:
                log.warning("[%s] announce send failed: %s", debouncer.slug, e)
                break


async def main():
    client = make_client()
    await client.start()
    me = await client.get_me()
    log.info("Logged in as @%s (id=%s)", me.username, me.id)

    debouncers = []
    for title in TARGET_CHAT_TITLES:
        debouncers.append(await setup_chat(client, me, title))

    log.info("All %d chat(s) wired up: %s", len(TARGET_CHAT_TITLES), TARGET_CHAT_TITLES)

    if os.environ.get("TEG_ANNOUNCE_CHANGES") == "1":
        log.info("TEG_ANNOUNCE_CHANGES=1 — posting startup announcement to %d chat(s)", len(debouncers))
        for d in debouncers:
            await announce_changes(d)
    else:
        log.info("Startup announcement skipped (set TEG_ANNOUNCE_CHANGES=1 to enable)")

    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
