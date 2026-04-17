"""Image description for incoming photo/GIF messages.

Returns a short text description that is then prepended to the tag_text
passed to the reply engine — so the rest of the pipeline treats an image
ping as if its content were written in words. Videos are out of scope and
are filtered upstream in main.py.

Configure via env:
  VISION_BACKEND=ollama | claude   (unset = vision disabled, images noted only)
  OLLAMA_VISION_MODEL=moondream    (or llava, qwen2-vl, etc.)
  OLLAMA_HOST=http://localhost:11434
  ANTHROPIC_API_KEY=...            (for VISION_BACKEND=claude)
"""
import base64
import json
import logging
import os
import urllib.error
import urllib.request

log = logging.getLogger("teg.vision")

VISION_BACKEND = os.environ.get("VISION_BACKEND", "").strip().lower()
VISION_ENABLED = VISION_BACKEND in {"ollama", "claude"}
OLLAMA_VISION_MODEL = os.environ.get("OLLAMA_VISION_MODEL", "moondream")
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
VISION_PROMPT = (
    "Опиши коротко (1–2 речення, українською або російською) що зображено на цьому фото "
    "чи GIF: головні об'єкти, люди, настрій, помітний текст якщо є. Без преамбули, "
    "без 'На зображенні...', просто сам опис. Якщо картинка — це мем чи жарт, передай суть."
)
VISION_TIMEOUT = int(os.environ.get("VISION_TIMEOUT", "60"))


def describe_image(image_bytes: bytes, caption: str = "") -> str | None:
    if not image_bytes or not VISION_ENABLED:
        return None
    if VISION_BACKEND == "ollama":
        return _describe_ollama(image_bytes, caption)
    if VISION_BACKEND == "claude":
        return _describe_claude(image_bytes, caption)
    return None


def _describe_ollama(image_bytes: bytes, caption: str) -> str | None:
    b64 = base64.b64encode(image_bytes).decode("ascii")
    prompt = VISION_PROMPT
    if caption:
        prompt += f"\nПідпис від відправника: {caption[:300]}"
    body = json.dumps({
        "model": OLLAMA_VISION_MODEL,
        "prompt": prompt,
        "images": [b64],
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 180},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_HOST}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    log.info("[ollama-vision] model=%s, image=%d bytes, caption=%d chars",
             OLLAMA_VISION_MODEL, len(image_bytes), len(caption))
    try:
        with urllib.request.urlopen(req, timeout=VISION_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.URLError as e:
        log.warning("[ollama-vision] request failed: %s", e)
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("[ollama-vision] non-JSON response")
        return None
    desc = (data.get("response") or "").strip()
    return desc or None


def _describe_claude(image_bytes: bytes, caption: str) -> str | None:
    try:
        import anthropic
    except ImportError:
        log.warning("[claude-vision] `anthropic` not installed — pip install anthropic")
        return None
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        log.warning("[claude-vision] ANTHROPIC_API_KEY not set")
        return None
    b64 = base64.b64encode(image_bytes).decode("ascii")
    text = VISION_PROMPT
    if caption:
        text += f"\nПідпис від відправника: {caption[:300]}"
    try:
        client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=250,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                    {"type": "text", "text": text},
                ],
            }],
        )
        return (resp.content[0].text or "").strip() or None
    except Exception as e:
        log.warning("[claude-vision] call failed: %s", e)
        return None
