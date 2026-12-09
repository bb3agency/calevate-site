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
| `telephony` | The carrier our own call runtime used, removed by D-763 (named in its decision row, ROADMAP §6) | The caller's and the called number, its call detail records and the call audio, for calls placed on that runtime. Opened only for erased calls that carry a carrier call id, which ThinnestAI calls never do. | The carrier's own call ids (`calls.carrier_call_id`, the `CallUUID`). |
| `voice_engine_manual` | Bolna (D-1097) | Its copy of the calls: recordings, transcripts and call data. Its API deletes a whole agent and not one call, so the erasure job emails the request to support@bolna.ai itself, once (`apps/workers/engine_erasure_requests.py`), and the task moves to `requested`. A person still records Bolna's written answer. | One person: the platform's call ids. A client that left: its agent ids, and deleting an agent takes every call it ran. |
| `voice_engine` | The hosted voice platform that ran the call (ThinnestAI) | Its copy of the person's calls, conversations and recordings. Code asks for every deletion and closes the task itself (D-798, §6): each call's content is deleted (`DELETE /calls/{id}/content`) in whichever workspace holds it, and where the tenant has its own workspace the person's contact is erased there too (`DELETE /contacts/{id}`, D-691). The task is `confirmed` once ThinnestAI has confirmed every call and, for a contact, sent `contact.erased`. In our developer workspace the contact is shared with other businesses and is not erased; the task says `contact-not-asked`. A contact shown as `<id>=held` is waiting, by design, for our own copy of a connected call's recording inside the 90-day floor (D-810): the nightly retention sweep asks again and the contact is erased once the copy lands, the floor passes or the call ends unconnected (a booked dial the platform confirms it cancelled before ringing is closed as never connected at once, D-811). Such a task, and one whose call content deletion waits on the same rule (D-803), does not page `processor_erasure_overdue` while every call it still waits on is inside its floor; it pages once any one of its calls is ready and still not deleted, or a held call's floor date has passed (D-811, D-812; `list --all` shows the date); do not erase the contact by hand while it is held, because that deletes the only copy of a recording the floor keeps. A TENANT erasure's `voice_engine` task is settled by code too (D-922, §7 below): `erase_tenant_at_engine` deletes the account's agents, the contacts its calls created in our developer workspace and its own customer workspace, and confirms the task. | The vendor's call ids and the contact it deleted; for a tenant task on ThinnestAI, the account's raw agent ids (on another engine, its agent ids and knowledge-base handles). |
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
proof. Both are audited. `voice_engine` tasks are not there while we hold that platform's key, because
code closes them (§6). Once the key is taken out they are listed like the rest.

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

## 6. ThinnestAI: call content and call retention (D-798)

ThinnestAI deletes one call's recording, transcript, summary and collected fields on request
and keeps only the billing record (`thinnest-findings/mirror/snapshots/2026-10-15/pages/
api-reference/post-call/delete-call-content.md:443-589`). Three things ask for it, each
through the outbox job `delete_engine_call_content`:

* the nightly retention sweep, for calls past the shorter of the tenant's recording and
  transcript periods;
* a DPDP erasure, for the subject's calls;
* a tenant erasure, for every call the platform still holds for that client.

Each call records `engine_content_delete_requested_at`, `engine_content_deleted_at` and
`engine_content_recordings_pending`. A call still live or booked (409) is asked again in 30
minutes; anything not settled a day later is queued again by the retention sweep.

**A `voice_engine` task stuck in `requested`.** Ask, for the tenant:

```sql
SELECT engine_call_id, engine_content_delete_requested_at, engine_content_deleted_at,
       engine_content_recordings_pending
FROM calls WHERE split_part(engine_call_id, '@', 1) = ANY(<the task's vendor_refs>);
```

* `deleted_at` empty: the deletion has not succeeded. Read `engine_call_content_delete_failed`
  and the `engine_error` log lines for that tenant.
* `recordings_pending` above 0: ThinnestAI retries those files nightly; the backstop asks
  again each day and the task closes when it reaches 0.
* every call settled and the task's reference shows a contact above 0: ThinnestAI has not
  sent `contact.erased` for it. It can take three nights for a recording still being written.
  Past that, ask their support, then record the answer by hand (§3).

**Call retention.** Every workspace's `callRetentionDays` is the shorter of the tenant's
recording and transcript periods, capped at the plan's `planRetentionDays` (30 on
pay-as-you-go; `workspace/update-workspace.md:528-599`), never left unset, because unset keeps
transcripts with no end. Our developer workspace gets the new-tenant defaults. It is set when
a client's workspace is provisioned (`sync_engine_retention`) and read back hourly
(`sweep_engine_retention`). On `engine_workspace_retention_drift`, read the tenant's
`tenant_engine_workspaces.retention_error_code`: `engine_rejected` with a 403 is a key that is
not a full key; with a 400, a number above the plan's window (the plan changed; the next run
reads the new window); `engine_bad_response` means the platform answered with
another number, which is a question for their support.

## 7. ThinnestAI: a closed account's agents, contacts and workspace (D-922)

A tenant erasure on ThinnestAI opens its `voice_engine` task with `vendor_reference`
`engine-erasure-owed` and queues `erase_tenant_at_engine` in the same transaction
(`compliance/engine_tenant_erasure.py`). After commit the job (`workers/engine_tenant_erasure.py`):

1. looks up, by the numbers the erasure read before clearing them, the contacts this
   account's calls created in our developer workspace, leaving out any number another
   client's call there also reached, and records them on the task as held;
2. deletes nothing while one of the account's calls inside the 90-day floor has no
   recording copy of ours (log line `engine_tenant_erasure_held`; the same rule as §1);
3. deletes every agent of the account, in whichever workspace holds it (knowledge goes with
   the agent);
4. erases each recorded contact;
5. deletes the account's own customer workspace (the platform erases its contents 30 days
   later), never our developer workspace (`engine_tenant_erasure_workspace_refused`, a
   provisioning defect, if a row ever names it);
6. confirms the task once 3-5 are done.

A 404 or 410 counts as done, so a repeat is harmless. The nightly retention sweep queues the
job again for every tenant task still owed.

**A tenant task that stays open.** Read its `vendor_reference` and the latest
`engine_tenant_erased` / `engine_tenant_erasure_*` log lines for the tenant:

* log `engine_tenant_erasure_held` with `calls_waiting` above 0: waiting on our recording copy or the
  floor, by design. Nothing to do.
* log `engine_tenant_erasure_workspace_holds_numbers`: the workspace still rents a number
  (409). It is deleted on the first nightly run after the account's number hold ends and
  the offboarding releases the number (`runbooks/number-holds.md`). Do not release the
  number by hand to hurry this.
* `contacts-not-looked-up` (with `engine_tenant_erasure_failed`): the contact lookup failed
  for good, and the numbers it needed are already erased here, so code cannot repeat it.
  The agents and workspace are still deleted; code never confirms this task. Ask ThinnestAI
  support to find and erase this account's contacts in our developer workspace, then record
  the answer by hand (§3).
* `engine_tenant_erasure_failed` without that: a request failed after its retries. Read the
  `engine_error` lines for the tenant (a 503 or 429 clears on the next nightly run;
  `engine_key_not_full` needs a full key).

A tenant task opened before D-922 carries no `vendor_reference`; code does not settle it,
and it stays with the operator as in §3.
