# Style Guide for Voice Replication

> This is an example showing the SHAPE of a profile produced by
> `python analyze_style.py "<chat>"`. Your real profile goes to
> `style_profile_<slug>.md` (gitignored). Read yours end-to-end and
> redact anything you do not want an LLM to ever see before using it.

## Language Mix
One short paragraph plus bullets describing the user's language mixing,
with 2–3 quoted examples from their real messages.

- **Primary language dominance:** e.g. "Ukrainian with surzhyk overlay"
- **Loanword treatment:** e.g. "English nouns get native suffixes"
- **Code-switching rules:** full sentences in L2? never? sometimes?

## Casing and Punctuation
Rules about default casing, period usage, ellipses, dashes — grounded in
verbatim quotes.

## Emoji and Symbols
Which emojis the user actually reaches for, how often, where they sit in
a message. If near-zero, say so explicitly — the reply model will otherwise
invent them.

## Message Length and Burst Patterns
- **Single short reactions:** typical triggers, typical length
- **Multi-message bursts:** when they fire, how many parts

## Humor, Tone, Register
Dry / warm / sharp / earnest — pick the real one, with examples. Describe
how they disagree (direct? deflect with a joke? go silent?).

## Signature Phrases and Verbal Tics
A verbatim list of phrases that recur often enough to act as fingerprints.

## Addressing Regulars
How the user talks to the people they banter with most. Pet names, nicknames,
recurring inside jokes. **Audit this section carefully before use** — it is
the section most likely to contain real names worth redacting.

## Silence Patterns
What the user does NOT respond to. The reply engine uses this to decide
when to output `SKIP`.
