"""Extract a concise style profile from cached context windows using Claude.

Run: python analyze_style.py "<chat title>"
Input:  style_cache_<slug>.json
Output: style_profile_<slug>.md
"""
import json
import logging
import random
import sys

from llm import ask
from tg_common import TARGET_CHAT_TITLES, slugify

SAMPLE_SIZE = 300

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("teg.analyze")


def format_window(w) -> str:
    lines = []
    for m in w["context_before"][-5:]:
        lines.append(f'{m["from"]}: {m["text"]}')
    if w["reply_to"]:
        rt = w["reply_to"]
        lines.append(f'[user hit Reply on] {rt["from"]}: {rt["text"]}')
    lines.append("YOU:")
    for r in w["user_reply"]:
        lines.append(f"  > {r}")
    for m in w["context_after"][:3]:
        lines.append(f'{m["from"]}: {m["text"]}')
    return "\n".join(lines)


PROMPT_TEMPLATE = """You are analyzing a Telegram user's writing style in a specific group chat ({chat_title!r}). Below are examples of messages this user sent, each shown with surrounding conversation context (5 messages before, what they hit Reply on if any, their own message burst, then 3 messages after so you can see how others reacted).

Produce a concise style guide (under 500 words) covering, with concrete quoted examples:
- Language mix: Ukrainian / Russian / English proportions, code-switching patterns, transliteration habits
- Casing and punctuation: lowercase by default? ellipses? dropping final periods?
- Emoji, symbols, brackets: e.g. "))" or ")))" as laughter, specific emojis overused, "???" clusters
- Typical message length in words; when they send multi-message bursts vs single message
- Humor, tone, register: sarcasm, warmth, roasting, formality level, how they disagree
- Signature phrases, slang, idioms, verbal tics that repeat (quote the exact phrases)
- How they address specific regulars by name; teasing / pet-name patterns, who they banter with most
- Typos or intentional misspellings they don't correct
- When they DON'T reply / go silent vs when they engage

Be specific. Quote examples. This guide will be used by another AI to reply in this user's voice, so avoid vague adjectives — give concrete patterns the AI can imitate. Output in Markdown.

SAMPLES:

"""


def run(title: str):
    slug = slugify(title)
    cache_path = f"style_cache_{slug}.json"
    profile_path = f"style_profile_{slug}.md"

    with open(cache_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    windows = data["windows"]
    log.info("Loaded %d windows from %s", len(windows), cache_path)
    if not windows:
        raise SystemExit(f"No windows in cache. Run `python style.py {title!r}` first.")

    sample = random.sample(windows, min(SAMPLE_SIZE, len(windows)))
    samples_text = "\n\n---\n\n".join(format_window(w) for w in sample)

    log.info("Sending %d windows to Claude for style analysis (chat=%r)...", len(sample), title)
    prompt = PROMPT_TEMPLATE.format(chat_title=title)
    profile = ask(prompt + samples_text, session_key=f"analyze_{slug}")

    with open(profile_path, "w", encoding="utf-8") as f:
        f.write(profile + "\n")
    log.info("Wrote style profile to %s (%d chars)", profile_path, len(profile))


def main():
    if len(sys.argv) > 1:
        titles = [sys.argv[1]]
    else:
        titles = TARGET_CHAT_TITLES
    for title in titles:
        log.info("=== Analyzing style for %r ===", title)
        run(title)


if __name__ == "__main__":
    main()
