"""Dry-run the reply engine on a hypothetical tag, without touching Telegram.

Run: python test_reply.py

Requires style_cache.json and style_profile.md to exist (run style.py and analyze_style.py first).
"""
import logging

from reply import ReplyEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main():
    engine = ReplyEngine()

    print("\n=== teg reply tester ===")
    print("Prior thread messages, one per line in the form 'Name: text'. Blank line to finish.")
    print("(Leave empty to simulate a tag with no prior context.)\n")

    thread = []
    while True:
        line = input()
        if not line:
            break
        if ":" not in line:
            print("  (skipped — use 'Name: text' format)")
            continue
        name, _, text = line.partition(":")
        thread.append({"from": name.strip(), "text": text.strip()})

    sender = input("Tag sender name: ").strip() or "someone"
    tag = input("Tag message (what they just sent you): ").strip()
    thread.append({"from": sender, "text": tag})

    print("\n--- generating ---\n")
    draft = engine.generate(tag, sender, thread)
    print("\n=== DRAFT ===")
    if draft is None:
        print("<engine chose to skip this tag>")
    else:
        print(draft)


if __name__ == "__main__":
    main()
