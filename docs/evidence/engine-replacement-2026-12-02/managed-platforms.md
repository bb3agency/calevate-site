# Engine replacement: managed voice-agent platforms (research, 2 Dec 2026)

**Trigger.** The engine of the time, ThinnestAI, announced on 2 Dec 2026 that it would shut down on 31 Dec 2026 (dashboard banner, founder-relayed); it was retired by D-1124.

**Scope.** This covers managed platforms that could replace that engine before 31 Dec. Vobiz is excluded (D-950). The research was done on 2 Dec 2026, and every source was read that day unless a row says otherwise.

**Evidence classes** (hard rule 11):
- **VERIFIED-VENDOR-DOCS**: read on the vendor's own page.
- **REPORTED**: a third party's reading, or a secondary press report.
- **UNVERIFIED**: no primary source found.

**FX.** USD figures are converted at ₹95/$. That is the repo's D-768 planning rate, not a market rate, so re-convert before any money decision. All figures exclude GST.

**What we are matching.** The outgoing engine's attested costs were:
- Clear: ₹2.00/min (Premium band) to ₹2.50/min (Studio band), covering STT, telephony and the vendor's voice.
- Studio: ₹1.00/min flat, using our own Cartesia and Gemini keys.

## 0. Constraints that remove candidates before price matters

1. **TRAI media anchoring.** Plivo's India guide (https://plivo.com/docs/voice-agents/sip-trunking/deploy/calling-in-india, VERIFIED-VENDOR-DOCS) says three things:
   - "TRAI regulations require voice traffic for India calls to be anchored on servers located in India."
   - The orchestration platform must terminate SIP and media in India. Calls that do not fail with hangup code 4590.
   - Platform by platform:
     - **Vapi is not supported**: it "does not currently offer SIP termination in India".
     - **LiveKit** works with region pinning.
     - **ElevenLabs** works only through an India deployment arranged with sales.
     - **Retell** is not listed. Retell's own docs say `sip.retellai.com` is its only SIP address. Retell community replies point to a Cloudonix SBC in India (https://community.retellai.com/t/support-for-indian-server-ips-and-whitelisting-for-telecmi-integration/842, REPORTED).
2. **Numbers in the client's business name.** Plivo documents exactly our reseller model (https://plivo.com/docs/numbers/rent-india-numbers, VERIFIED-VENDOR-DOCS):
   - Create one sub-account per customer and file that customer's KYC through the Compliance API with `subaccount` set. "Each customer's KYC stays with their subaccount: it can back only that subaccount's numbers."
   - Accepted documents: GST certificate, Certificate of Incorporation, or Udyam. "Business PAN alone is not accepted."
   - Indian numbers need a Plivo org created in the India data region. The region cannot be changed later.
   - Review of 080/022 landline numbers is automated, "typically within 5 minutes".
   - 140 and 160 series have a separate SLA, which the page does not state.
3. **"We cannot be burned twice."** Keep the telephony layer (numbers, KYC and per-client sub-accounts) separate from the agent platform. Then the next engine swap re-points SIP, and clients do not lose their numbers. Bolna, Sarvam, ElevenLabs, Retell, LiveKit and Smallest all accept a BYO Plivo or Exotel account or a SIP trunk (sources in §2).

## 1. Ranked comparison

The price column shows the vendor's per-minute rate plus Plivo India telephony. Plivo publishes calls "from" ₹0.38/min inbound and outbound and numbers at ₹200/month on its LiveKit page (https://www.plivo.com/livekit/, REPORTED via search snippet). This dataset cites the same figures: https://github.com/MiraiMinds/india-ai-calling-prices, read 30 Nov 2026. It is maintained by a competing vendor.

| # | Platform | ₹/min for an Indian call (USD) | BYOK (Gemini / Cartesia) | Indian numbers and KYC | Telugu | Multi-tenant | Signed webhooks | Company | Live in < 2 weeks? |
|---|---|---|---|---|---|---|---|---|---|
| 1 | **Bolna** (Bengaluru) | Bundled pay-as-you-go ₹5.52 (6¢), ₹4.6 at larger top-ups; pilot ₹3.83 to ₹4.25; enterprise "as low as ₹1.5" committed. With full BYOK: platform fee only, reported at $0.02 (≈₹1.90), plus our providers plus ~₹0.38 Plivo | **Yes**: Gemini, Cartesia, Sarvam TTS, Deepgram, Soniox and Gemini STT. "We don't charge for any usage for providers that you have connected" | Buys India numbers through Plivo ($5/month) or BYO Plivo or Exotel account or SIP. "Indian numbers require compliance approval". Whose name the number is in: UNVERIFIED | Through Sarvam, Gemini or Deepgram STT and Sarvam or Cartesia TTS (provider-dependent) | **Sub-accounts (enterprise only)**: isolate agents and call logs. Numbers and billing stay at org level | **No**: "There is no HMAC signature on webhook payloads or tool call requests". Trust rests on 3 source IPs | Seed: $6.3M (General Catalyst), Jan 2026. YC Fall 2025 | Pay-as-you-go: yes, self-serve. Enterprise features (sub-accounts, India residency): contract, time UNVERIFIED |
| 2 | **Sarvam Voice Agents** (Bengaluru) | Pay-as-you-go ₹3.50; Pro ₹3.25 (min ₹9,999); Growth ₹3.15 (min ₹49,999); Business ₹3.00 (min ₹1,99,999). BYO telephony is free, so ≈₹3.88 with Plivo | **None**: "does **not** support bringing your own models at any part of the stack (ASR, LLM, or TTS)" | BYO Exotel, Plivo, Twilio, Tata Smartflo, Pulse, Intalk or custom SIP. Renting a number (₹59 / 30 days) uses Vobiz, which is excluded | **Strongest**: Saaras v4 ASR (22 Indian languages plus English), Bulbul v3/v4 TTS (11 languages), 176 voices | Org plus `workspace_id` scoping in the API | **Yes**: HMAC-SHA256, `Sarvam-Signature` and `Sarvam-Timestamp` headers | Unicorn: $234M Series B first close (Jun 2026, HCLTech lead), reported ~$300M close (Aug 2026) | Yes, self-serve pay-as-you-go open to all developers |
| 3 | **Plivo AI Agents** (with Plivo telephony) | "$0.03/min excluding telephony" (≈₹2.85; Plivo's INR page reportedly shows ₹3), so ≈₹3.38 all in | Marketing: "Bring your own STT, TTS, and LLM, or use ours". Effect on price: UNVERIFIED | **Best documented**: per-customer sub-account KYC (see §0) | UNVERIFIED (marketing claims "10+" / "50+" languages, none named) | Plivo Subaccount API (account level) | UNVERIFIED for the agent product | Founded 2011, profitable since ~2015/16 (company-sourced). Revenue estimates $70M to $86M (REPORTED). Headcount down from 446 (2023) to 243 (2026) (REPORTED) | Telephony: yes (5-minute KYC). Agent product: UNVERIFIED |
| 4 | ElevenLabs Agents (India deployment) plus Plivo or Exotel | $0.08 past the plan quota (≈₹7.60), plus our LLM, plus ≈₹0.38: about **₹8+** | Custom LLM: yes. Cartesia: no (its own voices). Clones: yes | Through Plivo, Exotel or Ozonetel. India SIP URI needs sales | UNVERIFIED (agents inherit the TTS model's languages; Telugu not confirmed) | Enterprise workspaces: UNVERIFIED for per-client use | **Yes**: HMAC `ElevenLabs-Signature` | Large, well funded (not re-verified here) | India residency and India deployment are **Enterprise only**, so a contract is needed |
| 5 | LiveKit Cloud (region-pinned India) | $0.01/min agent session, inference at model price (example: STT $0.0075, TTS $0.009, LLM $0.0014), third-party SIP $0.003 to $0.004, plus Plivo ₹0.38: **≈₹3.3** | Full: we pick every model | BYO Plivo (India region), region pinning required | Whatever STT/TTS we plug in (Sarvam, Cartesia) | We build it | We build it | Well funded (not re-verified). India SIP regions failed over to Dubai on 2 Jun 2026 | **Not managed**: we would write the agent loop again (we removed ours by D-763) |
| 6 | Retell AI | Infra $0.055, TTS from $0.015, LLM from $0.024: **≥$0.094 (≈₹8.9)**. India calls through Twilio $0.15 or Telnyx $0.25 (REPORTED, dataset) | Telephony BYO free. LLM/TTS from its catalogue | Needs an India SBC (Cloudonix or Bridgei2p) or Exotel elastic SIP. India anchoring UNVERIFIED by Retell | UNVERIFIED | UNVERIFIED | UNVERIFIED | Not re-verified | Risky: depends on the TRAI path |
| 7 | Telnyx Voice AI | $0.05 engine (STT plus TTS), plus LLM, plus carrier | No BYOK on the page | India DIDs in 4 districts, "Mumbai anchorsite". KYC UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED | Not re-verified | UNVERIFIED |
| 8 | Smallest.ai Atoms | $0.09 to $0.21 (≈₹8.55 to ₹19.95) plus $0.01 hosting. Number $10/month | BYOM page exists | Plivo or Alohaa integration. India numbers UNVERIFIED | Pulse STT covers 9 to 10 Indic languages. Telugu not named | No sub-orgs found | **Yes** (webhooks v2, signed) | $13M Series A, Jul 2026 (> $21M total) | Pay-as-you-go: yes |
| 9 | Ultravox | $0.05/min, SIP 0.5¢ | Third-party TTS supported | SIP only. India UNVERIFIED | UNVERIFIED | UNVERIFIED | UNVERIFIED | **Acquired by Inworld, 30 Sep 2026** | Ownership-change risk |
| 10 | Exotel AgentStream | No public price (sales only) | Not applicable: streaming and telephony layer only | ExoPhones, India-native | Not applicable | Not applicable | Not applicable | Series C, ~$81M to $87M total. Turned profitable FY25, revenue ₹475 Cr (REPORTED, Inc42) | Telephony alternative to Plivo |
| — | Vapi | $0.05 plus pass-through | — | **Not supported for Indian numbers** (Plivo doc) | — | — | — | — | Excluded |
| — | Gnani.ai (Inya), Synthflow, Bland, Ozonetel, Knowlarity, Tata Smartflo | No public per-minute price (Gnani, Synthflow, Ozonetel listed "quote only" in the dataset). Bland $0.11 to $0.14 plus a $499/month platform fee (REPORTED) | UNVERIFIED | Ozonetel and Smartflo are telephony; Bland and Synthflow are US-first | UNVERIFIED | UNVERIFIED | UNVERIFIED | — | Not viable in 4 weeks without a sales cycle |

None of these matches the outgoing engine's ₹1.00/min Studio rate except Bolna's BYOK path. That path is reported at a $0.02 platform fee plus telephony, and the fee is **REPORTED**, so get it confirmed in writing. On a like-for-like Clear basis (vendor STT, vendor voice, telephony), Sarvam (≈₹3.88) and Plivo AI Agents (≈₹3.38) are the cheapest verified all-in managed options. Both are roughly 1.5 to 2 times the outgoing engine.

## 2. Evidence by vendor

### Bolna
- **Pricing.** https://www.bolna.ai/pricing (VERIFIED-VENDOR-DOCS):
  - Pay-as-you-go from ₹5.52 (6¢), falling to ₹4.6 (5¢) at larger top-ups.
  - Pilot ₹3.83 to ₹4.25, as a $300 or $500 one-time pack with up to 25 concurrent calls.
  - Enterprise "as low as ₹1.5 (~1.6¢)".
  - **The page contradicts itself.** One section says telephony and the platform fee are included "When your agent uses Bolna's bundled models". The FAQ says they are "added per minute".
  - BYOK is listed on all plans. The $0.02/min platform fee comes from the MiraiMinds dataset (REPORTED).
- **BYOK.** https://www.bolna.ai/docs/providers.md:
  - LLM: Gemini, Azure OpenAI, OpenAI, OpenRouter, custom.
  - TTS: Cartesia, ElevenLabs, Sarvam, Smallest, custom.
  - STT: Deepgram, Soniox, Gemini.
  - Telephony: Twilio, Plivo, Exotel, Vobiz, or SIP.
  - "We don't charge for any usage for providers that you have connected to Bolna."
- **Numbers.** https://www.bolna.ai/docs/guides/buying-phone-numbers.md: India through Plivo or Vobiz at $5/month. Indian numbers "require compliance approval". Activation takes up to 3 minutes. For 160 series, share your Certificate of Incorporation and GST certificate with Bolna for Plivo KYC (https://www.bolna.ai/docs/obtaining-regulated-phone-numbers).
- **Sub-accounts.** https://www.bolna.ai/docs/enterprise/sub-accounts.md:
  - Enterprise only.
  - Isolate "agents and call logs".
  - Phone numbers "remain available at the organization level". Billing is consolidated, with per-sub-account usage views.
  - API: `create_sub_account`, `get_sub_account_usage` and related calls.
- **API surface.** https://www.bolna.ai/docs/mcp-tool-list.md (mirrors the API):
  - Agents: create, update, versions.
  - Knowledge base: create (URL scraping only, as listed).
  - Numbers: buy, link inbound agent.
  - Batches (outbound campaigns), executions with logs.
  - No DNC tool listed, so DNC is UNVERIFIED.
  - Recording URLs are Bolna-hosted (May 2026 changelog).
- **Security.** https://www.bolna.ai/docs/concepts/security.md:
  - Webhooks and tool calls are **unsigned**. Allowlist IPs 13.203.39.153, 13.126.9.249 and 13.202.133.53.
  - Default processing is in the US (AWS us-east-1).
  - Retention: "contact support". DPA not mentioned. VAPT "A+".
- **India residency.** https://www.bolna.ai/docs/enterprise/data-residency.md: an Enterprise feature that keeps audio, transcripts, logs and inference in India.
- **India routing.** https://www.bolna.ai/docs/enterprise/indian-server-configuration.md:
  - Requires Plivo telephony.
  - LLM must be Azure OpenAI or Bedrock, and the default integrations must be used.
  - **"calls will automatically route through US servers" if you connect your own keys.**
  - This conflicts directly with BYO Gemini plus Cartesia. It also raises an open TRAI-anchoring question for BYOK calls on Indian numbers. Ask Bolna (Q-B3).
- **Company.** $6.3M seed led by General Catalyst, announced 20 to 21 Jan 2026, with YC and Blume participating. Press release: https://www.bolna.ai/newsroom/enterprise-voice-ai-startup-bolna-bags-63-million-seed-funding-led-by-general-catalyst. TechCrunch: https://techcrunch.com/2026/01/20/bolna-nabs-6-3-million-from-general-catalyst-for-its-india-focused-voice-orchestration-platform/. Claims 200,000+ daily calls (company figure, REPORTED).

### Sarvam Voice Agents
- **Pricing.** https://docs.sarvam.ai/voice-agents/pricing.md (VERIFIED-VENDOR-DOCS):
  - Plan rates as in the table, "no separate model or token charge".
  - BYO telephony: "Free".
  - Sarvam telephony (Vobiz, excluded): ₹0.20 per 30-second pulse.
  - Number rental: ₹59 / 30 days.
  - Simulated test: ₹2 per run.
- **Models.** https://docs.sarvam.ai/voice-agents/build/models.md: Saaras v4, Bulbul v3/v4, and `sarvam-105b-conversations` with open-weight models. No BYO model "at any part of the stack". No voice cloning is documented.
- **Telephony.** https://docs.sarvam.ai/voice-agents/deploy/telephony: Exotel, Twilio, Smartflo, Pulse, Intalk, Vobiz, Plivo, or your own SIP trunk.
- **Webhooks.** https://docs.sarvam.ai/voice-agents/settings/webhooks.md: HMAC-SHA256 over `timestamp.body`, with `whsec_` secrets. The API includes delivery list and retry endpoints.
- **DND list for campaigns.** https://docs.sarvam.ai/voice-agents/deploy/campaigns/dnd.md.
- **Other features.**
  - Knowledge base, HTTPS API tool, call hooks, interruptions and nudges settings, versioning, dual-channel recordings, transcripts API.
  - Index: https://docs.sarvam.ai/voice-agents/llms.txt.
- **Agent CRUD by API: unclear.**
  - The deploy-with-code page lists "Create or update an agent configuration".
  - The API index shows no agent endpoint, only deployments, campaigns, webhooks, analytics and tests.
  - Agents are otherwise built in the Canvas, Genie or MCP.
  - Ask Sarvam (Q-S1).
- **Company.** $234M Series B first close, Jun 2026, HCLTech lead (https://www.businesstoday.in/amp/technology/story/sarvam-ai-becomes-unicorn-with-234-million-funding-hcltech-leads-with-150-million-537017-2026-06-15). The platform has been opened to all developers (https://inc42.com/buzz/exclusive-sarvam-ai-to-open-voice-ai-agents-platform-for-public-use/). REPORTED: ~$12M ARR, ~80% from voice agents.
- **Data terms (repo-recorded).** CLAUDE.md records Sarvam ToS v2.0 s.17.5 as permitting training on inputs and outputs unless a signed order form displaces it. That is VENDOR-PUBLISHED, founder-relayed on 27 Aug 2026, and was not re-read today. Putting full call audio and transcripts through Sarvam would widen the disclosure we already make for Sarvam extraction. It needs a signed order form or DPA before go-live.

### Plivo (telephony layer and AI Agents)
- **AI Agent pricing.** "$0.03/min excluding telephony", covering speech models, transcription and orchestration (https://www.plivo.com/pricing/).
- **AI Agent product.** Visual builder, knowledge base, "HTTP request" node, "API webhook" trigger (https://docs.plivo.com/docs/aiagent/getstarted/overview). No agent-CRUD API docs found, so that is UNVERIFIED.
- **India KYC and sub-accounts.** See §0.
- **TRAI anchoring and India data region.** https://plivo.com/docs/voice-agents/sip-trunking/deploy/calling-in-india.
- **Company.** Founded 2011, bootstrapped and profitable early (company-sourced). Headcount down from 446 to 243 (https://www.reveliolabs.com/companies/plivo/employees, REPORTED).

### ElevenLabs Agents
- **Pricing.** $0.08/min past the plan quota, burst $0.16. LLM billed separately. Telephony at cost. More than 300 concurrent calls needs Enterprise (https://elevenlabs.io/pricing/agents).
- **Webhooks.** HMAC `ElevenLabs-Signature`, with transcription, audio and initiation-failure events (https://elevenlabs.io/docs/eleven-agents/workflows/post-call-webhooks.md).
- **India.** India data residency for Enterprise only (https://elevenlabs.io/blog/introducing-india-data-residency). Integrates with Ozonetel, Exotel and Plivo (https://elevenlabs.io/india).
- **Telugu.** Not confirmed. Agents use the TTS model's languages (https://elevenlabs.io/docs/help-center/product/eleven-agents/which-languages-can-i-use-with-eleven-agents.md).

### Others
- **Retell.** https://www.retellai.com/pricing. Free for the first 20 concurrent calls, then $8 per concurrency per month.
- **LiveKit.** https://livekit.com/pricing. Region-pinning guide via Plivo (https://www.plivo.com/docs/voice-agents/sip-trunking/integration-guides/livekit.md). India SIP incident on 2 Jun 2026: https://status.livekit.io/incidents/616ks8lp2mm2.
- **Pipecat Cloud.** $0.01 per session minute (https://www.daily.co/pricing/pipecat-cloud). India region UNVERIFIED. This would mean reviving our own loop from tag `pre-pipecat-removal`, which reverses D-763 and needs a founder decision.
- **Telnyx.** https://telnyx.com/pricing/voice-ai-agents.md and https://telnyx.com/india.
- **Smallest.ai.** https://smallest.ai/pricing and https://docs.smallest.ai/llms.txt. Funding: https://siliconangle.com/2026/07/30/smallest-ai-raises-13m-accelerate-development-asynchronous-voice-ai-architecture/.
- **Ultravox.** https://www.ultravox.ai/pricing. Acquisition: https://inworld.ai/blog/inworld-acquires-ultravox and https://www.geekwire.com/2026/seattle-voice-ai-startup-ultravox-formerly-known-as-fixie-acquired-by-inworld/.
- **Exotel.** AgentStream docs: https://developer.exotel.com/docs/agentstream/overview. Funding and profit (REPORTED): https://inc42.com/company/exotel/funding/. Exotel SIP to Retell guide: https://docs.exotel.com/dynamic-sip-trunking/connect-exotel-sip-trunking-to-retell-ai.

## 3. Top-3 recommendation

**Weighting (founder, 2 Dec 2026: "we are not live yet so it is okay to restructure everything").** There are no live clients or numbers, so porting and data migration carry no weight. The criteria are long-term fit and time to go live:
- price per minute in INR;
- Telugu quality;
- Indian numbers in the client's business name;
- multi-tenant / white-label;
- API completeness;
- company stability.

Under this weighting, keeping the Clear/Studio BYOK model is a preference, not a constraint. That lifts Sarvam, whose main drawback (no BYOK) becomes a product redesign rather than a blocker. Company stability and Telugu now carry the most weight after price.

| Criterion | Sarvam | Bolna | Plivo AI Agents |
|---|---|---|---|
| ₹/min (verified) | ₹3.50 + ₹0.38 telephony ≈ ₹3.88; ₹3.00 at the Business tier | ₹3.83 to ₹5.52 bundled; enterprise "as low as ₹1.5"; BYOK fee REPORTED | ≈ ₹3.38 |
| Telugu | Best (Saaras v4 / Bulbul, Indic-native) | Good through Sarvam or Gemini providers | UNVERIFIED |
| Numbers in client's name | Through BYO Plivo sub-account KYC | Through BYO Plivo; per-sub-account isolation UNVERIFIED | Native (sub-account KYC) |
| Multi-tenant | Org + workspace scoping | Sub-accounts (Enterprise) | Sub-accounts |
| API completeness | Agent CRUD unclear (Q-S1); webhooks signed | Agent CRUD yes; webhooks **unsigned** | Agent API UNVERIFIED |
| Stability | Unicorn, $234M+ | Seed, $6.3M | Profitable telco, 15 years, shrinking headcount |
| Live in < 2 weeks | Yes (self-serve) | Pay-as-you-go yes; Enterprise features by contract | Telephony yes; agent product UNVERIFIED |

**Order under this weighting: Sarvam first, Bolna second, Plivo AI Agents third.** Sarvam is first **on condition** that Q-S1 (full agent CRUD by API) and Q-S4 (no-training order form or DPA) come back yes. If either is no, Bolna is first. The detailed write-ups below keep their original order.

**Architecture recommendation (applies to every option).** Move telephony to **our own Plivo org in the India data region**:
- one Plivo sub-account per client;
- that client's KYC on its own sub-account;
- the agent platform reached over BYO Plivo or SIP.

This gives "numbers in the client's business name" a documented reseller flow. It satisfies TRAI anchoring on the carrier side. Because we are not live, we can build it this way from day one, and any future engine change then only re-points SIP. Exotel is the alternative carrier: profitable FY25 (REPORTED), but no public price.

### 1. Bolna: the closest feature match to what Calevate is built against
- **Why:**
  - Agent create and update by API.
  - Sub-accounts, close to per-client workspaces.
  - BYOK for exactly our Gemini and Cartesia keys, plus Sarvam STT/TTS for Telugu.
  - Plivo and Exotel BYO, knowledge base, batches, an India residency option, and Indian founders and team.
  - Price: ₹3.83 to ₹5.52 bundled; enterprise "as low as ₹1.5"; BYOK reported at a $0.02 platform fee plus telephony.
- **Risks:**
  - **Seed stage** ($6.3M, Jan 2026): the "burned twice" risk is real.
  - Webhooks and tool calls are **unsigned** (IP allowlist only), which is a step down from a signed (HMAC) intake. Our voice-runtime `signed_intake.py` would need an IP-allowlist mode plus payload-as-hint with poller as truth (TRD §5 already describes this pattern for unsigned engines).
  - Sub-accounts and India residency are Enterprise-only.
  - Numbers are not isolated per sub-account.
  - **BYO keys force US routing**, so TRAI and residency need an answer.
  - The pricing page contradicts itself on telephony.

### 2. Sarvam Voice Agents: strongest Telugu stack and strongest balance sheet
- **Why:**
  - Unicorn-funded Indian company with enterprise references.
  - Best Indic ASR and TTS, 22 Indian languages for ASR.
  - Signed HMAC webhooks, org and workspace API scoping, a DND list, campaigns, a transcripts and recordings API.
  - Self-serve today.
  - ₹3.50/min all-in for models, ≈₹3.88 with Plivo.
- **Risks:**
  - **No BYOK at all.** Our Gemini, our Cartesia Studio tier and admin voice clones all go away. Calevate's Clear/Studio product model would have to collapse into a single Sarvam voice tier.
  - Agent CRUD by API is not clearly documented.
  - The repo-recorded ToS training clause needs a signed order form.
  - Its own rented numbers use Vobiz (excluded), so BYO Plivo or Exotel is mandatory.

### 3. Plivo AI Agents: cheapest verified managed rate on the carrier we would use anyway
- **Why:**
  - $0.03/min (≈₹2.85) plus ₹0.38 telephony, ≈₹3.38.
  - The same vendor as the recommended telephony layer, with per-client sub-account KYC documented.
  - 15-year-old company, profitable (company-sourced).
- **Risks:**
  - The agent product is a visual builder.
  - **Agent-CRUD API, Telugu, BYOK pricing and webhook signing are all UNVERIFIED.**
  - Shrinking headcount (REPORTED).
  - It is a newer product line inside a telephony company.

**Not recommended for the 31 Dec deadline:**
- ElevenLabs: ≈₹8+/min and Enterprise-only India deployment.
- Retell: ≈₹9+/min, with an unclear India SIP path.
- Vapi: no India termination.
- Ultravox: changed owner on 30 Sep 2026.
- LiveKit or Pipecat Cloud: cheap (≈₹3.3) and fully flexible, but it means rebuilding the agent loop we removed (D-763). This is the strongest fallback if no managed vendor answers the questions below acceptably, and it needs a founder decision.

**Suggested path.** Sign up for Plivo India-region today, since sub-account KYC works without any agent vendor. Then run Bolna (pay-as-you-go) and Sarvam (pay-as-you-go) in parallel on a Telugu test agent this week, and pick on the answers below.

## 4. Questions to email each top vendor

### Bolna (enterprise@bolna.ai)
- **Q-B1. Price in writing.** Exact per-minute price for (a) bundled models with telephony and (b) full BYOK (our Gemini LLM, our Cartesia TTS, your or Sarvam STT). Is the platform fee $0.02/min? Your pricing page says telephony and the platform fee are both included and "added per minute". Which is it?
- **Q-B2. Sub-accounts.** Enterprise minimum commit and contract time to sign. Can we run ~100 sub-accounts? Can each sub-account have its own provider credentials (its own Plivo sub-account) and its own phone numbers isolated from other sub-accounts? Can we set per-sub-account concurrency?
- **Q-B3. India routing with BYOK.** Your docs say BYO keys "route through US servers". Is a BYOK (Gemini plus Cartesia) call on an Indian Plivo number TRAI-compliant, meaning media anchored in India? Can India-region routing work with BYO Gemini (Vertex in asia-south1) and Cartesia?
- **Q-B4. Webhook signing.** Do you have, or will you ship before 31 Dec, HMAC-signed webhooks and tool calls? Are the three source IPs stable? What is the retry policy, and is there an event id for dedupe?
- **Q-B5. KYC and numbers.** When we BYO Plivo, can each client's number live on that client's Plivo sub-account (KYC in the client's business name)? Are inbound and outbound both supported on 080/022 landline numbers?
- **Q-B6. Feature coverage.** Do you have:
  - a DNC/blocklist API?
  - caller memory across calls?
  - interruption and endpointing settings per agent?
  - filler or thinking lines?
  - recording retention and deletion by API (for DPDP erasure)?
  - knowledge base from uploaded files, not only URLs?
- **Q-B7. Contract terms.** DPA, retention defaults, sub-processor list, whether you train on customer data, uptime SLA. Runway and continuity commitment: notice period and data export if you wind down.
- **Q-B8. Telugu.** Which STT and TTS combination do you recommend for Telugu on phone audio, and what latency do you see in production?

### Sarvam (voice agents sales / enterprise)
- **Q-S1. Agent API.** Can we create, update and delete agents (prompt, tools, voice, knowledge base) fully through the REST API for ~100 clients? Please share endpoint docs; the public index shows deployments and campaigns only.
- **Q-S2. BYOK.** Any roadmap or enterprise exception for BYO LLM (Gemini) or BYO TTS (Cartesia)? Is voice cloning available for a business's own voice?
- **Q-S3. Workspaces.** Can we create one workspace per client by API? Is there a workspace limit? Can billing and usage be broken down per workspace?
- **Q-S4. Data terms.** Will you sign an order form or DPA that disables training on our inputs and outputs (ToS s.17.5) and states retention and processing location (India?) for audio and transcripts?
- **Q-S5. Telephony.** Can a BYO Plivo sub-account or Exotel account be attached per workspace, so each client uses numbers KYC'd in its own name? Are inbound and outbound both supported?
- **Q-S6. Price and capacity.** Price for 100k to 200k min/month without the ₹1,99,999 Business minimum. Concurrency limits per plan. Pulse size (30s or 60s; your docs disagree).
- **Q-S7. Features.** Do you support:
  - webhook event ids for dedupe, and the retry policy?
  - caller memory?
  - mid-call tool calls to our HTTPS endpoint with a signed request?
  - opening-line control?
- **Q-S8. Timing.** Can we be live on a paid plan before 31 Dec 2026?

### Plivo (sales, India)
- **Q-P1. Agent API.** Is there a REST API to create and update AI Agents (prompt, tools, voice, knowledge base) programmatically, per sub-account?
- **Q-P2. Languages and BYOK.** Which Indian languages does AI Agents support for STT and TTS (Telugu specifically)? Can we bring our own Gemini and Cartesia keys, and what does the per-minute rate become?
- **Q-P3. Webhooks.** Are AI Agent webhooks and HTTP-tool requests signed (`X-Plivo-Signature-V3` or similar)?
- **Q-P4. India rates in writing.** India per-minute inbound and outbound rates, number rental (080/022), and the 140 and 160 series SLA for our India-region org.
- **Q-P5. Reseller limits.** Any sub-account count limit (we need ~100). Can a client's KYC be submitted on its own behalf through the Compliance API? What happens to numbers if the client leaves (portability)?
- **Q-P6. Recordings and data.** Recording storage location (Mumbai?), retention, DPA, and whether AI Agent audio is processed in India.
- **Q-P7. Third-party platforms.** Can we attach the same India-region numbers to a third-party agent platform (Bolna, Sarvam, LiveKit) over SIP while on the same sub-account?

## 5. Open gaps (not verified in this research)
- The Bolna $0.02 platform fee (REPORTED, dataset).
- Telugu quality on any platform: no measurement was made. Run a test call per shortlisted vendor.
- ElevenLabs Telugu support.
- Plivo agent API.
- Retell's India SIP anchoring.
- Telnyx India KYC.
- Gnani and Synthflow pricing.
- Whose name Bolna- or Sarvam-rented numbers are registered in.
