"""Distill a voice-only supplement from a chat's style cache.

Unlike analyze_style.py (which produces a full profile including topics, regulars,
relationships, and opinions), this script extracts ONLY the user's writing
mechanics — casing, punctuation, sentence rhythm, emoji/typo habits, length
distribution, surzhyk vocabulary. The output is safe to append to another chat's
profile without polluting it with social/topical context.

Run: python extract_voice.py "<chat title>"
Output: voice_supplement_<slug>.md
"""
import json
import logging
import sys

from llm import ask
from tg_common import slugify

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("teg.voice")


PROMPT = """Below are {count} message bursts written by the SAME Telegram user across many conversations. Each burst is a sequence of consecutive messages they sent at one moment. You MUST analyze ONLY the mechanics of how this person writes — not what they talk about, not who they talk to, not their opinions or relationships.

STRICT SCOPE — include:
- Casing habits (lowercase default? sentence case? ALL CAPS for emphasis?)
- Punctuation patterns (periods? ellipses? exclamation frequency? commas?)
- Length distribution (how often short 1-2 word, vs. medium, vs. long)
- Burst patterns (do they send multiple short messages in a row? when?)
- Typo habits (consistent typos? autocorrect artifacts? intentional misspellings?)
- Emoji and symbol habits (which emojis, how often, positioning)
- Surzhyk vocabulary and Russian slang mid-sentence (examples of specific words they use)
- Sentence rhythm (clipped? run-on? fragments?)
- Filler words and particles ("ну", "бля", "типу", "тіпа", "шо", "нахуй", etc. — document which, how often)

STRICT SCOPE — EXCLUDE (do NOT mention):
- Any specific person's name or username
- Topics of conversation (politics, tech, memes, relationships, etc.)
- The user's opinions on anything
- Their relationships with regulars
- Specific running jokes or inside references
- Anything about the chat itself

Output format: a ~300-word markdown document. Structure:
## Voice mechanics (from {chat_title})

### Casing & punctuation
<observations with short examples quoted from the samples>

### Length & burst behavior
<observations>

### Surzhyk / vocabulary quirks
<specific words they reuse, with frequency if possible>

### Typos & symbol habits
<observations>

### Examples (3–5 verbatim short bursts that best showcase the mechanics)
- "<burst 1>"
- "<burst 2>"
...

=== MESSAGE BURSTS ===
{bursts}

Remember: mechanics only. If you catch yourself describing topics or people, stop and rewrite."""


def format_bursts(windows: list[dict], max_bursts: int = 200) -> str:
    samples = []
    for w in windows[:max_bursts]:
        lines = w.get("user_reply") or []
        if not lines:
            continue
        burst = " / ".join(lines)
        samples.append(f"- {burst}")
    return "\n".join(samples)


def run(title: str):
    slug = slugify(title)
    cache_path = f"style_cache_{slug}.json"
    out_path = f"voice_supplement_{slug}.md"

    with open(cache_path, "r", encoding="utf-8") as f:
        cache = json.load(f)

    windows = cache["windows"]
    if not windows:
        raise SystemExit(f"{cache_path} has no windows")

    bursts = format_bursts(windows)
    prompt = PROMPT.format(count=len(windows), chat_title=title, bursts=bursts)
    log.info("Sending %d bursts to Claude for voice distillation (slug=%s)", len(windows), slug)

    result = ask(prompt, session_key=f"voice_{slug}", backend="claude")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(result.strip() + "\n")
    log.info("Wrote %s (%d chars)", out_path, len(result))


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python extract_voice.py \"<chat title>\"")
    run(sys.argv[1])


if __name__ == "__main__":
    main()
