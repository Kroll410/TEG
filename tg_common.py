import hashlib
import json
import logging
import os
import re

from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv()

API_ID = int(os.environ["TELEGRAM_API_ID"])
API_HASH = os.environ["TELEGRAM_API_HASH"]
MY_USERNAME = os.environ["MY_USERNAME"].lstrip("@")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
IS_BOT_MODE = bool(BOT_TOKEN)
OPERATOR_USERNAME = os.environ.get("OPERATOR_USERNAME", "").strip().lstrip("@")

_personas_raw = os.environ.get("PERSONAS", "").strip()
PERSONAS: dict[str, str] = {}
for pair in _personas_raw.split(","):
    pair = pair.strip()
    if not pair or ":" not in pair:
        continue
    name, title = pair.split(":", 1)
    name, title = name.strip(), title.strip()
    if name and title:
        PERSONAS[name] = title

_titles_raw = os.environ.get("TARGET_CHAT_TITLES") or os.environ.get("TARGET_CHAT_TITLE", "")
if PERSONAS:
    seen: set[str] = set()
    TARGET_CHAT_TITLES = []
    for title in PERSONAS.values():
        if title not in seen:
            seen.add(title)
            TARGET_CHAT_TITLES.append(title)
else:
    TARGET_CHAT_TITLES = [t.strip() for t in _titles_raw.split(",") if t.strip()]
if not TARGET_CHAT_TITLES:
    raise SystemExit(
        "Set PERSONAS (e.g. КРОЛЛ:Глекарня,Філхесс:Месапотамія) "
        "or TARGET_CHAT_TITLES (comma-separated) in .env"
    )

DEFAULT_PERSONA = os.environ.get("ACTIVE_PERSONA", "").strip()
if DEFAULT_PERSONA and DEFAULT_PERSONA not in PERSONAS:
    DEFAULT_PERSONA = ""
if not DEFAULT_PERSONA and PERSONAS:
    DEFAULT_PERSONA = next(iter(PERSONAS))

ACTIVE_PERSONA_STATE_FILE = "active_persona.json"

# Optional: per-chat usernames whose posts auto-trigger a reply (no mention needed).
# Format: "<ChatTitle>:<username>,<ChatTitle>:<username2>" — repeat the chat to
# add multiple usernames. Case-insensitive on username; @ is stripped.
_reactive_raw = os.environ.get("REACTIVE_SENDERS", "").strip()
REACTIVE_SENDERS: dict[str, set[str]] = {}
for pair in _reactive_raw.split(","):
    pair = pair.strip()
    if not pair or ":" not in pair:
        continue
    title, username = pair.split(":", 1)
    title = title.strip()
    username = username.strip().lstrip("@").lower()
    if title and username:
        REACTIVE_SENDERS.setdefault(title, set()).add(username)

log = logging.getLogger("teg")


def slugify(title: str) -> str:
    ascii_part = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    h = hashlib.md5(title.encode("utf-8")).hexdigest()[:6]
    return f"{ascii_part}_{h}" if ascii_part else f"chat_{h}"


def make_client(session: str | None = None) -> TelegramClient:
    if session is None:
        session = "teg_bot.session" if IS_BOT_MODE else "teg.session"
    return TelegramClient(session, API_ID, API_HASH)


def resolve_persona_name(query: str) -> str | None:
    """Match a user-typed persona name (case-insensitive, trailing punct tolerated)
    against configured PERSONAS keys. Returns the canonical key or None."""
    if not query:
        return None
    q = re.sub(r"[\s.,!?;:—\-]+$", "", query.strip()).lower()
    if not q:
        return None
    for pname in PERSONAS:
        if pname.lower() == q:
            return pname
    return None


def load_active_persona_map() -> dict[str, str]:
    """Return persisted {chat_title: persona_name} map, filtered to known personas."""
    if not os.path.exists(ACTIVE_PERSONA_STATE_FILE):
        return {}
    try:
        with open(ACTIVE_PERSONA_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        log.warning("active persona load failed (%s) — starting empty", e)
        return {}
    raw = data.get("by_chat") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {title: name for title, name in raw.items() if name in PERSONAS}


def save_active_persona_map(by_chat: dict[str, str]) -> None:
    try:
        with open(ACTIVE_PERSONA_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"by_chat": by_chat}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("active persona save failed: %s", e)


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
