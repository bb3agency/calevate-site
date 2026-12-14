# `processor_erasure_overdue` — a copy we deleted everywhere we can reach, and one place we cannot

**You were paged because an erasure worked and is still not finished.**

Our Postgres rows are gone. Our object-storage bytes are gone. The certificate was issued.
And a vendor that handled the calls still holds its own copy: either one that publishes no
way for us to delete one person's records (the speech and language legs), or the voice
platform, whose deletions code asks for and has not yet seen confirmed.

This runbook is the manual half of that obligation. It is short on purpose: the work is
one email and one command, and the reason it needs a runbook at all is that an obligation
discharged by a human with no record is one that gets believed rather than done.

---

## 1. What is actually true right now (read this before you write to anyone)

Each task names a processor by ROLE. What each role holds, and what to ask for:

| Processor | Vendor | Holds | The ids quoted |
| --- | --- | --- | --- |
| `telephony` | The carrier our own call loop runs on: Plivo (Exotel when the console selects it). Calls from before D-763 were on the carrier that decision removed (named in its row, ROADMAP §6), so an id from then goes to them | The caller's and the called number and its call detail records. We never ask Plivo to record. Opened only for erased calls that carry a carrier call id. | The carrier's own call ids (`calls.carrier_call_id`, the `CallUUID`). |
| `voice_engine_manual` | Bolna (D-1097) | Its copy of the calls: recordings, transcripts and call data. Its API deletes a whole agent and not one call, so the erasure job emails the request to support@bolna.ai itself, once (`apps/workers/engine_erasure_requests.py`), and the task moves to `requested`. A person still records Bolna's written answer. | One person: the platform's call ids. A client that left: its agent ids, and deleting an agent takes every call it ran. |
| `voice_engine` | ThinnestAI, the engine before D-1124 | Its copy of the calls, conversations and recordings of clients it served. Code asked for these deletions and closed the task itself while we held ThinnestAI's key; since D-1124 nothing in code reaches ThinnestAI, so an open task is listed under *Deletions to ask for* and closed by hand (§3, §6). | The vendor's call ids and, where one was looked up, the contact; for a tenant task, the account's agent ids. |
| `speech`, `llm` | Sarvam; Azure OpenAI / OpenAI / Google | Call audio sent to our own runtime before D-763 and the transcripts the post-call extraction pass reads (speech); conversation turns and prompts (language). Opened on TENANT erasures only — a per-subject task could never be closed, since neither keys its records on an id we hold. | None. The request is "delete what you hold for this customer of ours". |

`docs/evidence/subprocessor-erasure-reach.md` is the evidence file for the speech and language
rows; it was written when the engine was Bolna (deleted by D-639), so its engine sections are
history.

**Do not tell a data principal a vendor's copy is gone until its task says `confirmed`.** That is the whole reason this record exists.

---

## 2. Triage — the two halves have different owners

The alert splits the count. Read it before doing anything:

| Half | Means | Who fixes it |
| --- | --- | --- |
| `unasked` | The erasure opened a task and **nobody sent the request**. | Us, today. Start here. |
| `unanswered` | We sent it; the vendor has not replied in 30 days. | Chase the vendor. |

---

## 3. Do the work

**On the screen:** Operations, *Deletions to ask for* (`/admin/ops#vendor-deletions`). Each row
gives the words to send and the ids to quote; mark it sent, then record the answer with its
proof. Both are audited. ThinnestAI's `voice_engine` tasks are listed like the rest (§6).

**From a terminal**, when the console cannot load:

```
uv run python -m scripts.processor_erasure --tenant <tenant id> list
```

Run it once for each tenant the page names (`tenant_1`, `tenant_2`, … under Reference ids,
the first 20). The tasks are tenant-scoped, so `--tenant` is required and goes before the
command. On the production host, run it the way the other scripts in the alarm index are run:
`sudo -u calevate bash -lc 'cd /var/www/calevate && docker compose -p calevate -f compose.prod.yml exec -T workers python -m scripts.processor_erasure --tenant <tenant id> list'`.

Prints every open task of that tenant: the task id, which processor, how many days it has
been open, and **the vendor identifiers to quote**. Those ids are the point — a request that says "please
delete this person's calls" is unactionable at a support desk, and one that lists execution
ids is actionable.

**Bolna's requests are sent for you.** The erasure job emails support@bolna.ai the calls'
ids (or a client's agent ids) as soon as the erasure commits, from the operator sender
(`sender_operator`), and the row shows where and when. Replies go to the Reply-To address
(`notifications_reply_to`): watch that mailbox, and record Bolna's answer here. It is sent at
most once. If the row says the send **may not have gone**
(`engine_erasure_request_unconfirmed`), look for the reference in the sent mail or the email
provider's log: if it went, mark it sent; if not, send it yourself as below and mark it sent.
With no email set up nothing is sent (`engine_erasure_request_not_sent`) and the row waits for
you like any other.

**Send the request** for every other vendor. Nothing here mails them, deliberately: a tool that
can write to any vendor on behalf of a compliance obligation is a blast radius rather than a
control, and the wording is yours. A minimal sufficient message:

> Under our data processing arrangement, please permanently delete all data associated with
> the following call ids, including call recording audio, call detail records, transcripts and
> any derived or extracted fields, and confirm in writing with the date of completion.
> `<ids from the list command>`

For a **tenant** task the request is "everything you hold for this customer of ours": quote
the ids the task carries (a carrier's call ids, a third-party engine's agent ids and
knowledge-base handles), or, for `speech`/`llm`, the account and the date range.

**Record that you sent it:**

```
uv run python -m scripts.processor_erasure --tenant <tenant id> sent <task-id> --reference "<their ticket id>"
```

`--reference` is optional. A vendor who answers an email with an email gives no ticket id,
and inventing one is worse than the gap.

**Record what they said:**

```
uv run python -m scripts.processor_erasure --tenant <tenant id> answered <task-id> --outcome confirmed --note "..."
uv run python -m scripts.processor_erasure --tenant <tenant id> answered <task-id> --outcome refused  --note "..."
```

---

## 4. If the answer is `refused`

**This is not a failure for you to fix, and it is the most valuable thing anyone will learn
on this axis.** A vendor who says they cannot delete one caller's executions has confirmed
that the gap is structural, not procedural.

Two things follow, both outside this repository:

1. **Put it in front of whoever is negotiating the contract.** OPERATIONS §2 **gate 36** is
   the DPA deletion clause, and `docs/evidence/subprocessor-erasure-reach.md` §6 carries the
   exact wording it must contain. A refusal is the evidence that makes that clause a
   blocker rather than a nicety.
2. **Tell the client honestly.** The certificate's limitations register already says a copy
   exists and that removing it is a written request; a refusal means that request has been
   answered "no", and the client is entitled to know that before they answer their data
   principal.

---

## 5. What this runbook deliberately does not do

* **It does not escalate.** Four states, one direction, no ladder. If a task sits refused,
  the answer is a contract, not a workflow.
* **It does not let you close a task you did not act on.** `sent` only moves an `open`
  task and `answered` only moves a `requested` one, so re-running a command cannot reset a
  clock or launder a task somebody already answered.
* **It does not touch the certificate.** A certificate is a statement of what was true when
  it was issued and nothing back-fills it (hard rule 4). The task is the living record; the
  certificate stays as issued.

---

## 6. ThinnestAI tasks opened before D-1124

While ThinnestAI ran calls, code asked it to delete call content and contacts and closed the
`voice_engine` task on its confirmation (D-798, D-922). This release has no ThinnestAI adapter,
so a task still `open` or `requested` is the operator's: write to ThinnestAI's support with the
ids the list command prints (§3), quoting for a tenant task the account's agent ids, then record
the answer. Their copy cannot be reached any other way, so do not tell a data principal it is
gone until the task says `confirmed`.
