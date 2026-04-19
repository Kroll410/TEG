"""Build context windows around each of the user's message bursts for a specific chat.

Run: python style.py "<chat title>"
Output: style_cache_<slug>.json

Each window captures:
  - user_reply: list of consecutive messages from the user (a "burst")
  - reply_to:   the specific message the user hit Reply on (if any)
  - context_before: 10 messages immediately before the burst
  - context_after:  10 messages immediately after the burst
  - ts: timestamp of the first message in the burst
"""
import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta, timezone

from tg_common import TARGET_CHAT_TITLES, make_client, resolve_target_chat, slugify

MAX_MESSAGES = 5000
DAYS_BACK = 365
CTX_BEFORE = 10
CTX_AFTER = 10

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("teg.style")


def sender_label(msg) -> str:
    s = msg.sender
    if s is None:
        return "someone"
    return getattr(s, "first_name", None) or getattr(s, "username", None) or "someone"


def msg_dict(msg) -> dict:
    return {"from": sender_label(msg), "text": msg.text or ""}


async def build_windows(client, chat):
    me = await client.get_me()
    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)

    msgs = []
    async for m in client.iter_messages(chat, limit=MAX_MESSAGES):
        if m.date < cutoff:
            break
        if not m.text:
            continue
        msgs.append(m)
    msgs.reverse()
    log.info("Fetched %d text messages from last %d days", len(msgs), DAYS_BACK)

    by_id = {m.id: m for m in msgs}

    bursts = []
    i = 0
    while i < len(msgs):
        if msgs[i].sender_id != me.id:
            i += 1
            continue
        j = i
        while j < len(msgs) and msgs[j].sender_id == me.id:
            j += 1
        bursts.append((i, j))
        i = j

    windows = []
    for start, end in bursts:
        burst_msgs = msgs[start:end]
        context_before = msgs[max(0, start - CTX_BEFORE):start]
        context_after = msgs[end:end + CTX_AFTER]

        reply_to = None
        first = burst_msgs[0]
        if first.reply_to_msg_id and first.reply_to_msg_id in by_id:
            rt = by_id[first.reply_to_msg_id]
            reply_to = msg_dict(rt)

        windows.append({
            "ts": first.date.isoformat(),
            "user_reply": [m.text for m in burst_msgs],
            "reply_to": reply_to,
            "context_before": [msg_dict(m) for m in context_before],
            "context_after": [msg_dict(m) for m in context_after],
        })

    return windows, me.id, getattr(await client.get_me(), "first_name", None)


async def run(title: str):
    slug = slugify(title)
    cache_path = f"style_cache_{slug}.json"

    # style.py always reads chat history via the user account — bots can't
    # iter_messages or iter_dialogs. Force the user-session file regardless
    # of whether BOT_TOKEN is set for the live-reply bot.
    client = make_client("teg.session")
    await client.start()
    chat = await resolve_target_chat(client, title)
    windows, my_id, my_first_name = await build_windows(client, chat)

    payload = {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "chat_title": title,
        "slug": slug,
        "my_user_id": my_id,
        "my_first_name": my_first_name,
        "window_count": len(windows),
        "windows": windows,
    }
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    log.info("Wrote %d windows to %s", len(windows), cache_path)

    await client.disconnect()


async def main():
    if len(sys.argv) > 1:
        titles = [sys.argv[1]]
    else:
        titles = TARGET_CHAT_TITLES
    for title in titles:
        log.info("=== Building style cache for %r ===", title)
        await run(title)


if __name__ == "__main__":
    asyncio.run(main())
