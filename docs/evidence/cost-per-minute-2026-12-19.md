# What one call minute costs us (19 Dec 2026)

**Read this before quoting any cost per minute.** Order of trust: real calls (section 1), then
vendors' published prices (section 2), then estimates (section 3). Every figure says which it is.
Costs are ours, never shown to a client. WHYB Voice is not GST-registered and charges no GST; the
GST our suppliers charge us cannot be claimed back.

## 1. REAL: what calls cost on ThinnestAI

Read on 19 Dec 2026 in the production console: Money board, and Rytu Khata's Spend page by unit.
Whole cost of a call: ThinnestAI's minute, Cartesia and Gemini. Minutes are billed minutes.

| | November | December (to the 19th) | Both |
|---|---|---|---|
| Billed minutes | 98.00 | 36.50 | 134.50 |
| ThinnestAI minute | ₹101.08 | ₹41.97 | ₹143.05 |
| Cartesia (52.123k and 14.132k characters) | ₹252.28 | ₹68.40 | ₹320.68 |
| Gemini (input, cached input, output) | ₹44.59 | ₹17.71 | ₹62.30 |
| **Total** | **₹397.95** | **₹128.08** | **₹526.03** |
| **A minute** | **₹4.06** | **₹3.51** | **₹3.91** |

November's total is paid calls ₹358.52 plus trial calls ₹39.43.

Worked out from those rows:

- About 131 of the 134.5 minutes were Studio and 3.5 were Clear. The split is solved from the two
  ThinnestAI rates, ₹1.0236 (Studio) and ₹2.559 (Clear), and matches December's revenue exactly.
- Cartesia: ₹4.84 per 1,000 characters, about 506 characters and **₹2.45 a Studio minute**
  (₹2.04 in December, ₹2.59 in November: it follows how much the agent talks).
- Gemini: **₹0.46 a minute**.

This is a small sample: one client, and almost no Clear.

## 2. PUBLISHED: the prices our own call loop pays

| Part | Price | Source, read on |
|---|---|---|
| Phone line, Plivo | ₹0.376 a minute, 30-second steps | Our Plivo console, 11 Dec 2026 |
| Number rent, Plivo | ₹200 a month, taxes extra | Our Plivo console, 19 Dec 2026 |
| Hearing, Sarvam | ₹0.49 a minute, GST extra | sarvam.ai/api-pricing, 2 Dec 2026 |
| Clear voice, Sarvam Bulbul v4 Flash | ₹2.00 per 1,000 characters, GST extra | docs.sarvam.ai pricing, 19 Dec 2026 |
| Stand-in voice, Sarvam Bulbul v3 | ₹3.00 per 1,000 characters, GST extra | docs.sarvam.ai pricing, 19 Dec 2026 |
| Clear voice, Gnani (being built) | ₹18 per 10,000 characters, GST extra | docs.gnani.ai, 19 Dec 2026 |
| Pipecat Cloud, on a call | $0.01 a minute (₹0.92 at ₹92.21) | daily.co/pricing/pipecat-cloud, 19 Dec 2026 |
| Pipecat Cloud, one copy kept ready | $0.0005 a minute, about ₹66 a day or ₹1,992 a month | Same page |
| Own server, Hostinger KVM 2 (2 shared CPUs, 8 GB) | ₹799 a month at first (24 months paid at once, ₹19,176), ₹1,199 on renewal. The page does not mention GST; 18% is added here | hostinger.com/in/vps-hosting, 19 Dec 2026 (`docs/VOICE-WORKER.md`, "What to buy") |
| Razorpay | 2% + GST = 2.36% of a top-up | razorpay.com/pricing, 19 Dec 2026 |

Plivo adds tax to a number's rent: its Buy Number page says "₹200.00/month + taxes" (19 Dec 2026). Its
call price states no tax, so GST on calls is assumed. UNKNOWN: whether ThinnestAI's minute carried any.

## 3. ESTIMATE: our own call loop

**No real call has run on our loop yet.** These take section 2's prices at section 1's real usage
(506 characters and ₹0.46 of Gemini a minute). The first test calls replace them.

| A minute | ThinnestAI | Own loop, own server | Own loop, Pipecat Cloud |
|---|---|---|---|
| **Clear**, sold at ₹4.50 | ₹3.02 | **₹2.44** | ₹3.26 |
| **Studio**, sold at ₹6.00 | ₹3.93 | **₹3.88** | ₹4.70 |

Before suppliers' GST, Razorpay and number rent. The own server is counted at ₹0.10 a minute, which
takes about 9,400 minutes a month on a KVM 2 at its first price, or 14,100 at renewal. ThinnestAI's Clear figure is
its ₹2.559 rate plus our Gemini.

With suppliers' 18% GST (assumed for Plivo too) and Razorpay's fee:

| A minute | Own server | Left for us | Pipecat Cloud | Left for us |
|---|---|---|---|---|
| **Clear**, sold at ₹4.50 | ₹2.90 | ₹1.60 | ₹3.71 | ₹0.79 |
| **Studio**, sold at ₹6.00 | ₹4.19 | ₹1.81 | ₹5.00 | ₹1.00 |

GST is not added to Gemini, Cartesia or Pipecat Cloud, whose invoices have not been checked for it.
Number rent, Pip and the other AI we absorb are outside these figures.

## 4. Own server or Pipecat Cloud

Our own loop was chosen to run at ThinnestAI's margin (D-1125). It does on our own server. Pipecat
Cloud adds ₹0.92 a minute and does not, which the 2 December study had already said.

With nothing kept ready, Pipecat Cloud costs nothing while idle, but its docs call 10 seconds the best
case for a cold start, so inbound calls need one copy kept ready. Hosting a minute then comes to:

| Minutes a month | Own server (KVM 2), first price (₹943 with GST) | Own server (KVM 2), renewal (₹1,415 with GST) | Pipecat Cloud, one copy ready |
|---|---|---|---|
| 500 | ₹1.89 | ₹2.83 | ₹4.91 |
| 1,000 | ₹0.94 | ₹1.41 | ₹2.91 |
| 3,000 | ₹0.31 | ₹0.47 | ₹1.59 |
| 10,000 | ₹0.09 | ₹0.14 | ₹1.12 |

These are estimates: vendors' prices divided by minutes. Against one copy kept ready our own server is
cheaper at any volume, even at renewal (₹1,415 against ₹1,992 before a call is made). Against Pipecat
Cloud with nothing kept ready it is cheaper from about 1,020 minutes a month at the first price and
1,530 at renewal.

**How many calls it carries: MEASURED, but on a laptop and with stand-ins** for the phone company, the
speech and the model companies (19 Dec 2026, `docs/VOICE-WORKER.md`, "A server of its own"):

| One process of the loop on one CPU | CPU used | Answer, 95th of 100 | Gaps in a minute of sound |
|---|---|---|---|
| 10 calls at once | 0.31 | 561 ms | 0.0 |
| 20 | 0.45 | 568 ms | 0.0 |
| 30 | 0.63 | 612 ms | 0.0 |
| 40 | 0.91 | 816 ms | 7.0 |

So we plan for 20 calls to each process with a CPU of its own (ESTIMATE: a third under the measured 30),
and the set-up starts at 10. Nothing is measured on the machine itself, whose processor is shared: gates
L-2 and L-5 (`docs/OPERATIONS.md`) decide. Why KVM 2: one CPU for the loop, one for nginx, builds and
deploys. A KVM 4 (₹1,099, then ₹2,399) buys processors one process cannot use; the 2 December study
named it before this was measured.

**Decision (founder, 19 Dec 2026):** test on Pipecat Cloud now; prepare a separate Mumbai server in
parallel and move to it for going live.

## 5. Recorded in the production console on 19 Dec 2026

| Figure | Value | Made of |
|---|---|---|
| Clear minute | ₹3.15 (first saved as ₹3.35) | (0.376 + 0.49 + 1.00) with 18% GST, + Pipecat $0.01 at ₹95. Gemini is metered apart |
| Studio minute | ₹1.98 | (0.376 + 0.49) with 18% GST, + Pipecat $0.01 at ₹95. Cartesia and Gemini are metered apart |
| Phone line only | ₹0.376 | Plivo's price with no GST, because daily checks compare it with Plivo's own charge |
| Number rent | ₹200 a month | As Plivo lists it |
| Pipecat Cloud | $0.01 and $0.0005 a minute | As published |
| Stand-in voice | ₹3.54 per 1,000 characters | ₹3.00 with 18% GST |
| Razorpay | 2.36% | Public rate, until our own account's is known |

Record these again when the first invoices come, when calls move to our own server (Clear and Studio
then leave Pipecat's part out, and it is added only to a call that ran there, D-1140), and when Gnani
speaks Clear.

## 6. Figures not to use

- **Studio at ₹5.30 to ₹6.40, and "Studio loses money"**, said earlier on 19 Dec. They took Cartesia's
  dearest price ($65 per million characters), 582 characters a minute and one costly October call's
  Gemini (₹0.76), giving ₹3.49 for Cartesia where real calls cost ₹2.45.
- **The rate card's cost column** (Platform configuration, Billing and pricing: Clear ₹5.20, Studio
  ₹7.56 on 19 Dec). It is a worst-case guard for setting prices. Until agents are live on our loop it
  assumes a 20,000-token prompt, about ₹2.14 of Gemini a minute against a real ₹0.46.
