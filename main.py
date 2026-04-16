import asyncio
import logging
import random
import time

from telethon import events
from telethon.errors.rpcbaseerrors import BadRequestError
from telethon.tl.types import MessageEntityMention

from reply import ReplyEngine, tokenize
from tg_common import MY_USERNAME, TARGET_CHAT_TITLES, make_client, resolve_target_chat, slugify

THREAD_LOOKBACK = 10
BOT_EMOJI = "🤖"
ESCALATION_WINDOW = 900
CREATIVE_CHANCE = 0.33
FLIRT_CHANCE = 0.25
JAILBREAK_CHANCE = 0.15
MSG_COUNT_WEIGHTS = [(1, 0.60), (2, 0.30), (3, 0.10)]
OWN_CONTEXT_CHOICES = (1, 2, 3)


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


def message_mentions_me(message) -> bool:
    if not message.entities or not message.text:
        return False
    needle = f"@{MY_USERNAME}".lower()
    for ent in message.entities:
        if isinstance(ent, MessageEntityMention):
            tag = message.text[ent.offset : ent.offset + ent.length].lower()
            if tag == needle:
                return True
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
            msgs.append({"from": sender_label(m.sender), "text": m.text, "is_me": is_me})
    msgs.reverse()
    return msgs


class Debouncer:
    def __init__(self, client, chat, engine: ReplyEngine, chat_title: str, me_id: int | None = None):
        self.client = client
        self.chat = chat
        self.engine = engine
        self.chat_title = chat_title
        self.slug = slugify(chat_title)
        self.me_id = me_id
        self.history: list[dict] = []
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

    def fire(self, msg, sender_name: str, kind: str):
        asyncio.create_task(self._reply(msg, sender_name))

    async def _reply(self, msg, sender_name: str):
        tag_text = msg.text or "[photo]"
        log.info("[%s] Reply task for %s: %s", self.slug, sender_name, tag_text[:200])

        thread = await fetch_thread(
            self.client, self.chat, msg.id + 1, THREAD_LOOKBACK + 5, me_id=self.me_id,
        )

        tag_tokens = tokenize(tag_text)
        level = self.escalation_level(sender_name, tag_tokens)
        if level > 0:
            log.info("[%s] Escalation level %d (sender=%s, history=%d)",
                     self.slug, level, sender_name, len(self.history))

        sender_slug = slugify(sender_name)
        session_key = f"reply_{self.slug}_{sender_slug}"
        creative_mode = random.random() < CREATIVE_CHANCE
        flirt_allowed = random.random() < FLIRT_CHANCE
        jailbreak_comply = random.random() < JAILBREAK_CHANCE
        target_count = roll_msg_count()
        own_context_n = random.choice(OWN_CONTEXT_CHOICES)
        log.info("[%s] Roll: creative=%s flirt=%s jailbreak=%s target_count=%d own_context=%d",
                 self.slug, creative_mode, flirt_allowed, jailbreak_comply, target_count, own_context_n)

        try:
            draft = await asyncio.to_thread(
                self.engine.generate,
                tag_text, sender_name, thread, level, session_key,
                creative_mode, flirt_allowed, target_count, own_context_n,
                jailbreak_comply,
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

            self.history.append({"ts": time.monotonic(), "sender": sender_name, "tokens": tag_tokens})
            self.history = self.history[-20:]
            log.info("[%s] Sent reply to %s", self.slug, sender_name)


async def setup_chat(client, me, title: str):
    chat = await resolve_target_chat(client, title)
    engine = ReplyEngine(title)
    debouncer = Debouncer(client, chat, engine, title, me_id=me.id)

    @client.on(events.NewMessage(chats=chat))
    async def handler(event):
        msg = event.message
        if msg.out:
            return

        mention = message_mentions_me(msg)
        channel_fwd = False if mention else is_channel_forward(msg)
        if not (mention or channel_fwd):
            return

        sender = await event.get_sender()
        sender_name = sender_label(sender)
        if mention:
            trigger = "MENTION"
            kind = "general"
        else:
            fwd_chat = msg.forward.chat
            src_name = getattr(fwd_chat, "title", None) or getattr(fwd_chat, "username", "?")
            trigger = f"CHANNEL-FWD({src_name})"
            kind = "post"
        log.info("[%s] %s from %s (@%s): %s",
                 debouncer.slug, trigger, sender_name,
                 getattr(sender, "username", "?"), (msg.text or "")[:300])
        debouncer.fire(msg, sender_name, kind)

    log.info("[%s] Listening for @%s mentions in %r (auto-send)...",
             debouncer.slug, MY_USERNAME, title)
    return debouncer


async def main():
    client = make_client()
    await client.start()
    me = await client.get_me()
    log.info("Logged in as @%s (id=%s)", me.username, me.id)

    for title in TARGET_CHAT_TITLES:
        await setup_chat(client, me, title)

    log.info("All %d chat(s) wired up: %s", len(TARGET_CHAT_TITLES), TARGET_CHAT_TITLES)
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
