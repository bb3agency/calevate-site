# Engine replacement, option B: run the call loop ourselves (2 Dec 2026)

Written when the engine of the time, ThinnestAI (since retired, D-1124), was closing on 31 Dec
2026; this file costs out running the call loop ourselves, which D-1125 chose.
**Figures to beat (the outgoing engine's rates):** Clear ₹2.00 to ₹2.50 per minute for STT,
telephony and voice; Studio, on our own keys, ₹1.00 per minute plus Cartesia's charge. Our
Gemini was billed on top of both.

**Evidence classes.**
- VENDOR-PUBLISHED: a vendor page read in this session, with its URL and the read date, 2 Dec 2026.
- THIRD-PARTY: a secondary site. Never used as a price.
- REPO: a value in this repository, which is a claim and not evidence (hard rule 11).
- ESTIMATE: my arithmetic or judgement, with its inputs named.
- UNVERIFIED: not found in a primary source.

**FX.** Every dollar figure is converted at the founder's planning rate of ₹95 = $1 (D-768, REPO).
That rate is a decision, not a market reading.

---

## 1. Telephony (India numbers, media streaming)

| Carrier | Streaming to our bot | Per-minute (INR) | Number rent | KYC / rules | Evidence |
|---|---|---|---|---|---|
| **Plivo (India region)** | Bidirectional WebSocket "Audio Streams" (Pipecat `PlivoFrameSerializer`, 8 kHz μ-law, hang-up built in). SIP trunking is a separate product, used by LiveKit. | **₹0.38 outbound, ₹0.38 inbound.** Streaming included. 30-second pulse. Recording free, stored free for 90 days. | **₹200 / month** for a domestic number | Only an India-registered business may rent an Indian number. KYC needs a COI or Udyam certificate plus a business PAN or GST. Outbound caller ID must be a Plivo-rented Indian number. Media stays in India. 140-series numbers need extra documents. | VENDOR-PUBLISHED: plivo.com/voice/pricing/in/ and plivo.com/pipecat/ (that page dates its rates "as of August 2026"); the India-calling and rent-india-numbers docs, read through search snippets. Plivo's SIP coverage page shows ₹0.60/min for "local numbers", which **conflicts** with ₹0.38. The dial-through rate must be confirmed in the console. |
| **Exotel** | AgentStream / Voicebot applet: WebSocket, 16-bit PCM at 8 kHz by default, 16 or 24 kHz optional (developer.exotel.com). Pipecat has `ExotelFrameSerializer`, which has **no hang-up path**. | **UNVERIFIED.** Exotel publishes no voice-minute or AgentStream price; AgentStream is quoted on request. Third-party figures run from ₹0.30 to ₹3.50 and contradict each other. | Activation fee plus monthly rental (amount unpublished) | KYC-ed account plus an ExoPhone. Promotional calls to DND numbers are blocked; service calls are allowed (exotel.com/blog/voice-call-api-in-india, 2 Sep 2026). | Developer docs VENDOR-PUBLISHED; prices UNVERIFIED |
| **Twilio India** | Media Streams exist | n/a | n/a | **Outbound calls to India can only be made from international (non-Indian) numbers.** Domestic inbound is listed as N/A; Indian toll-free can receive calls. | VENDOR-PUBLISHED: twilio.com/en-us/guidelines/in/voice. **Ruled out**: no local caller ID for outbound. |
| Tata Tele Business, Airtel IQ, Ozonetel, Knowlarity/Servetel | TTBS and Airtel market "voice streaming APIs" | No public price | — | — | UNVERIFIED. Sales-quote only. None has a Pipecat serializer (Acefone and Awaaz AI have community ones). |

**Numbers in the client's business name.** Plivo's KYC belongs to the *account*. Whether one
Plivo account can hold numbers KYC-ed in each client's own business name, through per-client
sub-accounts or compliance applications, is **UNVERIFIED** and is the first question for
Plivo. If it cannot, D-693's "numbers in their own business name" lapses until it is solved.

**Carrying the outgoing engine's numbers across.** Whether they could be ported to Plivo was
UNKNOWN.

## 2. STT (streaming, Telugu)

| Vendor | Streaming price | Telugu | Notes | Evidence |
|---|---|---|---|---|
| **Sarvam (Saaras v4 realtime)** | **₹0.49/min** pay-as-you-go. ₹0.45 Pro (₹9,999/mo plan), ₹0.41 Growth, ₹0.38 Business (₹1,99,999/mo). | Yes. **25.16% WER / 8.70% CER** on IndicVoices valid Telugu, the best commercial result there. | Server-side VAD endpointing replaces Silero and smart-turn. `silence_duration_ms` 500 brought end-of-turn to 1.31 s in Sarvam's own Hindi test. Accepts 8 or 16 kHz linear16. No published rate limits. **Sarvam ToS s.17.5 permits training on inputs (REPO, CLAUDE.md)**, so raw caller audio going to Sarvam is new processing that needs a legal update. | VENDOR-PUBLISHED: sarvam.ai/api-pricing; docs.sarvam.ai pipecat-production-guide. Independent: sthanika.ai/research/what-it-actually-said (24 Sep 2026). |
| **Deepgram Nova-3** | $0.0048 monolingual = **₹0.46/min**. $0.0058 multilingual = **₹0.55/min**. Growth plan: $0.0042 / $0.0050. | Yes (`te`, Nova-3 only). **28.12% WER / 10.62% CER**, same test set. | 150 concurrent streams on pay-as-you-go. Flux (turn-aware) does not list Telugu. | VENDOR-PUBLISHED: deepgram.com/pricing; developers.deepgram.com models-languages-overview. Independent: sthanika.ai. |
| Google Chirp 3 | Search snippets of the pricing page give **$0.016/min = ₹1.52** (0–500k min) for V2 Standard, which includes Chirp. The page itself would not render here. | te-IN in **Preview** | Streaming is supported on V2. No published Telugu WER for Chirp 3. | Price UNVERIFIED (snippet only); docs.cloud.google.com chirp-3 |
| ElevenLabs Scribe v2 Realtime | $0.22/hr = **₹0.35/min** | Not named on the page | Cheapest, but Telugu quality has no evidence | VENDOR-PUBLISHED: elevenlabs.io/pricing/api. Telugu UNVERIFIED. |
| AssemblyAI | $0.0025/min through LiveKit Inference | **The Voice of India benchmark reports errors of 100% or more on Telugu** | Ruled out for Telugu | arxiv.org/pdf/2604.19151 (snippet) |
| Azure, Gladia | No price retrieved | — | — | UNVERIFIED |

## 3. TTS (Telugu)

Spoken characters per call-minute drive the cost. The repo has modelled 360–600 (REPO, D-768,
D-978) and has used 540 as its assumption. Below I use **540 as the central figure**, with a
360–800 range (ESTIMATE). The Ops screen's measured fleet speaking rate supersedes it.

| Vendor | Unit price | ₹ per call-minute at 540 chars (360–800) | Telugu | Latency | Evidence |
|---|---|---|---|---|---|
| **Sarvam Bulbul V4 Flash** | ₹2.00 / 1k chars pay-as-you-go (₹1.60 Business) | **₹1.08** (0.72–1.60) | Yes (11 languages) | "Under 250 ms to first audio in production". 8 kHz output. WebSocket streaming. | VENDOR-PUBLISHED: sarvam.ai/api-pricing; sarvam.ai/apis/text-to-speech |
| Sarvam Bulbul V3 | ₹3.00 / 1k | ₹1.62 (1.08–2.40) | Yes | — | same |
| **Cartesia Sonic 3.6** (our key) | 1 credit = 1 character. Scale: $299 for 8M credits, overage $38/M. Startup overage $45/M. Pro overage $65/M. | Scale **₹1.95** (1.30–2.89). Startup ₹2.31. Pro ₹3.33. | **Yes (`te`)** | Not published | VENDOR-PUBLISHED: cartesia.ai/pricing; docs.cartesia.ai tts-models/latest. Concurrency is **15 TTS** on Scale, which caps simultaneous calls. |
| ElevenLabs Flash v2.5 | $0.04 / 1k chars | ₹2.05 | Not named | — | elevenlabs.io/pricing/api. Telugu UNVERIFIED. |
| Google / Azure TTS | Not retrieved | — | — | — | UNVERIFIED |

## 4. Orchestration and hosting

| Option | Cost | Notes | Evidence |
|---|---|---|---|
| **Pipecat, self-hosted** | Our VPS only | Our old loop used it (`pipecat-ai==1.10.0`). Sarvam now documents `SarvamRealtimeSTTService` on `pipecat-ai>=1.14`. **Smart Turn v3.2 supports 23 languages, and Telugu is not one of them**, so turn-taking has to come from Sarvam's server VAD or plain silence. | github.com/pipecat-ai/smart-turn; docs.sarvam.ai |
| Pipecat Cloud | **$0.01 per active minute (agent-1x) = ₹0.95/min**, plus $0.0005 per reserved minute | Our old `pcc-deploy.toml` targeted `ap-south` (REPO). The pricing page names no region. | VENDOR-PUBLISHED: daily.co/pricing/pipecat-cloud |
| LiveKit Cloud | Agent session **$0.01/min = ₹0.95** after the plan's included minutes. Third-party SIP $0.003–0.004/min (₹0.29–0.38). Ship plan $50/mo, Scale $500/mo. Concurrency: 20 on Ship, up to 600 on Scale. | Built-in turn detector covers 14 languages including Hindi, **not Telugu** | VENDOR-PUBLISHED: livekit.com/pricing; docs.livekit.io turn-detector (snippet) |
| LiveKit, self-hosted | VPS plus a LiveKit SFU and SIP server | Adds two daemons and a SIP trunk to Plivo. More moving parts than Pipecat over WebSocket. | — |

**Hosting reality (REPO).** Production is a **Hostinger India VPS with 1 vCPU and 3.8 GB**
running everything (DEPLOYMENT.md §2b, D-929). It has **no room for a call loop**, so a
separate India box is needed:
- Hostinger KVM 4 (4 vCPU / 16 GB): ₹1,099/mo introductory, ₹2,399 renewal.
- Hostinger KVM 8 (8 vCPU / 32 GB): ₹2,199/mo introductory, ₹4,399 renewal.
- Both exclude 18% GST. Mumbai is a listed location.
- Source: THIRD-PARTY for renewal prices; hostinger.com/in/pricing/vps-hosting for the introductory ones.

**Concurrency per box is not published** for Pipecat. The nearest data point is a LiveKit
community load test: about 25 sessions on an 8-vCPU ARM node with per-call Silero
(community.livekit.io, UNVERIFIED for us). Without Silero or smart-turn, our loop is mostly
I/O, so a KVM 8 box plausibly carries 25–40 calls. That is an ESTIMATE, and only a load
test settles it. Per-minute hosting is about ₹4,399 ÷ monthly minutes: **₹0.15 at 30k
min/mo, ₹0.04 at 100k** (ESTIMATE).

## 5. Per-minute cost model (₹, excluding Gemini)

Gemini 2.5-flash-lite adds about **₹0.11–0.15/min** (REPO, D-764, at ₹95), the same as today.

| Leg | **A: Plivo + Sarvam STT + Bulbul V4 Flash + Pipecat on India VPS** ("Clear") | **B: Plivo + Sarvam STT + Cartesia Sonic 3.6 + Pipecat on India VPS** ("Studio") | **C: Plivo SIP + Deepgram Nova-3 + Cartesia + LiveKit Cloud** |
|---|---|---|---|
| Telephony | 0.38 | 0.38 | 0.38 + LiveKit SIP 0.38 |
| STT | 0.49 | 0.49 | 0.55 (multilingual) |
| TTS at 540 chars | 1.08 | 1.95 (Scale) | 1.95 |
| Orchestration | 0.04–0.15 | 0.04–0.15 | 0.95 |
| **Total** | **₹1.99–2.10** (range 1.63–2.62 over 360–800 chars) | **₹2.86–2.97** | **₹4.21** |
| Benchmark | Clear ₹2.00–2.50 → **matches or beats** | Studio ₹1.00 + Cartesia (₹1.95) = ₹2.95 → **parity**. Our non-Cartesia legs cost ₹0.91–1.02 against ₹1.00. | Fails the target |

Not in the table:
- Plivo's 30-second pulse inflates short calls.
- Number rent: ₹200 per number per month.
- Sarvam's monthly plan fees only pay off at large volume. Pro pays off at about 1.2M+ min/mo (ESTIMATE). Pay-as-you-go is right for launch.
- Variant **A on Pipecat Cloud** adds ₹0.95, which breaks the target. Managed orchestration is the leg that kills price parity.
- Variant **A with Deepgram STT** instead of Sarvam costs ₹1.96–2.17. That avoids the Sarvam training clause, at about 3 points worse Telugu WER.

## 6. Latency risk

**Low, provided everything is in Mumbai:**
- Plivo India region keeps media in India (VENDOR-PUBLISHED). Its page puts a call about 50 ms from the nearest edge, but the edge list says Mumbai/Singapore.
- Bot on a Mumbai VPS.

**Unknown:**
- Where Sarvam's and Cartesia's inference endpoints sit (Sarvam's privacy policy allows processing outside India, REPO).
- Gemini TTFT from Mumbai. Our own measurement is needed.

**The main risk is turn-taking in Telugu.** Neither Smart Turn nor LiveKit's detector supports
Telugu, so the end of a turn is silence-based. Sarvam's guide shows 1.31 s from end of speech
to end of turn at 500 ms silence, and that is before LLM and TTS. A realistic first-audio
budget is 1.3 s (turn) + 0.3–0.6 s (flash-lite) + 0.25 s (Bulbul) ≈ **1.9–2.2 s** (ESTIMATE).
- Lowering `silence_duration_ms` trades that time against cutting callers off.
- The outgoing engine's latency is not on file here (UNVERIFIED), so no comparison is claimed.

**Bulbul vs Cartesia.** Bulbul states under 250 ms; Cartesia publishes no figure.

## 7. Restore cost: what tag `pre-pipecat-removal` holds (`85bf6084`, 13 Oct 2026)

Read with `git show`/`ls-tree`; the working tree was never checked out.

**What the loop covered:**
- `apps/voice-worker/`, about 14,000 lines across 27 files:
  - `pipeline.py` (1,937): transport → STT → aggregator → LLM → output guard → TTS;
  - `carrier.py` (1,060);
  - `knowledge.py` (1,680);
  - `meter.py`, `call_tools.py`, `lifecycle.py`, `recovery.py`, `sink.py`, `memory.py`.
- It ran on Pipecat Cloud, `agent-1x`, region `ap-south`, `min_agents = 1`.
- **STT:** Sarvam `saaras:v4` through the legacy `SarvamSTTService`, with Silero VAD and LocalSmartTurnV3 (stop_secs 3).
- **TTS:** Sarvam Bulbul and Cartesia (`CartesiaTTSService`). Gnani was staged but unwired.
- **LLM:** OpenAI-compatible and Azure services, with Gemini 2.5 over the OpenAI-compat endpoint.
- **Control plane:** `apps/api/engine/pipecat.py` (2,063 lines). The database is the whole interface to the worker.

**What was missing:**
- **The carrier.** The only working carrier was **Vobiz, which is banned (D-950)**. `apps/api/engine/plivo_carrier.py` (135 lines) **refuses every operation** because plivo.com was egress-blocked then. Only Pipecat's serializer hang-up existed.
- **Number buying.** Deliberately refused (D-596).
- **Live traffic.** Commit `eff2d79f2` (21 Sep 2026) says "nothing is deployed", and no production call on this loop is recorded.

**What it would take on today's base** (2,088 commits later):
- `EngineName` did not include `pipecat` (`packages/shared/src/calevate_shared/config.py:214`). `pipecat` has to be re-added, plus its settings, which are listed in `RETIRED_ENV_KEYS` as "D-763".
- Tables `pipecat_agents`, `agent_config_attestations` and `pipecat_kb_objects` still exist (`apps/api/db/registry.py`).
- Migration `b5e1d7c3a906` (D-950) **dropped** `calls.carrier`, the carrier recording columns and `phone_numbers.carrier_binding_id`. A Plivo leg needs a new forward migration rather than a revert.
- The adapter must pass `packages/shared/tests/engine_conformance/contract_test.py` (3,169 lines, 67 tests).
- Since the tag, these were built for the outgoing engine and need a pipecat path:
  - D-971 opening notices in the agent's own line, plus `join_first_words`;
  - company training (D-995);
  - Clear/Studio rates in `billing/rates.py` (engine-aware floors);
  - per-client workspaces (D-693).

**Effort (ESTIMATE, engineer-days at this repo's tempo):**

| Work | Days |
|---|---|
| Worker back onto the current base: pipecat upgrade to ≥1.14, Sarvam realtime STT with server VAD, Bulbul V4 Flash / Cartesia, Gemini, today's in-call tools (`worker/in_call_tools.py`), notices | 4–6 |
| Plivo carrier for real: answer XML/stream, dial, hang-up, transfer, recording copy, webhook signature, numbers under KYC | 3–5 |
| India voice box: WSS ingress, TLS, deploy, health, capacity alarm | 2–3 |
| Adapter, `EngineName`, migration, conformance | 3–4 |
| Metering and money: per-leg `usage_events`, attested STT/TTS/telephony rates, floors | 2–3 |
| Legal: sub-processors (Plivo, Sarvam or Deepgram for audio, Cartesia direct, host), DPA, privacy | 1–2, plus founder sign-off |
| Telugu tuning, load test, live calls | 3–5 |
| **Total** | **18–28 days serial; about 10–14 calendar days in parallel lanes** |

**External gates, outside our control:**
- Plivo KYC approval for Calevate.
- An answer on per-client-name numbers.
- Number porting from the outgoing engine.
- A Sarvam or Deepgram account at production concurrency.
- Cartesia Scale for more than 15 simultaneous TTS streams.

## 7b. Clean rebuild: we are not live, so nothing has to be migrated

Founder update, relayed by the coordinator on 2 Dec 2026: "we are not live yet so it is okay
to restructure everything". The fair comparison is therefore a clean engine layer, not a
restore that bends around code shaped for the outgoing engine. No client numbers, calls or ledgers have
to be carried across, which also removes the porting question in §1 for anyone not yet
onboarded.

**Shape (one way per problem):**
1. **`apps/voice-worker`, a new deployable on a Mumbai box (needs a ROADMAP §6 entry).**
   - One Pipecat process per box serves many calls, each an asyncio task.
   - It accepts Plivo's WebSocket at `wss://voice.<domain>/plivo/{call_token}`.
   - The flow per call:
     1. Plivo answer XML (`<Stream bidirectional>`, μ-law 8 kHz) carries a short-lived signed `call_token` minted by the api.
     2. The worker exchanges the token for a frozen `SessionConfig` (prompt from `compose_engine_prompt`, voice, language, tools) over one internal HTTP call.
     3. The pipeline runs Sarvam realtime STT (server VAD) → Gemini (`google-genai` streaming, thinking off) → output guard → Bulbul V4 Flash or Cartesia.
     4. Normalized `CallEvent`/`TranscriptTurn` go to Redis/ARQ, never DB writes from the hot path (hard rule 3).
   - The recording is the carrier's (free), copied to R2 by a worker.
2. **`apps/api/engine/`, cut down to three modules:**
   - `selfhosted.py`, the VoiceEngine adapter (publish = store a versioned config; `get_agent` answers from the worker's attestation of the prompt hash);
   - `plivo.py`, the only module that knows Plivo: numbers, dial, hang-up, transfer, signature check;
   - `speech.py`, the vendor ids and credentials.
   - Delete the outgoing engine's customer-workspace layer (D-693 `tenancy/engine_workspace`, its adapter modules, BYOK `byok` states, voice-band settings). Per-client isolation becomes ours: RLS plus a per-tenant Plivo sub-account or application. Whether Plivo supports per-subaccount KYC is UNVERIFIED.
3. **Clear / Studio become our own two voice choices.**
   - Clear is Bulbul V4 Flash; Studio is Cartesia.
   - Each leg is metered per call as `usage_events` rows: telephony_s, stt_s, tts_chars, llm_ktok.
   - Each row carries an attested `unit_cost_paid` (hard rule 7).
   - This replaces the engine-minute band pricing and wallet-fee machinery built for the outgoing engine.
4. **Turn-taking and barge-in.**
   - Sarvam server VAD drives `ExternalUserTurnStart/StopStrategy`.
   - Silence threshold and minimum speech are per-agent console settings, not constants.
   - DTMF is passed through.
5. **Compliance stays in our layer:**
   - opening notices said in the agent's own line (D-971);
   - truthful AI/recording answers plus `CONFIDENTIALITY_RULE` in every prompt;
   - DNC checked before every dial;
   - the big red switch and the dial pacer gate the worker's dial path;
   - nothing is pushed to a vendor workspace any more.
6. **Capacity.**
   - The worker reports live calls to Redis.
   - The api refuses a dial or answers with a busy message above the box's measured ceiling.
   - A second box is added behind Plivo's stream URL when the ceiling is reached; no autoscaler.
7. **Conformance.**
   - Rewrite `engine_conformance` around the new adapter.
   - Keep the clauses that test our guarantees: prompt attestation, refusal on an unstated voice, notices, DNC.
   - Drop the clauses that only defended the outgoing engine's behaviour.

**Effort for the clean build (ESTIMATE):** about 16–24 engineer-days serial, or 9–12
calendar days in lanes. The tag's worker is used as a parts bin (pipeline, knowledge, meter,
call tools) rather than restored wholesale. Deleting the outgoing engine's layer takes about 2–3 of
those days but removes the two-shape problem in §7. Saved against §7:
- no forward-migration gymnastics; one clean migration chain is enough;
- no engine-aware floors in `billing/rates.py`.

The external gates in §7 are unchanged.

## 8. Recommendation

**Build stack A for Clear and stack B for Studio on one loop:**
- Plivo India Audio Streams;
- Sarvam Saaras v4 realtime STT, with Deepgram Nova-3 as the configured alternative;
- Bulbul V4 Flash (Clear) or Cartesia Sonic 3.6 on our key (Studio);
- our Gemini;
- Pipecat **self-hosted on a separate Mumbai VPS** (start on KVM 8).

Build it as the **clean rebuild in §7b**, not a restore. We are not live, so there is nothing
to migrate. It meets ₹2.00–2.50 Clear (about ₹2.0) and matches Studio's ₹1.00 + Cartesia (about ₹0.9–1.0 + Cartesia). It also reuses roughly 14k lines of a loop we already wrote against these exact vendors.

Do **not** use Pipecat Cloud or LiveKit Cloud: each adds ₹0.95/min. Exclude Twilio. Treat Exotel
as a quote-gated second carrier: its serializer exists, but prices are unpublished and it has no hang-up.

**Do first, because they are the long poles and outside the repo:**
1. Open the Plivo India account and KYC.
2. Ask Plivo whether numbers can be held in each client's business name, and about porting.
3. Get Sarvam's and Cartesia's concurrency limits in writing.
4. Measure Telugu end-of-turn latency on a real call before quoting a latency to anyone.

**Risk.** With 29 days to 31 Dec, the engineering fits only if carrier KYC clears within about two weeks.

## Sources (all read 2 Dec 2026)

- https://www.sarvam.ai/api-pricing ; https://www.sarvam.ai/apis/text-to-speech ; https://www.sarvam.ai/blogs/asr ; https://docs.sarvam.ai/api/integration/pipecat-production-guide.md
- https://www.plivo.com/voice/pricing/in/ ; https://www.plivo.com/pipecat/ ; https://www.plivo.com/sip-trunking/coverage/in/ ; https://plivo.com/docs/numbers/rent-india-numbers ; https://plivo.com/docs/voice/concepts/india-calling (the last two via search snippets)
- https://developer.exotel.com/docs/agentstream/stream-voicebot-applet ; https://docs.exotel.com/exotel-agentstream/connect-voice-ai-api ; https://exotel.com/blog/voice-call-api-in-india/
- https://www.twilio.com/en-us/guidelines/in/voice
- https://deepgram.com/pricing ; https://developers.deepgram.com/docs/models-languages-overview
- https://cloud.google.com/speech-to-text/pricing (snippet only) ; https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3
- https://elevenlabs.io/pricing/api ; https://cartesia.ai/pricing ; https://docs.cartesia.ai/build-with-cartesia/tts-models/latest
- https://www.daily.co/pricing/pipecat-cloud/ ; https://livekit.com/pricing ; https://github.com/pipecat-ai/smart-turn ; https://docs.livekit.io/agents/logic/turns/turn-detector
- https://sthanika.ai/research/what-it-actually-said (Telugu WER, 24 Sep 2026) ; https://arxiv.org/pdf/2604.19151
- https://www.hostinger.com/in/pricing/vps-hosting ; https://community.livekit.io/t/looking-for-tuning-recommendations-for-single-server-self-hosted-lk-for-sip-inbound/1709
