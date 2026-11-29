# Waiting on the founder (29 Nov 2026)

Three items from the 0.7.0 audit wave that only the founder can close. Nothing below has
been changed in code; each says what happens today, what is needed and where it lives.

## 1. Telugu and Hindi words for three checks

What happens today: each check works in English only, and in Telugu and Hindi it does
nothing, because its word list is empty. Nothing is broken; the checks simply miss these
cases.

| Check | What the words are for | Entry in `packages/shared/src/calevate_shared/call_words.json` |
|---|---|---|
| "Are you an AI?" answer | Ways an agent might DENY being an AI ("I'm not an AI", "I'm a person"), so a test call that denies it fails | `opening_notices.AI_DENIALS` |
| Caller asks for English | Ways a caller says they do NOT want English ("I don't know English"), so that line is not read as a request to switch | `turn_checks._NOT_THAT` |
| Third person | Words for the agent speaking of the caller in the third person ("he"/"she"/"the farmer" instead of "you") | `turn_checks._THIRD_PERSON` |

Needed: the founder writes or approves the Telugu and Hindi words. Claude drafts a list
for review on request; nothing goes in without the founder's approval. Each entry has
`missing` and `notes` text saying what it is for.

## 2. A notice missing on a long opening

What happens today: when the opening line composed for one call is over 300 characters,
the engine adapter (`apps/api/engine/thinnest.py`, per-call first words) sends no opening
of its own. The engine then speaks the greeting stored at the last publish. If the AI
disclosure or recording notice was switched on after that publish, the call can go out
without it. The dial gate checks the words we compose, not what is sent.

Options:
- **Refuse that dial** until the opening is short enough or the agent is republished. This
  is the safest choice: no call ever goes out without a notice, but calls stop until it
  is fixed.
- **Republish automatically** whenever a notice setting changes, so the stored greeting
  always carries the notices. Calls keep going, and a long opening falls back to a
  greeting that is right.
- Both together.

Needed: the founder's choice. Notice behaviour is the founder's to decide, so no change
was made.

## 3. A call-back's consent lapsing after a delay

What happens today: the consent a caller gives for a call-back lapses at the promised time
plus a grace period (`apps/api/compliance/consent.py`, near line 741). A call-back delayed
past that point by a campaign pause (D-914), or moved later by the business, can be
refused at dial time as `consent_expired`. This happens only on accounts that require
consent.

Options:
- Keep the lapse. Later calls are refused, and the business is told so it can ask again.
- Extend the consent to the new time when the business moves the call-back, or when a
  pause ends.
- Extend it only up to a fixed limit, for example 7 days after the original promise.

Needed: a legal decision on how long a caller's "call me back then" consent covers a later
time.
