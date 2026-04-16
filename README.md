# TEG

A Telegram auto-reply bot that impersonates *you* in group chats.

> **What does TEG stand for?** Officially: *Telegram Echo Generator*.
> Unofficially, pick whichever expansion feels right on any given day —
> *Textually Engineered Ghost*, *Tireless Echo Gremlin*, *Totally
> Emulates (you), Gracefully*, *The Elegant Gaslighter*, or just "my
> dir was called `teg` and the name stuck". All of these are canonical. It watches
configured chats for @-mentions and forwarded channel posts directed at you,
then replies in your own voice using an LLM backend — either Anthropic's Claude
(via the `claude` CLI) or a local Ollama model.

The interesting part is not the bot — it's the pipeline that learns your voice
from your own Telegram history, and the auditing discipline that makes that
pipeline safe to run on a real account with real friends in it.

## What it does

1. **`style.py`** — pulls your own message bursts from a chat, with 10
   messages of context before and after each burst, and caches them locally.
2. **`analyze_style.py`** — sends those cached windows to Claude to distill
   a markdown style guide covering your mechanics, tone, humor, recurring
   phrases, and how you talk to specific regulars.
3. **`compress_profile.py`** (optional) — condenses the verbose guide into
   a short imperative one for smaller local models (7B-ish).
4. **`extract_voice.py`** (optional) — distills **only writing mechanics**
   from a secondary chat (no topics, no relationships) so you can layer
   extra voice variety onto another chat's profile without cross-chat leakage.
5. **`main.py`** — runs the live bot. Listens for mentions / forwarded
   channel posts, builds the recent thread, rolls behavior knobs (message
   count, creative mode, flirt gate, jailbreak-play-along), generates the
   reply through `reply.py`, and sends it under a per-chat send lock so
   multiple parallel tasks don't interleave.
6. **`test_reply.py`** — dry-runs the reply engine on a hand-written tag
   without touching Telegram, so you can iterate on the prompt safely.

## Privacy model — read before running

This project reads your chat history and sends parts of it to an LLM. That
is not hypothetical — it is the whole point. Before pushing `main.py` live,
you should understand and decide on each stage:

| Stage | What stays local | What leaves your machine |
| --- | --- | --- |
| `style.py` | Everything. Cache is `style_cache_<slug>.json` on disk. | Nothing. |
| `analyze_style.py` | Cache stays. | ~300 sampled windows (your messages + surrounding context, including other users' messages) go to the LLM backend. |
| `compress_profile.py` | Full profile stays. | The full profile text goes to Claude (always, even when `LLM_BACKEND=ollama`). |
| `extract_voice.py` | Cache stays. | Only your own message bursts go to Claude — no context_before / context_after / reply_to. |
| `main.py` (live) | Everything. | On each ping: the recent thread (configurable depth) + your profile go to the LLM backend. |

**Audit steps that are not optional:**

1. Open `style_profile_<slug>.md` after the first `analyze_style.py` run
   and read it. Redact any specific names, inside jokes, or claims about
   real people that you do not want the bot acting on. It is a plain
   markdown file — edit it in place.
2. Same for `voice_supplement_<slug>.md` if you use `extract_voice.py`.
3. Decide on backend. `LLM_BACKEND=claude` routes every reply through
   Anthropic. `LLM_BACKEND=ollama` keeps everything on your own machine
   (see hardware note below).

All generated data (`style_cache_*.json`, `style_profile_*.md`,
`voice_supplement_*.md`, `teg.session`, `.env`) is gitignored by default.
**Do not commit them.**

## Setup

1. Create a Telegram app at https://my.telegram.org/apps — you need
   `api_id` and `api_hash`.
2. `cp .env.example .env` and fill in credentials + `MY_USERNAME` +
   `TARGET_CHAT_TITLES` (exact chat titles, comma-separated).
3. `pip install -r requirements.txt`
4. Choose a backend:
   - **Claude** — install the [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code/overview)
     and make sure `claude` is on `PATH`.
   - **Ollama** — install [Ollama](https://ollama.com/), `ollama pull
     qwen2.5:7b-instruct-q4_K_M` (or whatever you set in `.env`), and
     leave it running.
5. First run of any script that uses Telethon (e.g. `style.py`) will
   prompt for your phone number and a Telegram login code. After that,
   `teg.session` caches the session.

## Recommended first run

```
python style.py "My Group Chat"           # builds style_cache_<slug>.json
python analyze_style.py "My Group Chat"   # builds style_profile_<slug>.md
# — open the profile, read it, redact anything sensitive —
python compress_profile.py "My Group Chat"    # optional, needed for Ollama
python extract_voice.py "Other Chat"          # optional voice supplement
python test_reply.py                          # dry-run before going live
python main.py                                # live
```

## Claude Code skill

If you use [Claude Code](https://claude.com/claude-code), this repo ships
with a setup skill at `.claude/skills/setup-teg/SKILL.md`. Invoke it with
`/setup-teg` and Claude will walk you through the whole pipeline above,
including pausing for the audit step on the generated profile.

## Hardware notes

The project was developed on an RTX 3060 Ti / 8 GB VRAM / 16 GB RAM — fine
for a 7B Q4 Ollama model. Claude backend has no local compute cost but each
reply costs an API call and about a second of latency.

## Project layout

```
main.py                  live bot
reply.py                 prompt assembly + post-checks
llm.py                   backend dispatch (Claude CLI or Ollama HTTP)
tg_common.py             Telethon helpers, slugify, env loading
style.py                 build message-burst cache for a chat
analyze_style.py         cache -> full markdown style profile (Claude)
compress_profile.py      full profile -> compact profile for local LLMs
extract_voice.py         cache -> voice-mechanics supplement (no topics)
test_reply.py            dry-run the reply engine without Telegram
tests/                   unit tests
examples/                sanitized example profile + voice supplement
.claude/skills/setup-teg Claude Code skill to onboard new users
```

## Tests

```
python -m pytest tests/ -q
```

## License

No license chosen yet. Treat the code as all-rights-reserved until one
lands here.
