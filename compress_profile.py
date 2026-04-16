"""Distill a verbose style profile into a compact one for small local LLMs.

Run: python compress_profile.py "<chat title>"
Input:  style_profile_<slug>.md
Output: style_profile_<slug>_compact.md

Always uses the Claude backend regardless of LLM_BACKEND env var, since the
whole point is to produce a compact profile that the local model will then
consume. Run this once per chat after analyze_style.py.
"""
import logging
import sys

from llm import ask
from tg_common import TARGET_CHAT_TITLES, slugify

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("teg.compress")


PROMPT = """You are compressing a verbose style guide for a Telegram user into a compact one that a small local LLM (7B parameters) can use effectively. A small model gets confused by long descriptive prose — it needs dense imperative rules and a few concrete examples to pattern-match against.

Your output MUST be under 500 words total, in this exact Markdown structure:

## Voice
- 6–10 bullet rules in the imperative. Cover: language mix (Ukrainian / Russian / English proportions, surzhyk habits), casing (lowercase by default?), punctuation (ellipses? final periods?), emoji / bracket tics ("))", "))))", specific emojis), typical length in words, signature phrases they repeat verbatim.
- Write commands, not descriptions. "Lowercase by default. Drop final periods." NOT "the user tends to use lowercase".

## Humor & stance
- 3–5 bullets on tone, sarcasm patterns, how they disagree, political/cultural takes that recur, things they mock vs. things they defend.

## Regulars (only if distinct patterns)
- 2–4 bullets on how they address specific named users they banter with most, pet-names, teasing patterns.

## When to SKIP
- 1–3 bullets on documented silence patterns from the profile (what they don't engage with).

## Examples
Pick the 3 most CHARACTERISTIC bursts you can reconstruct from the profile — the ones a good imitator should study first. Each as:

BURST 1: <1-line context of what was said to them> → YOU: "<their exact or plausible response>"
BURST 2: ...
BURST 3: ...

Output Markdown only, no preamble, no closing commentary. Stay under 500 words.

=== FULL PROFILE ===
{profile}
=== END ===
"""


def run(title: str):
    slug = slugify(title)
    full_path = f"style_profile_{slug}.md"
    compact_path = f"style_profile_{slug}_compact.md"

    with open(full_path, "r", encoding="utf-8") as f:
        profile = f.read()
    log.info("Compressing %s (%d chars) for chat %r...", full_path, len(profile), title)

    compact = ask(
        PROMPT.format(profile=profile),
        session_key=f"compress_{slug}",
        backend="claude",
    )

    with open(compact_path, "w", encoding="utf-8") as f:
        f.write(compact.strip() + "\n")
    log.info("Wrote %s (%d chars, %.0f%% of original)",
             compact_path, len(compact), 100 * len(compact) / max(1, len(profile)))


def main():
    if len(sys.argv) > 1:
        titles = [sys.argv[1]]
    else:
        titles = TARGET_CHAT_TITLES
    for t in titles:
        run(t)


if __name__ == "__main__":
    main()
