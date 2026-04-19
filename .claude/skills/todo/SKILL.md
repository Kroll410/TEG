---
name: todo
description: Outstanding follow-up work for teg that was noted during a code review but not blocking a commit. Use when the user says "what's left", "finish the todos", "pick up where we left off", or asks to clear the TODO list. Not for debugging — these are specifically polish items that were identified during the 97ed30b review (persona router, director, interests, long-form mode). Each item has a concrete location and a clear acceptance check.
---

# todo

Follow-up work for `teg` identified during the 97ed30b code review. All core features (personas, director, interests, long-form mode, hostility carve-out, bot mode, reactive senders) shipped and tested — these are polish items.

When the user invokes this skill, pick the item they point at (or the first unchecked one) and work it through. After each item lands, remove it from this file and commit.

## Items

### 1. Document missing env vars in `.env.example`

`tg_common.py`, `main.py`, `director.py`, `interests.py`, and `vision.py` read several env vars that `.env.example` doesn't mention. A fresh clone following the setup skill will not know these exist.

Missing (grep `os.environ.get` in the repo to confirm the current set):

- `BOT_TOKEN` — enables bot mode (vs. user-account mode). Without it the bot runs as the user.
- `OPERATOR_USERNAME` — whose `@`-tags/replies are treated as operator directives in bot mode. Required when `BOT_TOKEN` is set and you want directive control.
- `TEG_DIRECTOR` — set to `0` to disable the director stage and fall back to the legacy dice roll. Default: on.
- `TEG_DIRECTOR_NOISE` — probability (0.0–1.0) that the director's pick is scrambled on one axis for surprise. Default `0.18`.
- `TEG_STANCE_EVERY` — how many replies between stance-distillation passes. Default `25`.
- Vision block (from the prior commit, also absent): `VISION_BACKEND`, `OLLAMA_VISION_MODEL`, `VISION_TIMEOUT`, `ANTHROPIC_API_KEY`. Add a commented-out section for these too.
- `TEG_ANNOUNCE_CHANGES` — referenced in the prior commit message; verify it's still wired before documenting.

**Acceptance check:** `grep -r 'os.environ.get' *.py | awk -F'"' '{print $2}' | sort -u` — every var returned should either appear in `.env.example` (commented if optional) or be intentionally internal. Match the existing style: one comment block per var explaining what it does and when to set it.

### 2. Decide on `tests/test_main.py` Debouncer fixtures

`make_debouncer` had `engine=MagicMock()` removed but `router=` was NOT added, yet the tests still pass. Confirm whether `Debouncer.__init__` accepts `router=None` or the tests are skipping the router path. If the former is intentional, fine. If the latter is accidental, add `router=MagicMock()` so the tests actually exercise the persona-switch path.

**Acceptance check:** Run `pytest tests/test_main.py -v` and read each test — every Debouncer-based test should either use a real/mock router or clearly not need one.

### 3. Consider covering director/interests with tests

`director.py` and `interests.py` shipped without unit tests. The pure helpers (`_extract_json`, `_validate`, `apply_randomness_floor`, `_parse_stance_array`, `_apply_decay`, `top_interests`) are easy to test and would catch regressions in the JSON-parsing paths that are the main failure mode for small LLM calls.

**Acceptance check:** A new `tests/test_director.py` and `tests/test_interests.py` exist, each covering at least: valid parse, malformed JSON fallback, out-of-enum rejection (director), decay math and thread-boost scoring (interests). No LLM calls — pure-function coverage only.

### 4. Verify the setup-teg skill still matches reality

`setup-teg` was written before personas, bot mode, director, interests, and long-form mode existed. A fresh user running through it won't learn about any of these. Walk the skill top-to-bottom and decide: extend it in place, or add a second "advanced setup" skill for the optional subsystems (personas, bot mode, operator directives).

**Acceptance check:** Either the setup skill mentions each major optional subsystem with a one-line "if you want X, set Y", or there's a separate advanced skill the setup skill links to at the end.

## When finished

Delete the item from this file. If the whole list empties out, delete the skill directory: `rm -rf .claude/skills/todo`. Don't let the file fossilize as a dumping ground — items here should be actively being worked down.
