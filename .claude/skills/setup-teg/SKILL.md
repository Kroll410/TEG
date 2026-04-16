---
name: setup-teg
description: Walk a new user through setting up the teg Telegram auto-reply bot from an unconfigured clone to a live `python main.py`. Handles credential collection, chat selection, style-pipeline execution, and — critically — the audit pause on the generated profile before anything goes live. Use when the user just cloned the repo, is holding a fresh `.env.example`, or asks how to "set up teg" / "onboard". Do not use for debugging an already-running bot.
---

# setup-teg

You are helping a user who has just cloned the `teg` repository and wants
to get from an empty `.env.example` to a running `python main.py`. This
skill encodes the pipeline the original author followed, including the
auditing steps that keep personal data from leaking.

**Primary goal: safety, not speed.** The user is about to build an LLM
impersonator of themselves using real messages from real friends. Do not
skip the audit steps. Do not skip the privacy explanation. If the user
pushes back on a step, explain the risk and ask them to confirm before
skipping.

**Your working directory is the repo root.** All scripts are run from there.

## Steps

Work through these in order. Don't batch — ask the user to confirm each
stage before moving on, because most of them produce files on disk that
the user needs to look at.

### 1. Sanity-check the environment

Run these in parallel and report results before proceeding:

- `ls .env.example` — must exist
- `python --version` — need 3.10+
- `claude --version` (only if they plan to use `LLM_BACKEND=claude`)
- `ollama --version` (only if they plan to use `LLM_BACKEND=ollama`)

If `claude` is missing and they wanted the Claude backend, point them at
https://docs.anthropic.com/en/docs/claude-code/overview and stop.

### 2. Explain the privacy model before they run anything

Before anything else, show the user this summary and get explicit consent:

> "The pipeline reads your Telegram history. `analyze_style.py` will send
> ~300 sampled windows of your own bursts **plus 10 messages of
> surrounding context from other people** to the chosen LLM backend. If
> you pick `LLM_BACKEND=claude`, those windows go to Anthropic. If you
> pick `LLM_BACKEND=ollama`, they stay on your machine. After the profile
> is generated, you will read it and redact anything you don't want the
> bot to act on. Confirm you understand before we continue."

Do not skip this paragraph even if the user is in a hurry.

### 3. Fill in `.env`

- `cp .env.example .env` (or Windows equivalent).
- Ask the user:
  1. Their Telegram `api_id` and `api_hash` from https://my.telegram.org/apps.
     If they haven't created an app yet, tell them to do that first.
  2. Their Telegram username, without the leading `@`.
  3. The **exact** title of the group chat they want the bot to reply in.
     Case-sensitive, must match the dialog title in their Telegram client
     precisely. If there are multiple, comma-separate them.
  4. Backend choice: `claude` or `ollama`. If they don't know, default
     to `claude` (lower setup friction, higher quality, non-local).

Write these into `.env` with `Edit` — do NOT echo `api_hash` back in plain
text in any visible tool output or final response. Treat it like a password.

### 4. Install dependencies

`pip install -r requirements.txt`

If Ollama backend: confirm they have the model pulled. Default is
`qwen2.5:7b-instruct-q4_K_M` — adjust in `.env` if they have a different
one.

### 5. First Telegram login

`python style.py "<chat title>"` will trigger Telethon's interactive login
the first time: it prompts for the phone number, then a code Telegram
sends to their app. **This is interactive** — tell the user to run it
themselves (`! python style.py "<chat title>"` in Claude Code so the
output comes back). Do not try to run it in the background.

After it succeeds, `teg.session` is created (gitignored) and subsequent
runs are silent.

### 6. Build the style cache

`python style.py "<chat title>"` produces `style_cache_<slug>.json`.

Report to the user: how many windows were built, the slug, the file size.
If the window count is under ~50, flag that the chat may be too quiet to
produce a useful profile and ask if they want to pick a different chat.

### 7. Build the profile — then PAUSE FOR AUDIT

`python analyze_style.py "<chat title>"` produces
`style_profile_<slug>.md`.

Once it finishes, **stop**. Open the profile with `Read` and show the user
the section headers. Tell them:

> "Read this file end-to-end now. It contains quoted snippets of your
> own messages and descriptions of how you talk to specific regulars.
> Redact any real names, inside jokes, or claims about people that you
> don't want the bot to act on. Edit the file directly — it's just
> markdown. Tell me when you're done."

Wait for explicit confirmation before proceeding. Do not move past this
step silently.

### 8. Optional: compress for Ollama

If they chose `LLM_BACKEND=ollama`, run
`python compress_profile.py "<chat title>"`. This always uses the Claude
backend regardless of the env var — mention that so they're not surprised.

If they chose Claude, skip this step.

### 9. Optional: voice supplement from another chat

If the user wants extra voice variety:

1. `python style.py "<other chat title>"` to build a cache for the
   secondary chat.
2. `python extract_voice.py "<other chat title>"` to produce a
   `voice_supplement_<slug>.md` that contains **only** mechanics — no
   topics, no relationships.
3. Open the supplement and let the user audit it (usually low-risk since
   it's mechanics-only, but still).
4. Add the secondary chat title to `VOICE_SUPPLEMENT_CHATS` in `.env`.

### 10. Dry-run

`python test_reply.py` — exercises the reply engine on a hand-written tag
without touching Telegram. If it fails, the profile or `.env` is
misconfigured. Fix before going live.

### 11. Go live

`python main.py`. Tell the user:

- The bot replies only to @-mentions of their username and forwarded
  channel posts (by design — no reply-to-me trigger).
- It rolls message count (1/2/3 @ 60/30/10), and 33% / 25% / 15% chances
  for creative / flirt / jailbreak-play-along modes per ping.
- Multi-part sends go out as a batch with a short delay between parts;
  only the first message is marked as a Telegram reply to the trigger.
- To stop the bot: Ctrl-C.

Remind them that `teg.log` (gitignored) will fill with per-reply
diagnostics including the roll values and the raw LLM output — useful
when a reply feels off.

## What NOT to do in this skill

- **Never print** `TELEGRAM_API_HASH` in visible tool output or your
  final response. Treat it as a password.
- **Never commit** `.env`, `*.session`, or any `style_cache_*.json` /
  `style_profile_*.md` / `voice_supplement_*.md` file. These are
  gitignored by default — if the user asks you to commit one, push back.
- **Never skip the profile audit** (step 7) to save a round-trip. That
  is the only human-in-the-loop moment between a raw LLM distillation of
  the user's private chats and a live bot acting on it.
- **Do not modify** the generated profile yourself on the user's behalf
  unless they explicitly ask. Suggest edits; let them apply them.

## If the user is resuming

If `.env`, `teg.session`, and at least one `style_profile_*.md` already
exist, the user is probably not setting up from scratch — they're
resuming or adding a second chat. Ask what they actually want to do
before walking through all 11 steps.
