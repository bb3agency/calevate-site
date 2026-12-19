# Runbook — the auto-healer

What it is: one registry of repairs the platform makes on its own (D-701,
`apps/api/healer/playbooks.py`), a per-minute tick that advances every open incident
(`run_healer`), a scorer that turns real calls into per-agent health four times an hour
(`score_agent_health`), and an append-only ledger of everything either did
(`heal_actions`). The operator's screen is `/admin/ops/healer`; the client's is
Settings → Line protection.

Ground rules: ids, codes and counts only; never a caller's or an owner's number in a
ticket, a log or a screenshot (hard rule 6). Production SQL goes through the audited admin
path (SECURITY-COMPLIANCE.md "Admin access path") and is read-only unless a step below
says otherwise.

---

## 1. Read what it is doing

`/admin/ops/healer` (D-1135) has, from the top:

- **Needs you now**: the problems a person has to act on, by client and then agent. Each says
  the mistake or fault, the line or campaign and the script line where known, how many calls
  and the last one, why it stopped, and one main button that opens the place to fix it or
  closes it. The count at the top of the page is these only.
- **Waiting for something else** (folded): nothing is being tried; the row says what it waits
  for (the agent to go live, a key, the owner's draft, the client's AI allowance).
- **Pip is on these** (folded): the healer is working; nothing is asked of you.
- **What Pip changed**: the last 7 days' repairs, undone changes, problems that came back, and
  problems closed without a repair, with why and for whom.
- **Scheduled checks**: one line per check however often it ran. A failed one says why and has
  the button for it.
- **What Pip can fix on its own** (folded): every playbook, how it proves a repair worked, its
  limits and whether it is paused.

A row's "Why?" holds what the problem means, what to do, every step the healer took and the
code for the logs. Its ⋯ menu holds Ask Pip to fix this, Check again now, the status page and
Mark as handled. An incident's states are `open` (detected), `mitigated` (acted, waiting to
verify), `escalated` (needs a person) and `resolved`; only `escalated` is in Needs you now.

### 1a. Waiting, closed, or yours (D-1135)

An open problem is one of three things:

- **The healer is working on it.**
- **It waits for something outside the healer** (`waiting_for`): the agent to go live on the
  engine in use, the engine's keys, the owner to keep or discard a draft, the client's AI
  allowance, or the carrier's keys. It is checked when that changes (within minutes), else every
  `healer_waiting_recheck_minutes`.
- **It is yours** (`escalated`). A key our own call service needs is both: it waits for the key,
  and it is yours because nobody else can save one.

One with no progress for `healer_overdue_hours` is emailed once (`healer_overdue`), with what it
waits for.

A problem that can no longer happen closes by itself with `closed_reason`, and is never counted as
repaired: `retired_engine` (every call behind it ran on an engine we removed), `agent_gone`,
`client_closed`, `cause_gone` (the script no longer causes it, or it has not shown for 30 days),
`not_in_script` (no line causes it; the speech rules have it), `duplicate`, `by_person`. A repeat
of an open problem is counted on it (`seen_count`, `last_seen_at`).

The ledger holds changes: a look that found the same thing as the last one writes no row. A
refusal is written with its code and sentence; any other failure with its class only.

The kill switches are console settings, changed on the configuration screen under
Auto-healer: `healer_enabled` (everything) and `healer_paused_playbooks` (comma-separated
playbook keys). The agent settings check (`engine_drift`) cannot be paused by either: the
same read-back silences an agent proven to have lost its truthful-answer rule.

## 2. A client's line is held (`agent_line_broken`)

Most of an agent's recent real calls failed or ended inside ten seconds. The playbook
`line_protection`:

1. repairs the agent's own settings and in-call actions once;
2. if calls still fail fifteen minutes later, holds the line: callers are handed to the
   client's backup phone where the line can do it (on Bolna a number of our own Plivo
   account is pointed at that phone by Plivo and given back as it was on restore,
   `healer_carrier_forward_refused` if Plivo will not; every other Bolna number reaches the
   agent, told to hand each caller over; `docs/ENGINE-PARITY.md`),
   otherwise they hear the neutral can't-take-your-call sentence; the agent's running
   campaigns are paused under `campaigns.paused_by_heal_id`; the client is told by
   dashboard notice, email and (once H-1 is closed) WhatsApp;
3. after at least thirty minutes, once the agent reads back cleanly and the platform has
   answered without errors for fifteen, gives the line back with a verified publish,
   resumes only the campaigns it paused, re-queues the attempts that failed during the
   incident, and watches the line for two hours;
4. if the line breaks again in that watch, holds it again and pages
   `healer_line_relapsed`; it will not give it back on its own after that.

An agent with no copy on an engine we can reach has nothing to read back or publish to, so its
line waits for it to go live (`agent_not_live`); its first publish there comes up held and is then
checked and given back as in step 3. When every call behind the hold ran on a retired engine, the
hold is lifted instead, with nothing published: the agent's next publish goes live unheld. Campaigns
the healer paused then stay paused until the owner starts them.

To give a line back by hand: press "Mark as handled" on the problem on `/admin/ops/healer` (step-up). The
client can also press "Turn line back on" on their Line protection screen.

Line protection never touches the agent's script. If the cause is the script, the client
has a proposal to restore the previous version (`heal_proposals`); read it with them.

### 2a. A mistake on real calls, fixed in its line's or campaign's script (`call_mistake_fix`, D-985, D-1038)

A real call showed a mistake kind (Training tab, "Mistakes on real calls"); the pipeline
opened a fix for that agent and kind (`call_mistake_seen`, `record`). The playbook:

1. finds the Inbound line or campaign the newest such call was on; for a call on neither, the
   agent's current line or campaign whose script shows the same cause. With none, or one
   archived or with no script, there is no script to fix: it closes, nobody is paged, and
   the owner's Training tab says so;
2. waits while that line or campaign already has a Pip draft open, or the client's AI
   allowance is used up (the owner is told, with the AI help page), until that changes. A
   hand-written script is looked at every `call_mistake_fix_wait_minutes` and handed to you
   after `call_mistake_fix_max_waits` looks;
3. runs the kind's script check on that script. No line causes it: closed (`not_in_script`),
   because the habit is the model's and the speech rules stop it on the call. Only the opening
   or its notices do (never edited by the healer): handed to you
   (`call_mistake_fix_needs_person`, `attention`);
4. asks the repair pass (`agents/script_heal`) to rewrite exactly those lines, billed to the
   client's AI allowance. The pass saves the script and puts it on that line's or campaign's
   calls, as the owner's Save does;
5. reads the check again: no line faulted, the fix is `fixed`; still faulted, it asks again up
   to `call_mistake_fix_max_attempts` times, then hands it to you. A draft from before the pass
   saved by itself stays `proposed` until the owner keeps or discards it.

One handed to you is read again when the agent or its script changes, and at least every
`call_mistake_fix_wait_minutes`: it closes once nothing is left to fix, and is repaired when the
script can be after all (never after its repairs were spent, which the client paid for).

What you do when it is handed to you: fix the line's or campaign's script with the owner
(view-as). Then "Mark as handled". Fixes the healer put live
on an agent's own script before D-1005 still show, and the owner can still Undo them. Every
fix is on `/admin/ops/call-mistakes` under "Script fixes": "With our team" only while its problem
here is open, "No script fix" once it closed with nothing in the script to change. Pause it with the kill switch
`healer_paused_playbooks=call_mistake_fix`.

### 2b. Callers cannot hear an agent (`voice_fallback`, D-987)

Opened on the FIRST failure a caller heard on an agent: a finished call showing its voice
failed (`agent_voice_failed`, `apps/workers/engine_signals.py`), or a silent answered call the scorer finds in the call's
own figures (`agent_silent_call`: no turn at all, or only the caller's words on the transcript; a call
with no figures is not counted). The playbook:

1. Speaks one short line in the failed voice on our key for it (the first words of the agent's
   own greeting, at most `healer_voice_probe_max_chars`), and for a Studio voice reads
   status.cartesia.ai. A failed probe pages `voice_probe_failed`. A Clear voice that Sarvam
   refuses for our key or an empty balance (402, 403) is handed to you, not switched: Sarvam
   also hears every caller, so an agent on a Studio voice would not hear anybody.
2. Moves the agent to its last working voice outside the failed voice's domain (a Studio
   agent goes to Clear; every Clear voice speaks on our one Sarvam key, so a Clear agent goes
   to Studio), else to a voice
   you added and enabled for clients of the same gender and language. Always the same
   gender, so the agent's AI sentence stays word for word. Through the agent's normal voice
   change: a verified publish. A publish refused or not
   read back applied is undone and the next voice tried. Owner told (dashboard and email).
3. Limits: one switch per agent per `healer_voice_switch_window_minutes`; more than
   `healer_voice_breaker_agents` agents in `healer_voice_breaker_minutes` stops switching
   and pages `voice_switch_breaker`. Nothing to move to pages `voice_switch_no_fallback`.
4. Every `healer_voice_probe_minutes` it checks the failed voice. Studio:
   `healer_voice_restore_probes` passing probes in a row, Cartesia not reporting a fault.
   Clear: the same passing probes, `healer_voice_clear_recovery_minutes` on the backup, and no
   failure on any agent of that voice in that time. Then the own voice goes back
   and is watched for `healer_voice_watch_minutes`; a failure in the watch puts the backup
   back, holds it and pages `voice_switch_relapsed`.
5. The owner choosing a voice at any time stands the healer down for that agent.

Each call is billed on the voice that spoke it: a call that began before a switch is metered
on what the platform says it ran on (`billing/engine_minutes.rate_key_ran`).

What you do when it pages: read the incident's ledger rows (both voice ids, the probe and the
status reading). Choose the agent's voice by hand in view-as if needed, then "Mark as
handled". Pause it with `healer_paused_playbooks=voice_fallback`; put it in dry run with
`healer_shadow_playbooks=voice_fallback`.

### 2c. The healer's own guardrails (D-987)

- **Dry run.** A playbook named in `healer_shadow_playbooks`, or shipped fewer than
  `healer_new_playbook_shadow_days` days ago, writes what it would do (ledger outcome
  `shadow`) and changes nothing.
- **Action breaker.** More than `healer_action_breaker_count` automatic actions across all
  playbooks in `healer_action_breaker_minutes` stops every pausable repair and pages
  `healer_action_breaker`.
- **Track record.** `/admin/ops/healer` shows the last week's repairs, undone changes,
  problems that came back and problems closed without a repair; each resolved incident gets a draft
  summary from its ledger within `healer_summary_hours` (no model).
- **Pages for failures callers hear.** A second one on one agent inside
  `healer_page_repeat_minutes` (`caller_heard_failure_repeat`), failures on several agents
  of one voice or our voice key (`voice_domain_failing`, one incident for all), any
  `engine_own_key_failed`, a fast burn of the call objective
  (`call_objective_fast_burn`). A single `voice_failed` with a healthy probe stays
  `attention` plus the owner's line.

### 2d. A speech habit, fixed in the agent's own call rules (`speech_habit_fix`, D-1089)

Some mistakes are how the agent talks, not a script line: the same opening or ending words,
a line said twice, a textbook word, words in brackets read out, a greeting mid-call, long
turns. Every hour (`heal_speech_habits`, :27) the playbook queues one step per agent with a
block being watched or such a habit on `speech_heal_min_calls` calls. The step:

1. reads the agent's newest `speech_heal_calls_read` calls (redacted text) for the words of
   each habit, keeping only words said on two or more calls, never a lead's name, a
   redaction mark or anything about AI or recording;
2. joins them to the block already in force, cuts the block to `speech_heal_block_max_chars`
   and writes it as a new row of `agent_speech_heals`; live apply republishes the agent's
   lines and campaigns, and the block is read last in their call rules
   (`voice.callInstructions`). The owner reads "Fixed on <date> · watching calls";
3. after `speech_heal_watch_calls` calls, keeps it when each habit shows on at most
   `speech_heal_fixed_max_calls` of them and the agent's other mistakes did not rise more than
   `speech_heal_worse_per_100_calls` per 100 calls; otherwise takes it out (the block before is
   in force again, republished) and raises `speech_habit_fix_rolled_back`.

A step that changes nothing is in the ledger when its outcome changes (`nothing_due`,
`nothing_found`, `watching`, `retired_calls_only`, `agent_gone`). Habits heard only on calls of a
retired engine are never written into the agent.

It never edits a script, the opening, the notices or the truthful answers. It does nothing on
an engine that does not run our call rules (`engine/hosted_platform.runs_our_call_rules`; Bolna
and our own loop both do). What
you do when a block is taken out: read the agent's calls, change the platform rule for the
kind and note the change on `/admin/ops/call-mistakes` ("Speech-habit fixes" lists every
block). Pause it with `healer_paused_playbooks=speech_habit_fix`; a paused playbook leaves
blocks already in force as they are.

### 2e. A mistake callers still hear, whatever was tried (`call_mistake_reaching`)

`/admin/ops/call-mistakes` works every state out from the checked calls on the voice engine in
use; nothing pressed there moves one. Every hour (`watch_call_mistakes`, :47) a kind still heard
on `call_mistake_item_min_calls` calls gets ONE item for our team, however many clients, agents
and calls show it. Its ledger row names the kind, how many calls, what was tried (stopped on
calls, agent rules, script fixes) and the newest calls. The item's link is
`/admin/ops/call-mistakes#<kind>`.

What you do: open the calls from the kind's row, change the rule named under "Why?", and note
what you changed. Do not close the item to say it is fixed: it closes by itself once
`call_mistake_enough_calls` calls in a row, for each client that had the mistake, do not show
it. One you do close opens again only for calls after that. After an engine switch it closes as
`no_longer_judged`, because the calls it was opened for say nothing about the new engine. Pause
it with `healer_paused_playbooks=call_mistake_reaching`.

## 3. Every line on one engine (`engine_platform_outage`)

Several clients' lines on one engine broke together, that engine failed twice its spike
threshold of requests in ten minutes.
Each engine is judged apart: the selected one, every engine an agent, line or campaign has not
been moved off yet (D-1097), and any engine that failed a request in the window. Calls are
never moved to another engine by themselves (`engine-switch.md` §8). The playbook
`engine_outage` opens one incident per engine (`engine_outage:<engine>`; the healer screen
names the engine beside the problem), posts "Calls are not connecting for some customers" on
the status page, holds the answering lines of the agents on that engine only, pauses their
running campaigns and pages. Every five minutes it retries the holds the engine refused and
checks that same engine for fifteen quiet minutes; then it gives back the lines it held and
marks the status post resolved. Dials are held per engine too (`engine/outage.py`), so
campaigns on a healthy engine keep dialling. An incident opened before outages were kept per
engine (`engine_outage:platform`) is read as the engine selected when it opened.

What you do: confirm with that engine's own status, and keep the status page title
honest: on `/admin/ops/healer`, the outage problem's **Change what the public reads** (or **Take it off the status page**). Do not resolve it by hand while the
platform is still failing: the holds would be lifted onto a dead platform.

### 3a. The same engine, when it is our own call loop

A loop that is down fails no request we could count, so every look at it that finds it down
(`read_voice_loop`, six a minute) counts as one failure of `pipecat`, as does a call it never took,
a call refused for want of a key, and a finished call whose hearing or model company failed. So:

- twenty of those in ten minutes (about three and a half minutes of a dead loop) open
  `engine_outage:pipecat` at the next scoring;
- no line is given back, by line protection or by the outage, until fifteen minutes pass without
  one. An agent on our loop always reads back (its record is ours), so this is the check that
  counts.

Nothing is counted while no agent is on the loop or its address is not saved. Callers do not wait
for any of this: while the loop is down the phone company rings the business's backup phone or
gives a busy line at once, and dials are held (`runbooks/voice-worker.md`).

### 3b. Our own call service (`own_call_service`)

Every five minutes (`watch_own_call_service`, `apps/workers/own_loop_heal.py`) the healer reads what
only our own loop can fail at and keeps one problem open for each, closed when the thing itself is
right. It pages nobody: each has its own alarm.

| Problem | Read from | What the healer does | What you do |
|---|---|---|---|
| A key is not saved | the console's settings | Names it and waits | Save it under Credentials and keys |
| A key is refused | the company itself, only while calls on it fail | Names it and waits | Save a working key; if it is accepted, look at the company's status and our balance there |
| The service is down or full | its `/healthz`, or Pipecat Cloud | Section 3a | `scripts/voice-loop-check.sh`, or the Pipecat Cloud panel |
| The service holds the wrong secret | its `/healthz`; on Pipecat Cloud, calls it did not take while our API refused a secret | On Pipecat Cloud sends it the saved one, which restarts it, at most twice, half an hour apart. On our own server nothing | On our own server put the console's value in `.env.voice` and restart the loop |
| It says it is well and takes no calls | `voice_loop_did_not_answer` in the last fifteen minutes | Section 3a | Suspect the last release: redeploy the image before it (`runbooks/voice-worker.md`) |
| Pipecat Cloud does not answer us | `pipecat_cloud_unread` | Nothing; calls go on | Check its private key, then its status |
| Our own server takes no calls and Pipecat Cloud does | `voice_loop_stood_in` | Nothing: callers are answered, and calls come back when it answers | `scripts/voice-loop-check.sh` on that server |
| Our call server's disk, processor or certificate, or it stopped reporting | `voice_server_disk`, `voice_server_steal`, `voice_server_certificate`, `voice_server_silent` | Nothing | The alarm's own row in `runbooks/alarm-index.md` |
| Plivo's balance is low | the five-minute reading | Nothing | Add money in Plivo's console |
| Plivo refuses our dials | `engine_dial_setup_refused` | Nothing | `runbooks/carriers.md`, Plivo |
| Every line is in use | `carrier_lines_busy` | Nothing: waiting calls go out as lines come free | Nothing |

A saved key is looked at within the next five minutes; "Check again now" looks at all of them
within one. Pause it with
`healer_paused_playbooks=own_call_service`.

Plivo's numbers are checked daily by a playbook of their own (`carrier_account`): one whose agent
answers and that something pointed elsewhere is pointed back. The "Phone number check"
(`number_reconcile`) only compares lists and alarms.

### 3c. What only a real account can prove

Do these once on production with an agent of our own, and write the date beside each.

| Gate | Do | Passes when |
|---|---|---|
| L-1 | On our own agent's Plivo number, save a backup phone, hold the line (make five calls that end inside ten seconds) and ring it | The backup phone rings within a few seconds, showing the number called, and the person and caller hear each other |
| L-2 | After it is given back, ring again | The agent answers |
| L-3 | Hold with no backup phone and ring | The polite line is heard, then the call ends |
| L-4 | Stop the loop for five minutes and ring | The backup phone rings or the line is busy, never silence; the outage opens, and closes fifteen minutes after the loop is back |
| L-5 | Save a wrong Cartesia key, then call a Studio agent | The caller hears the stand-in voice; the agent moves to a Clear voice; with the right key saved it goes back |
| L-6 | Save a wrong loop secret in the Pipecat Cloud secret set and ring | The problem opens within five minutes, the healer sends the right one, and the next call is answered |
| L-7 | On Bolna, hold a line whose number is on our Plivo account | Plivo rings the backup phone; after the restore the number is on Bolna's application again |

## 4. An incident needs a person (`healer_needs_person`)

A playbook ran out of attempts (`outbox_replay`, `agent_repair`) or met something it never acts on. Read the incident's
ledger rows on `/admin/ops/healer`, fix the cause with the runbook for the alarm that woke
it (`runbooks/alarm-index.md`), then press "Mark as handled". "Check again now" runs its next step
on the next tick; it is refused (409 `heal_incident_not_retryable`) for a problem the healer
never acts on and for a repair switched off in configuration.

A handed-over repair is still re-checked on its own cooldown (20 to 60 minutes, the
playbook's), not every six hours, and closes itself the moment the check passes; the screen
then says "Cleared on its own after it was handed to you". Failed re-checks of a
handed-over problem write no ledger rows. A problem closed after its alarm last fired is not
reopened by that alarm's quiet hour; only a fresh occurrence opens a new one (D-776).

## 4a. Ask Pip to fix it (D-776)

The healer is Pip's work. Every open problem on `/admin/ops/healer` has "Ask Pip to fix
this" in its ⋯ menu, which opens Pip with the problem's ref written in the ask box (nothing is sent until
you press Ask). Pip reads the problem (`healer_incidents`, `healer_incident`), explains it
and suggests one of two confirmed actions, each going through the screen's own code:

- `healer_retry`: "Check again now" (`ops:manage`, no step-up).
- `healer_resolve`: "Mark as handled" with your reason (`ops:manage`, the same step-up
  word `resolve_heal_incident:<id>`); the reason is written to the ledger.

## 5. Founder actions before every part works

1. **WHYB Voice's own WhatsApp (OPERATIONS gate H-1).** Create the WhatsApp Business account
   (the same Meta Cloud API account D-91 chose for hot-lead alerts), get the three utility
   templates in H-1 approved, then set in the console: the access token (Secrets), the
   sending number id, `whatsapp_provider` = meta_cloud_api, `whatsapp_enabled`, and
   `healer_founder_whatsapp` = your own number. Setting the number in the console is the
   record of your opt-in; a number that only exists in the server environment is not
   messaged. Until then pages and client notices go by email and dashboard, and
   `/admin/ops/healer` says so.
2. **status.whybvoice.com (OPERATIONS gate H-2).** The DNS record was added on 19 Dec 2026
   (proxied, to the server, like the other hosts) and the origin certificate covers it
   (`*.whybvoice.com`). nginx sends it to `https://whybvoice.com/status`
   (`infra/nginx/whyb.conf.template`), from the first release that ships that block.

## 6. Turning it off

Set `healer_enabled` to off on the configuration screen. Lines already held stay held
(the hold is the safe state); give each back from `/admin/ops/healer` with "Mark as handled" once
you are ready.
