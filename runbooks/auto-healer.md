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

`/admin/ops/healer` lists every incident (unresolved first), every playbook with what it
does, how it proves the repair worked, its limits and whether it is paused, and the
ledger. An incident's states are `open` (detected), `mitigated` (acted, waiting to
verify), `escalated` (needs a person) and `resolved`.

The kill switches are console settings, changed on the configuration screen under
Auto-healer: `healer_enabled` (everything) and `healer_paused_playbooks` (comma-separated
playbook keys). The agent settings check (`engine_drift`) cannot be paused by either: the
same read-back silences an agent proven to have lost its truthful-answer rule.

## 2. A client's line is held (`agent_line_broken`)

Most of an agent's recent real calls failed or ended inside ten seconds. The playbook
`line_protection`:

1. repairs the agent's own settings, call-event endpoint and in-call actions once;
2. if calls still fail fifteen minutes later, holds the line: callers are handed to the
   client's backup phone where the voice platform can do it (on ThinnestAI the agent is
   paused and each of its numbers forwarded with `forwardTo`, cleared again on restore,
   D-743; `healer_forward_refused` if the platform will not ring that phone),
   otherwise they hear the neutral can't-take-your-call sentence; the agent's running
   campaigns are paused under `campaigns.paused_by_heal_id`; the client is told by
   dashboard notice, email and (once H-1 is closed) WhatsApp;
3. after at least thirty minutes, once the agent reads back cleanly and the platform has
   answered without errors for fifteen, gives the line back with a verified publish,
   resumes only the campaigns it paused, re-queues the attempts that failed during the
   incident, and watches the line for two hours;
4. if the line breaks again in that watch, holds it again and pages
   `healer_line_relapsed`; it will not give it back on its own after that.

To give a line back by hand: press "Mark as handled" on the problem on `/admin/ops/healer` (step-up). The
client can also press "Turn line back on" on their Line protection screen.

Line protection never touches the agent's script. If the cause is the script, the client
has a proposal to restore the previous version (`heal_proposals`); read it with them.

### 2a. A mistake on real calls, fixed as a draft on its line or campaign (`call_mistake_fix`, D-985, D-1005)

A real call showed a mistake kind (Training tab, "Mistakes on real calls"); the pipeline
opened a fix for that agent and kind (`call_mistake_seen`, `record`). The playbook:

1. finds the Inbound line or campaign the newest such call was on. A call on neither, or on
   one with no script, has no script to fix: the fix settles `no_job`, nobody is paged, and
   the owner's Training tab says so;
2. waits, looking again every `call_mistake_fix_wait_minutes`, while that line or campaign
   already has a Pip draft open, its script is hand-written, or the client's AI allowance is
   used up (the owner is told, with the AI help page); after `call_mistake_fix_max_waits`
   looks it hands the fix to you;
3. runs the kind's script check on that script. No line causes it, or only the opening or
   its notices do (never edited by the healer): handed to you as a platform rule
   (`call_mistake_fix_needs_person`, `attention`);
4. asks Pip for a fix of exactly those lines, billed to the client's AI allowance, written as
   the line's or campaign's own draft (`draft_mistake_fix`). A draft that could not be
   written or changed nothing is cleared and asked again, up to
   `call_mistake_fix_max_attempts`, then handed to you;
5. once written, the fix is `proposed`: the owner gets a dashboard notice and "Review it" on
   the Training tab, and keeps or discards the draft on the line's or campaign's page. The
   incident closes when they have.

Nothing is put live by the healer. What you do when it is handed to you: for a platform rule,
change it and mark the kind fixed on `/admin/ops/call-mistakes`; otherwise fix the line's or
campaign's script with the owner (view-as). Then "Mark as handled". Fixes the healer put live
on an agent's own script before D-1005 still show, and the owner can still Undo them. Every
fix is on `/admin/ops/call-mistakes` under "Script fixes". Pause it with the kill switch
`healer_paused_playbooks=call_mistake_fix`.

### 2b. Callers cannot hear an agent (`voice_fallback`, D-987)

Opened on the FIRST failure a caller heard on an agent: ThinnestAI's `voice_failed` on a
live call (`agent_voice_failed`), or a silent answered call the scorer finds in the call's
own figures (`agent_silent_call`: no turn at all, or no voice report). The playbook:

1. Studio agent (our Cartesia key): speaks one short probe line on our key (the first words
   of the agent's own greeting, at most `healer_voice_probe_max_chars`) and reads
   status.cartesia.ai; a failed probe pages `voice_probe_failed`. Clear agent: there is no
   preview of a catalogue voice on ThinnestAI's API, so the call is the evidence.
2. Moves the agent to its last working voice outside the failed voice's domain (a Studio
   agent goes to Clear; a Clear agent to Studio or another Clear voice), else to a voice
   you added and enabled for clients of the same gender and language. Always the same
   gender, so the agent's AI sentence stays word for word. Through the agent's normal voice
   change: a verified publish that flips its `byok` with the rung. A publish refused or not
   read back applied is undone and the next voice tried. Owner told (dashboard and email).
3. Limits: one switch per agent per `healer_voice_switch_window_minutes`; more than
   `healer_voice_breaker_agents` agents in `healer_voice_breaker_minutes` stops switching
   and pages `voice_switch_breaker`. Nothing to move to pages `voice_switch_no_fallback`.
4. Every `healer_voice_probe_minutes` it checks the failed voice. Studio:
   `healer_voice_restore_probes` passing probes in a row, Cartesia not reporting a fault.
   Clear: ThinnestAI reporting calls working, `healer_voice_clear_recovery_minutes` on the
   backup, no failure on any agent of that voice since, and
   `healer_voice_clear_recovery_calls` clean calls on other agents of it (or, with no other
   agent on it, `healer_voice_clear_blind_restore_minutes`). Then the own voice goes back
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
- **Track record.** `/admin/ops/healer` shows the last week's actions, failures, undone
  actions, dry-run steps and problems that came back; each resolved incident gets a draft
  summary from its ledger within `healer_summary_hours` (no model).
- **Pages for failures callers hear.** A second one on one agent inside
  `healer_page_repeat_minutes` (`caller_heard_failure_repeat`), failures on several agents
  of one voice or our voice key (`voice_domain_failing`, one incident for all), any
  `engine_call_own_key_failed`, a fast burn of the call objective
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

It never edits a script, the opening, the notices or the truthful answers. It does nothing
while `thinnest_call_instructions` is off, since the block rides only on our call rules. What
you do when a block is taken out: read the agent's calls, change the platform rule for the
kind and mark it fixed on `/admin/ops/call-mistakes` ("Speech-habit fixes" lists every
block). Pause it with `healer_paused_playbooks=speech_habit_fix`; a paused playbook leaves
blocks already in force as they are.

## 3. Every line on one engine (`engine_platform_outage`)

Several clients' lines on one engine broke together, that engine failed twice its spike
threshold of requests in ten minutes, or (ThinnestAI only) its own status reports calls down.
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

## 4. An incident needs a person (`healer_needs_person`)

A playbook ran out of attempts (`outbox_replay`, `engine_webhooks`, `workspace_retry`,
`agent_repair`) or met something it never acts on (`money_review`). Read the incident's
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
this", which opens Pip with the problem's ref written in the ask box (nothing is sent until
you press Ask). Pip reads the problem (`healer_incidents`, `healer_incident`), explains it
and suggests one of three confirmed actions, each going through the screen's own code:

- `healer_retry`: "Check again now" (`ops:manage`, no step-up).
- `healer_resolve`: "Mark as handled" with your reason (`ops:manage`, the same step-up
  word `resolve_heal_incident:<id>`); the reason is written to the ledger.
- `healer_attest_rate`, money only: attests the voice platform's posted per-minute rate
  (`platform:config`, step-up `attest_engine_minute_price:<engine>:<rate>`, audit
  `platform.engine_minute_price_attested`, the same function as the Rates screen) and closes
  the money problems it explains in the same transaction.

**Money problems (`money_review`).** When the healer hands one over it stores its finding on
the incident (for example "3 of 14 charged calls differ since 09 Oct 19:12 IST. premium: we
hold ₹2.50/min, charges imply ₹2.75/min. One rate explains all. Alarm open.") and puts the
same sentence in the page email. It re-reads the evidence hourly and closes the incident
itself when the alarm is clear and the calls charged after the newest attestation all match
(for `engine_charge_unmatched`: when any call since it opened carries a charge). The
evidence is read only from our own rows: `calls.engine_charged_inr` (recorded by the charge
reconciler), the minute rows in `usage_events` and `platform_engine_minute_prices`
(`apps/api/healer/money.py`). Pip's `healer_money_review` lists the calls that differ and
the posted rate each charge implies. **An implied rate is evidence, never a figure to
attest.** Read the posted rate in the voice platform's console, type it to Pip, and confirm
with your second factor. Calls already metered are not re-priced (hard rule 4).

## 5. Founder actions before every part works

1. **Calevate's own WhatsApp (OPERATIONS gate H-1).** Create the WhatsApp Business account
   (the same Meta Cloud API account D-91 chose for hot-lead alerts), get the three utility
   templates in H-1 approved, then set in the console: the access token (Secrets), the
   sending number id, `whatsapp_provider` = meta_cloud_api, `whatsapp_enabled`, and
   `healer_founder_whatsapp` = your own number. Setting the number in the console is the
   record of your opt-in; a number that only exists in the server environment is not
   messaged. Until then pages and client notices go by email and dashboard, and
   `/admin/ops/healer` says so.
2. **status.calevate.tech (OPERATIONS gate H-2).** Add a DNS record for `status` pointing
   at the VPS (proxied, like the other hosts), make sure the origin certificate covers
   it, and add this server block beside the site's other blocks in
   `infra/nginx/calevate.conf.template`, then deploy:

   ```nginx
   server {
       listen 443 ssl;
       listen [::]:443 ssl;
       server_name status.${ROOT_DOMAIN};
       include /etc/nginx/snippets/calevate-tls.conf;
       include /etc/nginx/snippets/calevate-origin.conf;
       include /etc/nginx/snippets/calevate-headers.conf;
       location = / { rewrite ^ /status break; proxy_pass http://127.0.0.1:3000; include /etc/nginx/snippets/calevate-proxy.conf; }
       location ^~ /_next/ { proxy_pass http://127.0.0.1:3000; include /etc/nginx/snippets/calevate-proxy.conf; }
       location = /v1/public/status { proxy_pass http://127.0.0.1:8000; include /etc/nginx/snippets/calevate-proxy.conf; }
       location / { return 404; }
   }
   ```

   Check the upstream ports against the other blocks before deploying; they are written
   here as the defaults, not read from the live box. Until then the page is at
   `https://calevate.tech/status`.

## 6. Turning it off

Set `healer_enabled` to off on the configuration screen. Lines already held stay held
(the hold is the safe state); give each back from `/admin/ops/healer` with "Mark as handled" once
you are ready.
