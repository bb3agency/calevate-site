# Handing a live caller to a person: what is achievable, and what is not (D-533)

**Question asked (the founder, 4 Sep 2026):** *"if the call is to be forwarded to a real
human then how is it handled? And to which number is the agent supposed to forward the call
to? can it connect to a list of numbers ... the ai agent first gives context about what
happened so far in the call and why it is handing the call to a human ... it should work
like that with industry standards."*

**Where it stands (11 Dec 2026).** On our own call loop (`ENGINE=pipecat`) we hold the
carrier account (`apps/api/engine/carriers.PlivoCarrier`), so the whisper is built: a warm
hand-over over Plivo's Multiparty Call (`apps/api/engine/plivo_mpc.py`). The caller waits in a
room of their own; the person is rung into it and hears who is calling and the agent's reason
(`agents/handoff.whisper_words`), and only a person who presses the key joins. Nobody joining
sends the caller back to the agent, as after a plain transfer nobody answered. It is off unless
an operator names the business in `warm_hand_over_tenant_ids`, and stays so until a real call
proves it (`runbooks/carriers.md`, Plivo, "Warm hand-over"). On Bolna nothing below has changed:
the engine places the leg on its own account and there is no whisper. Sections 1 and 2 are the
reasoning for that engine.

**Answer in one paragraph (4 Sep 2026, for the rented engine).** The industry standard he is describing is a WARM (attended)
transfer with a *call whisper* — the person answering hears a short summary while the caller
still hears ringing, and presses a key to accept.

⚠ **THIS PARAGRAPH SAID THE WHISPER WAS "NOT ACHIEVABLE ON THIS DEPLOYMENT" BECAUSE "THIS
REPOSITORY HOLDS NO TELEPHONY CREDENTIAL OF ANY KIND", AND THE SECOND HALF HAS BEEN FALSE
SINCE D-614.** `Settings.plivo_auth_id` / `plivo_auth_token` are declared fields carried in
the `calevate-pipecat-worker` secret set. What is actually missing is narrower and is a
READING, not a credential: no transfer grammar for that carrier can be read from here.
`api.plivo.com` and `www.plivo.com` both answer `curl: (56) CONNECT tunnel failed,
response 403` from this container (measured 21 Sep 2026), and a search of the whole pinned
`pipecat-ai==1.10.0` tree for `api.plivo.com` returns exactly one line — the hangup at
`serializers/plivo.py:184`. **UNKNOWN**, in those words: how a live leg is redirected, how a
second leg is bridged, whether the carrier can whisper and require a keypress, and which
parameter presents the second leg's CLI.

So the whisper is now DECLARED AND UNIMPLEMENTED rather than impossible. The shape is built
— `apps/api/agents/transfer_providers/` carries the contract, `handoff_execution.py` places
and settles the attempt, and `transfer_providers/plivo.py` is the adapter that will hold the
grammar, `contract_verified = False` and raising until somebody reads a page. What ships
today is still a **cold (blind) transfer to ONE number chosen before the call**, from an
ordered roster, honouring business hours, with the handover recorded and a call-back booked
when nobody answers. This document records why, at the evidence class each claim carries, so
the next person does not re-derive it — or, worse, promise the whisper.

---

## 1. Who places the transfer leg

**The ENGINE does.** Established from two independent sources that agree:

* **VERIFIED-OSS** — `bolna-ai/bolna@cd2e192`, `bolna/agent_manager/task_manager.py:3107-3360`,
  read 4 Sep 2026 (raw.githubusercontent.com is reachable from this container; `www.bolna.ai`
  is not). The `transfer_call` branch does **not** bridge anything itself. It POSTs a payload
  — `{call_sid, provider, stream_sid, from_number, execution_id, …}` — to a URL, and
  *whatever answers that URL performs the redirect at the telephony layer*. When the tool
  carries no `url`, the URL comes from the deployment's own `CALL_TRANSFER_WEBHOOK_URL`
  (`:3181-3183`), i.e. the vendor's own transfer service. The log line at `:3266` reads
  *"Response from the server after call transfer"*, and the exception handler reads
  *"Transfer webhook did not respond (call likely redirected)"*.
* **VERIFIED-VENDOR-DOCS** — the pinned mirror. `TransferCallData`
  (`bolna-findings/mirror/pages/api-reference/agent/v2/get_agent_execution.md:270-328`)
  models the transferred leg as an object of its own with `provider_call_id` ("Unique ID of
  the call from the Telephony Provider"), `from_number` ("Phone number which is making the
  transfer call"), `duration`, `cost` and `recording_url`. A leg with its own provider call
  id, its own duration and its own cost is a leg somebody else placed.

**Could we take it over?** In principle yes: `TransferCallToolParams.url` is documented as
*"Link of the URL to control the transferring of call"*
(`.../api-reference/agent/v2/create.md:1174`) and the OSS honours it. Pointing it at us is
the seam through which a warm transfer, a whisper and a real hunt list would all become
possible. **It is not taken, and the reason is not a preference.** Performing the redirect
means calling the telephony provider's API for the account that owns the live call, and this
repository then held no such credential for the engine's account (D-05 puts the carrier
account on the client's side, connected to the engine — the vendor's own "connect your Plivo
account" flow). An endpoint that received that POST and could not
redirect would leave the caller listening to an agent that has been told the transfer
succeeded, which is worse than the cold transfer we ship.

## 2. Why there is no whisper

A whisper is a property of the leg the caller is on. The mechanism, on the carrier this
product runs on:

* **VERIFIED-VENDOR-SDK** — `plivo/plivo-python@master`, read 4 Sep 2026.
  `plivo/xml/DialElement.py` carries `confirm_sound`, `confirm_key` and `confirm_timeout`;
  `plivo/resources/calls.py:299-338` is the live-call redirect (`POST /Call/{call_uuid}`
  with `legs` ∈ {aleg, bleg, both} and `aleg_url`). So the shape is: redirect the caller's
  leg to XML of ours that `<Dial>`s the destination with a `confirmSound` URL — the human
  hears our summary while the caller hears ringing, and a key press accepts.
* **WEB-SEARCH RELAY** (`plivo.com` is egress-blocked from this container, 403 on CONNECT,
  measured 4 Sep 2026): Plivo's own "Confirm to answer call" page describes `confirmKey` as
  *"the digit to be pressed by the called party to accept the call"* and `confirmSound` as a
  URL requested for a `Play`, `Speak` or `Wait` element. This corroborates the SDK reading;
  no page was fetched, and nothing in our code moves on the relay alone.

**Every one of those calls needs credentials we do not have, on an account that is not
ours.** Nothing in the engine's own documented surface plays audio to the called party:
the transfer tool has a *pre-tool message* (what the agent says to the CALLER) and a
*pre-call webhook* (a notification to OUR SERVER). Neither reaches the human's ear.

**What ships instead is the founder's own stated second choice**: a message on the
destination's phone as it rings, carrying the reason and the summary. ⚠ **That message has
no channel today** — no WhatsApp Business Account, and SMS to an Indian handset needs a
DLT-registered template through a registered sender. `workers/handoff._send_brief` logs and
raises `handoff_brief_channel_absent`; OPERATIONS §2 gate 46d is what closes it. **Until
then the person answering is told nothing before they pick up, and the client's screen says
so in those words.**

## 3. Why the hunt list is not tried in turn during the call

**VERIFIED-OSS** — `task_manager.py:3116-3126`. The engine latches on the first transfer:

> `if self.has_transfer: … "Call transfer already in progress. Wait silently for the user to
> be connected; do not transfer again."`

and the branch is selected by NAME (`if called_fun.startswith("transfer_call")`, `:3107`),
so the latch covers every transfer tool on the agent however many are configured. Publishing
one tool per roster member would therefore produce an agent that silently tries exactly one
of them. The vendor's own guidance points the same way: *"Multiple departments? Add separate
transfer functions for Sales, Support, Billing — each with its own phone number and trigger
description"* — multiple numbers are multiple INTENTS, not failover
(`bolna-findings/mirror/pages/tool-calling/transfer-calls.md`). On failure the same page
says only *"Have a fallback plan if the destination is busy or unavailable"*; **no mechanism
is documented, and what the CALLER hears when nobody answers is unknown** (OPERATIONS §2
gate 45(d)).

So "tried in turn" is honoured by **choosing before the call**: `agents/handoff.on_duty`
walks the roster in order and returns the first member who is active and inside their hours,
and that number is published as the agent's single destination. The miss is caught
afterwards: `transfer_call_data.status` ∈ {no-answer, busy, failed, canceled} settles the
attempt `unreached` and books the caller a call-back at the soonest lawful time.

## 4. What was built, and where each decision landed

| The founder's decision | What ships | Achievable as asked? |
| --- | --- | --- |
| One ordered hunt list, no departments | `agent_handoff_members` — ordered, per-agent, RLS'd, edited as one whole-list PUT | **Yes**, resolved before the call rather than during it |
| A spoken whisper before bridging | Nothing on the human's ear; a brief queued to a channel that does not exist yet | **No** — §2, gate 46d; deferred by the founder 4 Sep 2026, see §4a |
| Try the next number, then a call-back | The call-back, booked automatically from a leg nobody answered | **Half** — §3 |
| Never transfer outside business hours | The publish carries NO transfer tool at all outside every member's hours | **Yes**, and structurally rather than by prompt |

The fourth is worth its own sentence, because it is the one place this platform's
constraint helped: the destination is fixed when the agent is published and no instruction
reaches a running call, so "do not transfer after 9pm" written into a prompt would be a
request to a model. `handoff=None` means the adapter emits no tool and the model has nothing
to fire. **Unknown hours count as nobody on duty** — the deliberate inversion of FLOWS §3's
"24/7 by default", because the thing at stake is a named person's private mobile rather than
whether an AI answers the phone.

## 4a. Two founder decisions, and what each one settled

**4 Sep 2026 — the carrier-owned leg is DEFERRED, not rejected.** §5 below was put to the
founder with its full cost: a carrier relationship and its DLT consequences, the in-call
latency budget moving onto our own infrastructure, and a reversal of D-05's "the client
holds the connection". The answer was *"not now — ship what works"*. The design in §4 is
therefore CONFIRMED rather than a compromise, and this document exists so that nobody
re-derives §2 and §3 from scratch when the question comes back. **What reopens it, named
rather than left to judgement**: a paying client asking for the whisper by name, or this
deployment taking a carrier account for another reason (number provisioning is the likely
one). At that point §5 is the work and none of it has to be re-established.

**5 Sep 2026 — the transferred leg's recording is OURS.** The decision half of gate 46b is
closed: *treat it like our own recordings*. It is fetched into `calls.transfer_recording_url`
by the same copy stage, expires on the tenant's own retention policy, and is destroyed or
scheduled by the same erasure — so the third row of the table above ("the second recording
exists and we do not hold it") is no longer the state of this system. Two things are worth
recording because they shaped the change:

* **It joined the existing machinery.** `_sweep_objects_in_batches` went from "one key per
  row" to "the keys on this row"; `_erase_recordings` needed no new logic at all, because
  its loop was already per object and `recording_erasure_holds` was already unique on
  `(tenant_id, object_key)`. A SELECT emitting one row per OBJECT was rejected: a call's two
  objects could then fall either side of a batch limit, and the pointer clear would null
  both while one object was still in the bucket.
* **The caller notice was wrong in the dangerous direction.** It said the second recording
  was kept by the platform "and not by us" and carried a marked blank for a period nobody
  could state. Both it and the client's own screen now say the recording does not stop when
  a caller is put through, that it is kept for the same period as the rest of the call, and
  that the erasure right reaches it — which is what makes the spoken "this call is being
  recorded" true of the whole call rather than of its first half.

WHAT IS STILL UNKNOWN ABOUT THAT RECORDING, and is the narrowed gate 46b: whether the fetch
needs a credential we do not send (an open question about the FIRST leg too, and always has
been), whether the object is the transferred leg alone or the whole bridged call, and —
the half with a data-protection consequence — **whether the platform keeps its own copy
after we have ours, and for how long.** Our erasure reaches our object and cannot reach
theirs.

## 5. What would change the answer

1. **A carrier account held by this deployment** (Plivo or Exotel auth id + token, on the
   account that owns the caller's leg). That is the whole of it: with one, the transfer tool's
   `url` points at our voice-runtime, we redirect the caller's leg to our own XML, and the
   whisper, the sequential hunt and a real warm transfer all become ordinary work. It is a
   commercial decision (D-05 puts the connection on the client's side), not an engineering
   one, and it would move the in-call latency budget and the DLT story with it.
2. **A WhatsApp Business Account and one approved template** — gate 46d. This does not buy a
   whisper; it buys the founder's second choice, working.

## 6. Facts that could NOT be verified, stated as such

* **What the caller hears when the destination does not answer.** Not documented anywhere in
  the mirror. Gate 45(d).
* **Whether `reason` and `summary` are really the model's own tool arguments.** The OAS
  declares only `call_sid` on the tool's `parameters` while the transfer-call page names
  `%(reason)s` and `%(summary)s` as available substitutions. We declare them; a wrong guess
  yields empty strings, never a broken transfer. Gate 46.
* **Whether the transferred leg's `cost` is already inside `total_cost`.** Gate 46c. Nothing
  meters it (hard rule 7).
* **Whether the platform keeps its own copy of the transferred leg after we have fetched
  ours, and for how long.** Gate 46b, narrowed. We now hold and erase our own copy (§4a), so
  what is left is the vendor's — our erasure reaches our object and cannot reach theirs.
* **Whether the recording endpoint needs a credential we do not send.** The changelog says
  it *"enforces access controls at the Bolna layer"* and `storage._fetch_recording` sends
  none. ⚠ That is an open question about the FIRST leg too and has been since the endpoint
  changed; the transfer leg inherits it and introduces nothing new.
* **Whether the hosted platform runs the OSS code read above.** The mirror and the OSS agree
  on every point this document turns on, which is the strongest available evidence and is
  still not a measurement. `api.bolna.ai` is unreachable from this container and no
  credential exists here.
