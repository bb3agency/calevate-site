# Which currency every outside amount is in (19 December 2026, D-1138)

**What happened.** On our real Plivo account the API's `cash_credits` was `12.5` while Plivo's
console showed ₹1,000.00 with nothing spent (founder's console, Billing > Overview, 19 Dec 2026,
about 10:15 IST). 1,000 / 12.5 = 80. Our balance watch took 12.5 for rupees and paged "below 500".

**What this is.** Every place our code reads, converts, stores, compares, shows or charges an amount
that came from another company. "Docs say" is each vendor's own page, read on 19 Dec 2026 unless
another date is given. UNKNOWN means the page does not say.

Verdicts: **right**, **wrong** (and what it is now), **unproven** (and what proves it).

## Plivo

| Figure | Docs say | Our code assumed | Ends up in | Verdict |
|---|---|---|---|---|
| `cash_credits` (balance) | "Account credits in USD" ([account](https://www.plivo.com/docs/account/api/account.md)). The page does not mention INR. Our India account: 12.5 beside ₹1,000 | Rupees | Balance alarms, set-up page, the key test's answer | **Wrong, fixed.** Judged and shown in rupees only after an operator confirms the unit and Plivo's rate |
| `total_amount`, `total_rate` (a call's record) | UNKNOWN: "Total amount charged for the call", "Per-minute rate", no currency ([calls](https://www.plivo.com/docs/voice/api/calls.md)) | Compared as if rupees | Kept with the call, the morning comparison, its alarm | **Wrong to judge, fixed. The unit itself is unproven**: OPERATIONS E-14 |
| `TotalCost` (the hangup notice) | UNKNOWN: "Total cost of the call" ([XML overview](https://www.plivo.com/docs/voice/xml/overview.md)) | As above | As above | As above |
| `billed_amount` (an audio stream) | "Cost in USD" ([audio streams](https://www.plivo.com/docs/voice-agents/audio-streaming/api/audio-streams.md)) | Added to `total_amount` as one figure | The morning comparison | **Wrong, fixed.** Held apart in dollars; added only in rupees. Whether an India account's is dollars: unproven, E-14 |
| `voice.*.rate`, `phone_numbers.local.rate` (price list) | UNKNOWN, and the only example is the United States ([pricing](https://www.plivo.com/docs/account/api/pricing.md)) | Compared only when the console said rupees. The console told the operator to read the unit off Plivo's console, which shows rupees whatever the API counts | Price screen, price alarm | **Wrong advice, fixed; unproven.** Dollars are now converted; a list recorded as rupees that sits at an eightieth asks first |
| `monthly_rental_rate` (a number's rent) | "Monthly rental fee in USD" ([search](https://www.plivo.com/docs/numbers/phone-numbers.md)), "Monthly fee (USD)" ([rented](https://www.plivo.com/docs/numbers/account-phone-numbers.md)). **Our India account too**: our first number, bought at ₹200 a month on Plivo's console, came back as 2.50 (our live console, 19 Dec 2026, read by the coordinator), and 200 / 2.50 = 80 | Read into fields named `_usd`, then labelled **rupees** on screen, so the live console said "Costs us ₹2.50 a month" | Operator's number screens; `phone_numbers.monthly_rental_usd`. Never metered: the cost is the rent an operator attests | **Label wrong, fixed. Proven dollars**, recorded under What Plivo's number rents are counted in; with 80 saved it reads ₹200 (`engine/carriers.rent_in_rupees`). Clients see only our own rupee price |
| Plivo's rupees per dollar | Not published. Its least recharge is "$25 USD or ₹2,000 INR" ([payments](https://www.plivo.com/docs/faq/billing-and-invoices/payments)), also 80 | None | Turns Plivo's own dollar figures into rupees, nothing else | **New setting.** 80 was observed on the balance and on a number's rent |
| Lookup, USD 0.004 a request | Dollars (read 11 Dec 2026) | Text only | A console sentence | right |

## Other phone companies and engines

| Figure | Docs say | Our code assumes | Ends up in | Verdict |
|---|---|---|---|---|
| Exotel `Price` (a call) | "Amount charged (INR/USD)" ([make a call](https://developer.exotel.com/api/make-a-call-api)): either one | Not read | Nowhere | right (not read) |
| Exotel number rent | The search names no currency; a purchase answers `"currency": "INR"` (mirror of 2 Dec 2026) | Not read; buying there is refused for this reason | Nowhere | right (not read) |
| Bolna `wallet` | No unit on the field ([user info](https://www.bolna.ai/docs/api-reference/user/info.md)); top-ups are "credited in US dollars" ([add funds](https://www.bolna.ai/docs/pricing/add-funds.md)) | Dollars | Wallet alarm and set-up check, against a threshold in dollars | right |
| Bolna `cost_breakdown`, `total_cost` | "in cents", currency not named ([execution](https://www.bolna.ai/docs/api-reference/executions/get_execution.md)) | Only "is it above nothing", to see which key ran | One alarm, no amount | right |
| Bolna number price, search | "Price of the number in USD" ([search](https://www.bolna.ai/docs/api-reference/phone-numbers/search.md)) | Dollars | Operator's screen, `monthly_rental_usd` | right |
| Bolna number price, buy | "in cents", currency not named ([buy](https://www.bolna.ai/docs/api-reference/phone-numbers/buy.md)) | US cents, divided by 100 | `purchase_price_usd`, shown to the operator | right in size (500 beside the search's 5); the currency is inferred from the search page |
| Bolna number price, list | `"$5.0"` ([list](https://www.bolna.ai/docs/api-reference/phone-numbers/get_all.md)) | Dollars | Operator's screen | right. Its cost is the attested rupee rent |
| Pipecat Cloud minutes | US dollars a minute ([pricing](https://www.daily.co/pricing/pipecat-cloud/)) | Attested in dollars; nothing is read from its API | Cost floor, at the live rate; warm cost shown in dollars | right |

## Speech, models and messages

No amount is read from any of these APIs: we meter characters, seconds and tokens, and price them at
figures an operator recorded.

| Figure | Docs say | Our code assumes | Ends up in | Verdict |
|---|---|---|---|---|
| Cartesia plans and characters | Usage in credits, about one a character; agents in US dollars ([pricing](https://docs.cartesia.ai/pricing)) | Plan fees in dollars at the planning rate; metering at the attested rupees per 1,000 characters | Cost floor, recorded cost | right |
| Sarvam speech, voices, models | Rupees, without GST ([pricing](https://docs.sarvam.ai/api-reference-docs/getting-started/pricing)) | Rupees | Attested price, cost floor, recorded cost | right |
| Google Gemini tokens | US dollars per million tokens ([pricing](https://aistudio.google.com/docs/pricing)) | Dollars per million, at the planning rate | Attested price, recorded cost | right |
| Azure OpenAI tokens | "Prices are calculated based on US dollars", per million ([pricing](https://azure.microsoft.com/en-us/pricing/details/cognitive-services/openai-service/)) | Dollars per million, at the planning rate | Attested price, recorded cost | right |
| WhatsApp messages | Rates exist in several currencies, fixed for the account when it is made; the webhook carries no amount ([pricing](https://developers.facebook.com/docs/whatsapp/pricing/)) | The operator records rupees | Recorded cost of a message we absorb | right as recorded. Our own account's billing currency: unproven, read it on Meta's first invoice |
| Resend | Not checked: no amount or price of theirs is in our code | None | Nowhere | right (not read) |

## Payments

| Figure | Docs say | Our code assumes | Ends up in | Verdict |
|---|---|---|---|---|
| Razorpay `amount` (payment, order, refund, dispute, link) | "smallest currency sub-unit", with `currency` beside it ([payment entity](https://razorpay.com/docs/api/payments/entity/)) | Paise. A payment, refund or dispute in any other currency is refused; `paise_to_inr` is the one conversion | Client credit, refunds | right |
| Razorpay settlement `amount` | Page not read again today; our client reads no currency from it | Paise | A report to the operator; nothing is credited or charged from it | unproven, and moves no money |
| Razorpay fee | Not read; attested as a percent | Percent | Margin | right |

## The exchange rates in use

| Rate | Where it comes from | What uses it |
|---|---|---|
| Live rate | Published reference rates, rupees per one dollar with the pair checked on each read (FBIL, then [Frankfurter](https://frankfurter.dev/)) | Bolna number rent where it was metered in dollars, the live cost floor |
| ₹95, planning | Founder's decision (D-768), deliberately at or above the market | List prices of models, Cartesia plans, the refusal floor |
| Plivo's own (80 observed) | An operator, from Plivo's console | Plivo's dollar figures only. No cost or price of ours converts at it (`tests/vendor_money_test.py`) |

Who converts at a rate of its own: Plivo (80, observed). Bolna credits a rupee top-up in dollars at "the
day's exchange rate" plus 18% GST. The others bill in the currency above.

## Could a wrong unit be in what we stored?

No call had run on Plivo when this was written, so probably nothing. These only read. Run each on the
server.

```
sudo -u postgres psql whyb -c "SELECT carrier, count(*) AS calls, count(answered_at) AS answered, max(created_at) AS latest FROM voice_calls GROUP BY carrier"
```
No `plivo` row, or 0 answered: no call charge can exist anywhere. Charges are kept only inside a call's
sealed facts and in Redis for eight days, never in a cost.

```
sudo -u postgres psql whyb -c "SELECT unit_type, meta->>'provider' AS provider, meta->>'source_currency' AS currency, meta->>'currency_stated' AS stated, meta ? 'source_usd' AS from_dollars, count(*), min(unit_cost_paid), max(unit_cost_paid), max(occurred_at) FROM usage_events WHERE meta::text ~* 'plivo|pipecat|source_usd' GROUP BY 1,2,3,4,5 ORDER BY 1"
```
Right: no row with `provider` `pipecat` and `from_dollars` `t`. Such a row would be a Plivo rent
converted as dollars, which the code does not do.

```
sudo -u postgres psql whyb -c "SELECT id, provider, purchase_price_usd, monthly_rental_usd, client_inr_per_month, created_at, released_at FROM phone_numbers WHERE provider = 'pipecat' OR engine_number_ref LIKE '%plivo%'"
```
`monthly_rental_usd` is Plivo's figure as stated: about 2.5 means dollars, about 200 means rupees.
On 19 Dec 2026 production held one such row, at 2.50. Nothing reads it as rupees after D-1138: the
client's Numbers page names its currency only once confirmed, and the monthly cost of a number our
own accounts rent is the attested rent, never this column (`workers/number_rental`,
`number_supply._meter_purchase_month`). The row is right as it is and needs no repair.

```
sudo -u postgres psql whyb -c "SELECT (SELECT count(*) FROM credit_ledger WHERE meta->>'kind' = 'number_rental') AS wallet_rents, (SELECT count(*) FROM one_time_charges WHERE kind = 'number_rental') AS invoiced_rents"
```
What clients were charged for numbers, always at the rupee price an operator set.

```
sudo -u postgres psql whyb -c "SELECT 'minute' AS what, rate_key AS name, inr_per_min AS figure, effective_from, source_note FROM platform_engine_minute_prices WHERE engine = 'pipecat' UNION ALL SELECT 'cost', subject, value, effective_from, source_note FROM platform_cost_attestations ORDER BY 1, 2, 4"
```
The typed prices. `carrier` should be near 0.376 and `carrier_number_month` near 200. If either is an
eightieth of that, record the right one: a new row from its own date, never a change to the old one.

```
sudo -u postgres psql whyb -c "SELECT key, value, note, updated_at FROM platform_settings WHERE key LIKE 'plivo%' ORDER BY key"
```
What has been confirmed so far, by what reading and when. `plivo_price_list_currency` `INR` was advised
by our own checklist until today; confirm it again against the API's figures.

```
sudo -u postgres psql whyb -c "SELECT code, occurrences, first_seen_at, last_seen_at, cleared_at, detail FROM platform_alerts WHERE code LIKE 'carrier_balance%' OR code LIKE 'carrier_charge%' OR code LIKE 'plivo_price%' ORDER BY last_seen_at DESC"
```
Alarms raised on the wrong unit. They are history and stay.

If a ledger row is ever found wrong, the repair is one compensating row (`scripts/correct_cost_unit.py`
is the pattern), never an UPDATE.
