# What works on each voice engine

ThinnestAI switches off after 31 Dec 2026, so a feature that only works there is a feature we
lose. This is the list, read from the code (D-1098). `tests/engine_parity_test.py` fails when the
two tables marked **checked** stop matching it, or when a file named here is gone.

Words: **yes** works · **absent** cannot be done there, and the screen hides it or says what
happens instead · **carrier** depends on the phone company in use · **best effort** works only
while the agent can still follow an instruction, and the screen says so. Nothing below has been heard on
a real Bolna call or a real call of our own loop: it is proved against the vendors' documented
shapes and our own stub servers.

## Product features

| Feature | ThinnestAI | Bolna | Own loop | Where |
|---|---|---|---|---|
| Test calls, free trial and paid, to the owner's phone | yes | yes | yes | `apps/api/agents/trial_calls.py` (there are no browser test calls on any engine) |
| End a test call from the screen | yes | carrier | yes | `can_end` on the test call, `apps/api/campaigns/workspace_routes.py`. On Bolna a waiting call is stopped by Bolna, and a ringing or connected one is ended by Plivo when it runs on a number of our own Plivo account, the shared trial number included (`apps/api/engine/bolna_line.py`). On a number Bolna rents, or on Exotel, which documents no way to end a call from outside, the button is not shown |
| Test chat with an agent | yes | yes | yes | `apps/api/agents/own_stack_chat.py` on our own keys |
| Voices, previews, speed, pronunciation | yes | yes | yes | `apps/api/engine/own_stack.py`, `apps/api/engine/sarvam_voices.py`, `apps/api/engine/cartesia_voices.py` |
| Cloning a voice from our console | yes | absent | absent | made in the voice provider's own console, then listed here; clients never clone |
| Languages, and changing language mid-call | yes | yes | yes | the agent's main language and the ones added to it; an agent with one language listens in that one (mixed with English) |
| Opening line and its A/B test | yes | yes | yes | `apps/api/agents/experiments.py` |
| AI and recording notices | yes | yes | yes | in the opening line on every engine; `packages/shared/src/calevate_shared/opening_notices.py` |
| In-call actions, look-ups, the caller's details on an incoming call | yes | yes | yes | `apps/api/reliability/engine_actions.py`, `apps/api/reliability/engine_lookups.py` |
| Opt-out, call-back and hand-over said on a call | yes | yes | yes | `apps/api/worker/engine_actions.py` |
| Hand-over to a person | yes | yes | yes | on our own loop a caller nobody picks up for comes back to the agent on the same call. Plivo moves a live call by request; on Exotel the call moves when our loop leaves it, which needs two more steps in the flow made by hand (`runbooks/carriers.md`). Until an operator turns on **The Exotel flow can put a caller through**, agents there offer a call-back instead (`apps/api/engine/carriers.py`) |
| Remembering callers | yes | yes | yes | ThinnestAI keeps its own memory; on the others the agent is told the last calls' summaries from our records (`apps/api/crm/caller_lookup.py`, setting `caller_memory_calls_recalled`), so an erasure clears it |
| A placed call recapping the last talk after hello | yes | absent | absent | ThinnestAI's own recap; elsewhere the agent brings an earlier call up only when the person does, and the screen promises no recap (`caller_memory_recaps`, `apps/api/agents/roster.py`) |
| Knowledge and company training | yes | yes | yes | ThinnestAI holds the documents; on the others the agent asks our store (`search_knowledge`) |
| Campaigns, lines at once, retries, voicemail | yes | yes | yes | `apps/workers/campaign_dispatch.py` |
| The client buying a number on its own screen | yes | yes | absent | `apps/api/campaigns/engine_number_routes.py`, one flow and one set of gates (`apps/api/campaigns/engine_number_purchase.py`). ThinnestAI rents it in the client's own workspace; Bolna buys it into our account under the client's own compliance application, which our team submits and the screen shows as Bolna reports it (`apps/api/campaigns/bolna_own_numbers.py`). On Bolna only once our written permission to supply numbers is recorded and Bolna sells them (not on a SIP trunk); otherwise, and on our own loop, the screen asks the client to contact us and an operator adds one from the admin console |
| Numbers: buy, record, attach, hold, release | yes | yes | yes | `apps/api/campaigns/engine_numbers.py`, `apps/api/campaigns/number_accounts.py`, `apps/api/admin/number_routes.py` |
| Someone ringing the shared test number back hears that it only places test calls | yes | yes, while switched on | absent | ThinnestAI's never-answering line agent (`converge_trial_line`, `apps/api/campaigns/engine_numbers.py`). On Bolna, while the console's **Answer callers who ring our test numbers back** is on (off by default, because every call answered is billed by Bolna per minute and runs on our keys), an agent of ours is mapped to each test number our Bolna account holds, says the fixed line and ends the call; its calls are no client's (`apps/api/campaigns/platform_line_answer.py`). Off, nothing answers, and Bolna's documentation does not say what a caller then hears. Our own loop hangs up, without an alarm (`apps/api/worker/voice_service.py`) |
| Numbers in the client's own name | yes | yes | yes | ThinnestAI in the client's workspace; Plivo and Bolna by request, Exotel recorded by hand (`apps/api/campaigns/new_number_papers.py`, `apps/api/engine/number_papers.py`) |
| Do-not-call | yes | yes | yes | our gate stops the dial on every engine; only ThinnestAI also keeps a copy (`apps/api/compliance/engine_dnc.py`) |
| Checking a forwarded number by ringing it | yes | yes | yes | `apps/api/forwarding/testing.py`, once a shared trial number is chosen; on Bolna a connected leg cannot be hung up, so it ends at its one-minute limit |
| Live calls | yes | yes | yes | `apps/api/live/topics.py` |
| Call review, after-call details, WhatsApp follow-ups, Pip's answers about calls | yes | yes | yes | one pipeline over our own records, `apps/workers/pipeline.py`. Bolna's transcript has no times, so on it a key moment is shown on its line and cannot be played from |
| The healer: speech habits and script | yes | yes | yes | `runs_our_call_rules`, `apps/api/engine/hosted_platform.py` |
| The healer: moving off a failed voice | yes | yes | yes | live on ThinnestAI, from the finished call elsewhere (`apps/workers/engine_signals.py`); every Clear voice on our key fails together, so the backup is Studio |
| The healer: ringing callers through to the owner's phone | yes | carrier, else best effort | carrier | `can_forward_line`, `apps/api/agents/service.py`. On Bolna a number of our own Plivo account is pointed at the owner's phone by Plivo and given back as it was (`apps/api/engine/carrier_hold.py`); every other number reaches the agent, told to hand each caller over with Bolna's transfer tool, which a broken agent may not do (`apps/api/engine/bolna_line.py`). Bolna documents no setting that sends every call to a phone |
| Drift: the live script against ours | yes | yes | yes | `apps/workers/engine_reconciliation.py` |
| Drift: each call setting | yes | yes | absent | `settings_drift`, `apps/api/engine/bolna.py`: every setting a publish sends, in the version that answers and the one that places calls, put back within half an hour; fields Bolna fills in itself are not compared. Our own loop reads the agent from our records on every call |
| Drift: places besides the phone | yes | absent | absent | nothing else answers on those engines |
| Alarms when money or a key runs out | yes | yes | yes | raised by the refusal that meets it; Bolna's wallet is also read every hour (`apps/workers/bolna_keys.py`) |
| What each call cost us | yes | yes | yes | attested prices; only ThinnestAI's own charge can be checked against ours (`apps/api/engine/charges.py`) |
| Erasing a person | yes | by request | yes | Bolna has no per-call deletion we may call, so the erasure job emails Bolna's support the call ids, once (`apps/workers/engine_erasure_requests.py`), and an operator records Bolna's written answer (`apps/api/compliance/processor_erasure.py`) |
| Retention and data export | yes | yes | yes | our own records |

## Agent settings a call ignores (checked)

Hidden from the screens by `settings_not_followed` (`apps/api/engine/hosted_platform.py`).

| Setting | Bolna | Own loop |
|---|---|---|
| `background_sound` | only on Plivo | followed |
| `emotion` | ignored | followed |
| `filler_lines` | ignored | followed |
| `keeps_asking` | ignored | followed |
| `loudness` | ignored | followed |
| `reask` | ignored | followed |
| `turn_detection` | ignored | followed |
| `waits_for_hello` | ignored | followed |

How our own loop follows the three it took up last (D-1118):

- **Background sound** is made from noise when the loop starts, not read from a recording, so it
  holds nobody's voice and needs no licence. It sits under the agent for the whole call and is in
  the recording. A real office recorded by us would sound better; it is one function
  (`apps/voice-worker/voice_worker/ambience.py`).
- **Asking again**: the model puts its unanswered question in other words, once, so no language
  needs a line written for it.
- **Turn detection** has three ways there: Silence (the pause alone), Ear (it also waits when the
  words are not a whole turn) and Silence + check (and the model is asked when the words cannot
  say). Smart is ThinnestAI's name for the last, and an agent saved on it is treated as that.
  Every agent without one of its own follows `own_loop_turn_detection`, which is Ear.

## What each adapter can do beyond the common contract (checked)

Every `runtime_checkable` protocol that any of the three adapters answers.

| Ability | ThinnestAI | Bolna | Own loop | Without it |
|---|---|---|---|---|
| `AnswersPlatformLines` | no | yes | no | ThinnestAI's never-answering line agent plays our message; our own loop refuses the call |
| `FindsPlacedCalls` | yes | yes | yes | Bolna has no search by our id: the agent's calls created around the dial are read, and each gives our id back |
| `BuysUnderApplications` | no | yes | no | a number is bought in the client's own workspace, or not by the client at all |
| `EndsSomeCalls` | no | yes | no | every call it can hang up, it can hang up whatever the line |
| `ForwardsLine` | no | yes | yes | ThinnestAI forwards the number itself |
| `HangsUpCalls` | yes | yes | yes | no End call button |
| `HoldsCatalogue` | yes | no | no | models come from our own list |
| `HoldsTrialLine` | yes | no | no | a trial number needs no lending step |
| `HostsVoices` | yes | yes | yes | |
| `NamesPlacedCalls` | yes | yes | yes | |
| `PlacesForwardingTests` | yes | yes | yes | |
| `ReadsDeliveries` | yes | no | yes | the call is read by its id instead |
| `ReadsNotices` | yes | no | no | nothing of ours uses them |
| `ReadsOptOuts` | yes | no | no | opt-outs come from the in-call action and the transcript |
| `ReadsProblems` | yes | no | no | the finished call names the problem (`ExecutionSnapshot.problem`) |
| `ReadsWorkspaceEvents` | yes | no | no | there are no client workspaces |
| `ReconcilesAgentSettings` | yes | yes | no | our own loop reads the agent from our records on every call |
| `ReportsAnswerSurfaces` | yes | no | no | agents answer the phone only |
| `ReportsCharges` | yes | no | no | our attested prices stand alone |
| `ReportsOwnKeys` | yes | no | no | every key is ours |
| `ReportsPlatformStatus` | yes | no | no | an outage is judged by our own failed requests |
| `RunsOwnModel` | yes | no | no | our model always runs |
| `RunsTestChat` | yes | no | no | the chat runs on our keys |
