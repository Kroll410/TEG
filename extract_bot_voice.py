"""Distill a voice supplement from the bot's own replies in teg.log.

Pairs each `Reply task for <sender>: <trigger>` line with the matching
`Accepted draft` line that followed, so the distilled profile captures BOTH
mechanics (casing, rhythm, vocab) AND reactional patterns (how the bot
addresses specific people, what it does with hostile / flirty / absurd pings).

Run: python extract_bot_voice.py "<voice name>" [--log teg.log] [--limit 200]
Output: voice_supplement_<slug>.md
  Load via: export VOICE_SUPPLEMENT_CHATS="<voice name>"
"""
import argparse
import ast
import logging
import re

from llm import ask
from tg_common import slugify

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("teg.bot_voice")

TASK_RE = re.compile(r"Reply task for (.+?) \(persona=.+?, kind=(\w+)\): (.+)$")
DRAFT_RE = re.compile(r"Accepted draft id=\w+ \(\d+ chars\): (.+)$")


PROMPT = """Below are {count} reply exchanges from a Telegram bot persona. Each entry shows who pinged the bot, what they said, and how the bot replied (the bot may send multiple short messages as one burst, separated by " / "). Analyze this to produce a voice supplement that captures both MECHANICS and REACTIONAL PATTERNS so the same voice can be carried into other chats.

Cover, with concrete quoted examples from the samples:

### Mechanics
- Casing (lowercase by default? sentence case? ALL CAPS rare/never?)
- Punctuation (periods? em-dashes? ellipses? commas? question marks?)
- Length distribution (how often 1-line vs 2-line vs 3+ bursts)
- Burst rhythm (reaction → pivot? setup → punchline across two msgs? call-and-response between regulars?)
- Surzhyk / Russian slang / English tokens mid-sentence — list the specific recurring words
- Emoji / symbol habits

### Reactional patterns
- How the bot handles hostile or rude pings (does it mirror, deflect, cool down, mock?)
- How it handles flirt / warmth (reciprocate, tease, pivot?)
- How it handles absurd / creative pings (build on it, subvert, callback?)
- How it handles direct questions (answer plainly, dodge with a joke?)
- When it uses names vs leaves the addressee implicit
- Any stock moves: "X, Y / Z, W" address-split bursts, callbacks to an earlier moment, self-deprecation, fake-official tone, etc.

### Per-person tendencies (only for names that appear 5+ times)
- Name, approximate tone it takes with them, a 1-line summary of the dynamic, one verbatim exchange as an example

### Signature lines (5-10 verbatim bursts that best showcase the voice)
- "<pinger>: <trigger>" → "<bot burst>"

Keep the whole document under ~600 words. Be concrete — quote, don't paraphrase. This profile will be fed to another LLM as a style reference, so it must be copy-pasteable patterns, not vague adjectives.

=== EXCHANGES ({voice_name}) ===
{samples}
"""


def parse_pairs(log_path: str) -> list[dict]:
    pairs: list[dict] = []
    pending: dict | None = None
    task_re = TASK_RE
    draft_re = DRAFT_RE
    for line in open(log_path, "r", encoding="utf-8"):
        line = line.rstrip("\n")
        m = task_re.search(line)
        if m:
            pending = {"sender": m.group(1), "kind": m.group(2), "trigger": m.group(3)}
            continue
        m = draft_re.search(line)
        if m and pending is not None:
            try:
                payload = ast.literal_eval(m.group(1))
            except (ValueError, SyntaxError):
                pending = None
                continue
            if isinstance(payload, str) and payload.strip():
                bursts = [p.strip() for p in payload.split("\n---\n") if p.strip()]
                if bursts:
                    pairs.append({
                        "sender": pending["sender"],
                        "kind": pending["kind"],
                        "trigger": pending["trigger"],
                        "reply": bursts,
                    })
            pending = None
    return pairs


def format_samples(pairs: list[dict]) -> str:
    out = []
    for i, p in enumerate(pairs, 1):
        reply = " / ".join(p["reply"])
        out.append(f"[{i}] {p['sender']}: {p['trigger']}\n    → {reply}")
    return "\n".join(out)


def run(title: str, log_path: str, limit: int) -> None:
    slug = slugify(title)
    out_path = f"voice_supplement_{slug}.md"

    pairs = parse_pairs(log_path)
    if not pairs:
        raise SystemExit(f"No Reply-task / Accepted-draft pairs in {log_path}")

    recent = pairs[-limit:]
    samples_text = format_samples(recent)
    prompt = PROMPT.format(count=len(recent), voice_name=title, samples=samples_text)
    log.info("Distilling %d reply pairs into %s", len(recent), out_path)

    result = ask(prompt, session_key=f"bot_voice_{slug}", backend="claude")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(result.strip() + "\n")
    log.info("Wrote %s (%d chars). Load with: VOICE_SUPPLEMENT_CHATS=%r",
             out_path, len(result), title)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("title", help='voice name, e.g. "Кент Насті"')
    ap.add_argument("--log", default="teg.log")
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()
    run(args.title, args.log, args.limit)


if __name__ == "__main__":
    main()
