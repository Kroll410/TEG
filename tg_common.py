import hashlib
import logging
import os
import re

from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv()

API_ID = int(os.environ["TELEGRAM_API_ID"])
API_HASH = os.environ["TELEGRAM_API_HASH"]
MY_USERNAME = os.environ["MY_USERNAME"].lstrip("@")

_titles_raw = os.environ.get("TARGET_CHAT_TITLES") or os.environ.get("TARGET_CHAT_TITLE", "")
TARGET_CHAT_TITLES = [t.strip() for t in _titles_raw.split(",") if t.strip()]
if not TARGET_CHAT_TITLES:
    raise SystemExit("Set TARGET_CHAT_TITLES (comma-separated) or TARGET_CHAT_TITLE in .env")

log = logging.getLogger("teg")


def slugify(title: str) -> str:
    ascii_part = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    h = hashlib.md5(title.encode("utf-8")).hexdigest()[:6]
    return f"{ascii_part}_{h}" if ascii_part else f"chat_{h}"


def make_client(session: str = "teg.session") -> TelegramClient:
    return TelegramClient(session, API_ID, API_HASH)


async def resolve_target_chat(client: TelegramClient, title: str):
    matches = []
    async for dialog in client.iter_dialogs():
        if dialog.name == title:
            matches.append(dialog)
    if len(matches) == 1:
        log.info("Resolved %r -> id=%s", title, matches[0].id)
        return matches[0].entity
    if not matches:
        log.error("Target chat %r not found. Your dialogs:", title)
    else:
        log.error("Multiple dialogs match %r. Pick one:", title)
    async for dialog in client.iter_dialogs():
        log.error("  id=%s  title=%s", dialog.id, dialog.name)
    raise SystemExit(1)
