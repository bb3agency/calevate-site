# Emails: every message the platform sends

**Live (D-933, applied with the WHYB Voice name, D-1127).** Part 1 lists every email, Part 2
the senders, Part 3 the words. The code is the source of truth for the exact sentences: each
composer is named in Part 1, and `tests/email_wording_test.py`,
`tests/owner_messages_guard_test.py` and `tests/auth_email_html_test.py` render them.

Placeholders: `{Product}` = `apps/api/core/brand.PRODUCT` (WHYB Voice); `{domain}` =
`apps/api/core/console_links.DOMAIN`; `{entity}` = `brand.LEGAL_ENTITY_NAME` ·
`brand.REGISTERED_ADDRESS` (mirrors of `apps/web/src/lib/legal/placeholders.ts`, held equal
by `tests/brand_tokens_test.py`); `{app}` = `https://app.{domain}`; `{business}` = the
client's business name; `{agent}` = the agent's name. A name or domain written into an email
module as a literal is refused by `tests/email_brand_guard_test.py`.

---

## 1. Inventory

Sender purposes (Part 2): **SEC** security · **NOT** notifications · **BIL** billing ·
**ALR** alerts · **OPS** operator. Every email carries the Reply-To `notifications_reply_to`
(`support@whybvoice.com`) and has a plain-text part saying what the HTML says.

Every email a person receives is built by `apps/workers/email_render.product_email`. Four do
not use it, and why: O1 and O2 are alarms with their own layout (`core/alert_email.py`,
D-790); O4 is sent by the host's scripts, not the app; O5 is a plain-text letter to another
company's support desk.

### Sign-in and account security (`apps/workers/auth_email.py`, words in `apps/workers/email_render.render`)

| # | Email | Trigger | Recipient | Purpose |
|---|---|---|---|---|
| A1 | Sign-in code | password accepted on a realm that asks for a second factor (admin always, D-170) | the person signing in | SEC |
| A2 | Confirm-it's-you code | a signed-in person makes a sensitive change (step-up) | that person | SEC |
| A3 | Email verification code | an address is added or changed on an account | the new address | SEC |
| A4 | Sign-up code | self-serve sign-up (`authn/registration.py`) | the address signing up | SEC |
| A5 | Already have an account | sign-up attempted with an address that has an account | that address | SEC |
| A6 | Password reset | "Forgot password" | the account's address | SEC |
| A7 | Invitation | an owner, or our team, invites somebody | the invitee | NOT |
| A8 | Administrator set-up | the first administrator (`scripts/bootstrap_admin.py`) or an operator added in the console | that administrator | SEC |
| A9 | Account address changed | an operator changes a client's billing (notice) address (`workers/account_closure.py`) | the PREVIOUS address | SEC |

### Account and product (`NOT`)

| # | Email | Trigger | Recipient | Code |
|---|---|---|---|---|
| N1 | Account closed | an account is closed (owner or operator) | billing address + active owners | `workers/account_closure.py` |
| N2 | Account reopened | a closed account is restored before erasure | billing address + active owners | `workers/account_closure.py` |
| N3 | Trial started | a free trial begins | billing address | `workers/trial_notices.py` |
| N4 | Trial ending | about a day before the trial ends | billing address | `workers/trial_notices.py` |
| N5 | Free test minutes used | trial minutes run out before the end date | billing address | `workers/trial_notices.py` |
| N6 | Maintenance planned / changed / started / finished | an operator schedules, amends, opens or closes a window | billing address + active owners | `workers/maintenance.py` |
| N7 | Line notice (healer) | an agent's line is struggling, down, back, its script or voice was changed, or a platform outage (D-701) | billing address + active owners | `workers/healer.py`, `healer/notices.py` |
| N8 | Number held / about to be released / released | a number goes on hold, its release is near, or it is released | billing address + active owners | `workers/number_holds.py` |
| N9 | Weekly knowledge digest | weekly, per agent with enough calls | billing address | `workers/kb_aggregation.py`, `kb/insights.render_digest` |
| N10 | Business verification approved / rejected | an operator decides a KYC review (D-932) | billing address + active owners | `workers/kyc_notices.py` |
| N11 | Daily summary (D-944) | once a day at 20:58 IST (or 08:02 IST for the day before, D-1048), only for an account whose owner turned it on, and not on a day with nothing in it | billing address + active owners | `workers/owner_digest.py`, `notifications/daily_summary.py` |
| N12 | Campaign archived / deleted by our team | an operator archives a client's campaign or deletes a draft one (F-10) | billing address + active owners | `workers/campaign_archive_notice.py` |
| N16 | Event destination paused | a client's server kept refusing the events we sent, so we stopped sending to it (D-1049) | billing address + active owners | `workers/webhooks_breaker.py` |
| N17 | Next step for a new number | an operator presses for the client's turn: start, one more certificate, confirm, choose who answers, move callers (D-1117) | billing address + active owners | `workers/new_numbers.py` |
| N18 | Complaint about a call | the phone company forwards a complaint against the client's number | billing address + active owners | `workers/carrier_complaints.py` |

### Billing (`BIL`)

| # | Email | Trigger | Recipient | Code |
|---|---|---|---|---|
| B1 | Platform fee due / reminder / outgoing paused | monthly fee issued; reminder; grace ends unpaid | billing address | `workers/billing.py` |
| B2 | Low credit / credit run out | wallet crosses the low or empty level | billing address | `workers/wallet_alerts.py` |
| B3 | Credit lapsing | a credit lot nears its lapse date | billing address | `workers/credit_expiry.py` |
| B4 | Auto-recharge started / done / failed / switched off | the auto-recharge flow | billing address | `workers/razorpay_jobs.py` |
| B5 | Mandate approved / ended | the card or UPI mandate is confirmed or ends | billing address | `workers/razorpay_jobs.py` |
| B6 | Complimentary credit / made a paid account | a super admin grants credit or converts a trial | billing address | `workers/comp_notices.py` |
| B7 | Calling rates changing | the rate card changes for this client | billing address | `workers/rate_card_notice.py` |
| B8 | Dispute decided (won / lost / closed) | the first won, lost or closed outcome of a payment dispute (D-932) | billing address + active owners | `workers/razorpay_jobs.py` |

### Call, lead and team alerts (`ALR`)

| # | Email | Trigger | Recipient | Code |
|---|---|---|---|---|
| L1 | Hot lead | a call makes its lead hot or matches the agent's rule (2-minute SLO, D-967) | billing address, unless it is also a team address told about the call | `workers/notifications.py` |
| L2 | Caller needs your team | the same calls as L1, to the team half of the hot-lead list | every verified team address | `workers/team_alerts.py` |
| L3 | Caller-alert address code | a team contact address is added (SEC sender: it is a code) | that address | `workers/team_alerts.py` |
| N13 | Campaign finished (D-1048) | a campaign completes, unless the owner switched its email off in Alerts; held by quiet hours and folded by the daily limit | billing address + active owners | `workers/notifications.notify_campaign_finished` |
| N14 | Alerts that waited (D-1048) | quiet hours end, or the day ends after the daily limit was reached, with alerts held | billing address + active owners | `workers/notifications.release_held_alerts` |
| N15 | Sample alert (D-1048) | a person presses Send me a sample email in Alerts | that person's own address | `workers/notifications.send_alert_sample` |

### Operator (`OPS`, to our own team, and O5 to a vendor)

| # | Email | Trigger | Recipient | Code |
|---|---|---|---|---|
| O1 | Alarm: [whyb/{env}/{service}] Action needed / Still open: {headline} ({code}) | an `alert()` classed as needing action (D-790) | `alerts_email` | `core/alerting.py`, `core/alert_email.py` |
| O2 | Alarm cleared: [whyb/{env}/{service}] Cleared: {headline} ({code}) | an episode stays quiet | `alerts_email` | `workers/alerts.py` |
| O3 | Complimentary grant made | a super admin grants credit, or a partner reward is paid | every super admin | `workers/comp_notices.py` |
| O4 | Backup alarms | the host's backup checks fail | `/etc/whyb/alerts.env` | `scripts/backup/`, not the app transport |
| O5 | Erasure request to a voice platform: Data deletion request: {n} calls / agents | an erasure reaches calls or agents Bolna holds, which it deletes only on a written request; at most once per task, its own ids only | Bolna's support address (`processor_erasure.MANUAL_ERASURE_ADDRESSES`) | `workers/engine_erasure_requests.py` |
| O6 | A client asks for more calls at once | a client asks from its Numbers page | every super admin and admin | `workers/call_line_requests.py` |

### Not sent

Welcome and onboarding, agent published, number bought, top-up receipt for a manual payment
(only auto-recharge mails, B4), invoice delivery, refunds, Pip job finished, WhatsApp
connection events, account erasure completed, sign-in from a new device. A new one is built
with `product_email`, names its purpose, and is added here and to
`tests/email_senders_test.py`.

---

## 2. Senders

`whyb_shared.config.EmailPurpose` and `email_sender()` pick the address; every
`get_transport(purpose)` call names its purpose and `tests/email_senders_test.py` holds each
module to the table above.

**One mailbox, `support@whybvoice.com`, for every sender and every reply (founder, 12 Dec
2026).** It is the default of `notifications_from`, the other four settings stay unset, and an
unset purpose sends from `notifications_from`. What tells the mails apart in an inbox is the
display name.

| Purpose | Setting (ops console, live) | Value | Sent as |
|---|---|---|---|
| SEC | `sender_security` | unset | WHYB Voice <support@whybvoice.com> |
| NOT | `notifications_from` | `support@whybvoice.com` (default) | WHYB Voice <support@whybvoice.com> |
| BIL | `sender_billing` | unset | WHYB Voice Billing <support@whybvoice.com> |
| ALR | `sender_alerts` | unset | WHYB Voice Alerts <support@whybvoice.com> |
| OPS | `sender_operator` | unset | WHYB Voice Ops <support@whybvoice.com> |

- **Display names** are `core/transport.SENDER_NAMES`, built from `brand.PRODUCT` and sent by
  both the Resend and the SMTP transport. They are not typed into a setting; an address
  configured with a name of its own keeps the address and is sent under ours.
- **A purpose can still be given its own address** from the ops console, without a deploy.
- **DNS:** none beyond the domain itself. Resend: "Once a domain is verified in your Resend
  account, you can send from any email address at that domain"
  (resend.com/docs/knowledge-base/how-do-I-create-an-email-address-or-sender-in-resend, read
  29 Oct 2026). The domain is verified once (SPF, DKIM, DMARC).

---

## 3. Wording

Rules: subject says what happened, specific and short; first line says what happened, second
what to do; one button; no exclamation marks; no vendor names (D-679); never another
product's wording. Every legally required and security sentence is kept. Amounts are in
`display_inr` form and times name IST.

**Frame** (`email_render.product_email`): logo, heading, up to 3 lines, then whichever of these
the email has: a code, facts, a longer detail (a call's summary, a week's counts), a button, a
tinted note. Footer: the reason line, `{entity}`, and for mail a person can switch off a link to
Notification settings (`{app}/c/{slug}/settings/alerts`).

Footer reason lines:
- SEC: "You got this because someone used this email address on {Product}."
- NOT, and B8: "You got this because you own {business} on {Product} or handle its billing."
  Both halves, because these go to the owners and to the billing address.
- BIL: "You got this because you are the billing contact for {business} on {Product}."
- L1, L2: "You got this because this address receives alerts for {business}." L1 adds the
  settings link; L2 does not, because a team address may have no sign-in.
- N11, N13, N14, N15, A7, A8, A9 and L3 say their own reason.
- O3, O6: "You got this because you are an administrator of {Product}."

### Security

| # | Subject | Heading | Lines | Button | Note |
|---|---|---|---|---|---|
| A1 | Your {Product} sign-in code | Your sign-in code | Enter this code to finish signing in. | (code; expires in 10 minutes, works once) | It is sent only after the password was entered correctly, so someone may know it. Do not share the code; change the password. |
| A2 | Confirm it's you | Confirm it's you | Enter this code to confirm the change you asked for. | (code) | It is sent only from a signed-in session, so someone may be using the account. Do not share the code; change the password. |
| A3 | Confirm your email address | Confirm your email address | Enter this code in {Product} to confirm this address is yours. | (code) | You can ignore this email. Nothing changes without the code. |
| A4 | Your {Product} sign-up code | Finish creating your account | Enter this code to finish creating your {Product} account. | (code) | You can ignore this email. No account is created without the code. |
| A5 | You already have a {Product} account | You already have an account | Someone tried to sign up with this address. Nothing new was created. Sign in as usual, or choose a new password. | Choose a new password | Works once, expires in one hour. Your account and password have not changed. |
| A6 | Reset your {Product} password | Reset your password | Choose a new password with the button below. | Choose a new password | Works once, expires in one hour. If you didn't ask, your password has not changed. |
| A8 | Set up your {Product} administrator account | Set up your administrator account | You have an administrator account on {Product}. Set a password to finish. | Set your password | Works once, expires in one hour; if it expires, ask for another. |
| A9 | Your {Product} notice address changed | Your notice address changed | Account notices for {business} now go to a different address, so this is the last one sent here. | (none: the reader may no longer have access) | Reply or telephone us straight away; we will change it back and check who asked. Neither address is named. |
| L3 | Your code for caller alerts | Confirm this address | Someone at {business} added this address. Enter this code on the Tell my team screen. | (code; expires in 30 minutes) | You can ignore this email. Nothing is sent here without the code. |

### Account and product

| # | Subject | Heading | Says | Button |
|---|---|---|---|---|
| A7 | {inviter} invited you to {business} on {Product} | Join {business} on {Product} | Set a password to get started. Works once, expires in 72 hours. An invitation from our own team names the business alone. Both names are cut to 60 characters. | Accept the invitation |
| N1 | Your {Product} account is closed | Your account is closed | What has stopped; the erasure date and how to reopen or get a copy before it, or that no erasure is scheduled; the operator's reason; what happens to rented numbers. | (none: nobody can sign in, so a reply is the way back) |
| N2 | Your {Product} account is open again | Your account is open again | The team can sign in, agents can be published and answer again, the erasure is cancelled, nothing was deleted. | Open your dashboard |
| N3 | Your free trial has started | Your trial has started | How long it runs and until when; what is free; what happens after. An account that has not paid is told its trial is test calls only, and how to go live. | Add credit, or Open your dashboard for an invoiced account |
| N4 | Your free trial ends in about a day | Your trial ends soon | The end time; what happens to calls then. | as N3 |
| N5 | Your free test minutes are used | Your test minutes are used | The minutes used, that the trial has ended, how calls carry on. | as N3 |
| N6a | Planned maintenance on {date} | Planned maintenance | From when to when, why, that callers are still answered, that campaigns resume where they stopped, that nothing is deleted. | See live status (`https://status.{domain}`) |
| N6b | Planned maintenance has changed: {date} | Planned maintenance has changed | as N6a, with the new times | See live status |
| N6c | Maintenance has started | Maintenance has started | as N6a, until about when | See live status |
| N6d | Maintenance is finished | Everything is back | The dashboard is available again and campaigns resumed. | Open your dashboard |
| N7 | (the headline from `healer/notices`) | same | What happened · What we did · What you need to do (D-701) | See what happened |
| N8a | Calls to your number have stopped | same | Why; the day each number is given up, named by its agent; that it cannot come back; how to keep it. | Add credit (none on a closed account: reply to reopen) |
| N8b | Your number will be released on {date} | Your number will be released | as N8a, marked as a reminder | as N8a |
| N8c | We released your phone number | Your number was released | Why, which, that it cannot come back, no more rent. | Open phone numbers (none on a closed account) |
| N9 | What your callers asked this week | What your callers asked | `render_digest`'s text unchanged: counts only, checked by `assert_text_carries_no_call_content` before it is framed. | Add answers |
| N10 | Your business is verified · We could not verify your business | same | Approved; or the reviewer's reason and to send it again. | See what is next · Fix and send again |
| N11 | Since yesterday evening: {n} calls answered, {n} new leads (Today: the first time, Yesterday: in the morning). It names what it covers; a later call is in the next one | Your day on the phones | Answered and missed; new leads; call-backs waiting. Facts: spent today, cost per lead, up to three people at the goal stage with the number masked. | Open your dashboard |
| N12 | We archived your campaign “{campaign}” · We deleted your draft campaign “{campaign}” | without the name | What happened, what was kept, why. | Open campaigns |
| N13 | Your campaign finished | same | The result in one line. | See the results |
| N14 | While you were away: {n} alerts · {n} more alerts from today | Alerts that waited | Each one, up to ten, then how many more. | Open your dashboard |
| N15 | Sample alert from your AI agent | This is a sample | No call happened and nobody is waiting. | Open your alert settings |
| N16 | We paused sending to {destination} | same | Since when, that nothing is lost, how to resume. The destination is named by host only. | Open Integrations |
| N17 | Your business needs a new phone number · One more paper for your phone number · Your new phone number is here · Choose who answers your new number · Your new number is answering | same | The one thing to do now, and our team's note when there is one. | Start · Send it · Confirm it · Choose who answers · Move your callers |
| N18 | Someone complained about a call from your number | Someone complained about a call | Which number and day, that we stopped calls to them, the proof we need and by when. The complainant's number is not in the mail. | See it |

### Billing

| # | Subject | Heading | Says | Button |
|---|---|---|---|---|
| B1a | Your platform fee for {month} is due | Platform fee due | Amount, pay by, separate from calling credit, incoming calls keep being answered. | Pay now |
| B1b | Reminder: platform fee due {date} | Platform fee still unpaid | Outgoing calls pause then unless it is paid. | Pay now |
| B1c | Outgoing calls paused: platform fee unpaid | Outgoing calls are paused | They resume as soon as it is paid; incoming calls continue. | Pay now |
| B2a | Your calling credit is low: {balance} left | Credit running low | About how many minutes are left on each voice quality; what stops at zero. | Add credit |
| B2b | Your calling credit has run out | Your calls have stopped | Both outgoing and incoming stopped; what callers hear; adding credit restarts both. | Add credit |
| B3 | Some of your credit lapses on {date} | Credit lapsing soon | Amount, date, not refunded, oldest credit is used first. No amount in the subject (lock screens). | See your credit |
| B4a | Topping up your balance: {amount} | Top-up in progress | Why, the bank's notice before money is taken, one to two days, how to stop it. | Open billing |
| B4b | Payment received: {amount} | Payment received | Added to calling credit; the receipt is on the billing page. | Open billing |
| B4c | Your automatic top-up didn't go through | Top-up failed | The balance has not changed; add credit or check the payment method. | Add credit |
| B4d | Auto-recharge is off | Auto-recharge is off | The reason, and how to turn it on again. | Open billing |
| B5a | Automatic top-ups approved | Your payment method is approved | Approval does not switch auto-recharge on; the owner turns it on and chooses amounts. | Open billing |
| B5b | Your automatic top-up approval has ended | Automatic top-ups are off | The reason; approve again to keep the balance topped up. | Open billing |
| B6a | {amount} of credit added to your account | Credit added | A gift: no payment was taken and nothing is owed. Amount and balance. | Open your dashboard |
| B6b | Your {Product} account is now a paid account | You are on a paid account | No payment was taken; trial limits are lifted; any credit given with it. | Open your dashboard |
| B7 | Your calling rates change on {date} | Your rates are changing | Credit already bought is NOT affected; the new rate of every pack on each voice; today's rates until then. | See your credit |
| B8 | Your payment dispute is resolved (or closed) | same | The bank's decision, what happened to the held credit, the balance, whether outbound calls are back. | See your credit |

### Call and lead alerts

| # | Subject | Heading | Says | Button |
|---|---|---|---|---|
| L1 | {the call's outcome}: a call your AI agent flagged · A call your AI agent flagged for you (prefixed "Test call: " for the business's own test calls) | Someone is waiting for you (Your test call was flagged) | Your AI agent flagged this {lead noun} for you. Facts: name, masked number, stage by the business's own name, why. Then the redacted summary. | Open the lead |
| L2 | A caller needs your team: {agent} | A caller needs your team | {agent} needs someone to follow up. Facts: name, full number, time, reasons, what the agent noted. Then the redacted summary. | Open the call |

The hot-lead mail carries a masked number and a redacted summary (`redact()`): its recipient is
the billing address, which no role check stands behind. The team alert carries the full number,
because each team address was verified by its owner and the team rings back from it; its summary
is redacted. The caller's name and the summary are untrusted text: neither can become a link or
the button.

---

## 4. Unsubscribe headers (RFC 8058)

Not built. Gmail's sender guidelines (support.google.com/a/answer/81126, read 29 Oct 2026)
require one-click unsubscribe for "Marketing messages and subscribed messages" from senders
above 5,000 messages a day to Gmail; the page does not address transactional mail. Of the
emails above N9 (weekly digest) and N11 (daily summary, which the owner switches on and off
on Notification settings; its footer links there) are subscribed periodic messages. There is
no per-person email preference store to honour an unsubscribe, so a `List-Unsubscribe` header
would promise something nothing records. What it needs: a per-recipient opt-out row
(tenant-scoped, RLS, one migration), a signed one-click `POST` endpoint on the api, the digest
worker reading the row, and `Transport.send` gaining optional headers. Security, billing and
alert mail stay without it.
