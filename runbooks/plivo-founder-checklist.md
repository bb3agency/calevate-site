# Plivo: what the founder does by hand

Everything here is a step only a person can take: in Plivo's console, in our admin console, or by
writing to Plivo. The code does the rest (`carriers.md`, Plivo). Tick each one off as it is done.
Figures were read in our Plivo console on 11 Dec 2026 (India-region organisation, free trial).

**(0.12.0)** marks what the release before it does not have. The switch is made on 0.11.0
(`engine-switch.md` section 9), so leave those until 0.12.0 is on the server; the switch needs none of them.

## 1. The Plivo account

- [ ] **Business KYC, not individual.** Phone Numbers > Start KYC > Verify as a business. Individual
      KYC caps the account at ₹2,500 a month, 5 numbers and 5 calls at once; business KYC lifts all
      three (50 calls at once). The first application must be signed and carry the company seal.
- [ ] **Upgrade to Professional** before the trial ends (Billing > Plans & pricing).
- [ ] **Add credit.** Billing > Overview > Add credit. Indian accounts never top up by themselves:
      when the balance reaches nothing, every call stops.
- [ ] **Plivo's own balance emails.** Alerts > Balance alerts > Add threshold (up to three). Do it
      before the switch: until 0.12.0, whose own balance alarm they then back up, nothing else tells us.
- [ ] **Recordings private.** Organization settings > Voice settings > switch on
      **Enable basic auth for recording URLs** > Save settings. We never ask Plivo to record, but any
      recording it holds is otherwise public to anyone with its link.
- [ ] **Check the region** once: the organisation switcher must say **India region**. It does today.
- [ ] **India allowed for outbound calls.** Voice > Geo Permissions: India must be switched on. A
      country switched off there drops every dial to it before it rings, with hangup cause 2030
      "Destination Country Barred" (Plivo's hangup-causes page, mirrored 2 Dec 2026), which our
      dashboards report as a refusal of our account, not of the person rung.

## 2. Our admin console

- [ ] **Plivo Auth ID**: Platform configuration > Our own call loop > Plivo Auth ID. Copy it from
      Plivo's home page.
- [ ] **Plivo Auth Token**: Credentials and keys > `plivo_auth_token` > paste > **Test with the
      vendor** > Save. Type it yourself; it is a secret.
- [ ] **Prices** (per-minute rates panel and cost attestations):
  - the line minute, `carrier`: **₹0.376 a minute**, 30-second steps;
  - number rent, `carrier_number_month`: **₹200 a month**.
- [ ] **What Plivo's balance is counted in**: **US dollars**, and **Plivo's rupees for one dollar**:
      **80** (Switch engine > our own call loop > Phone carrier). Reason: "API 12.5, console ₹1,000,
      19 Dec 2026". Until both are saved our balance alarm is off.
- [ ] **What Plivo's number rents are counted in**: **US dollars**. Reason: "API 2.50, console ₹200,
      19 Dec 2026".
- [ ] **Currency of Plivo's price list for our account** (Platform configuration): compare our price
      screen with Plivo's console first. The same figure is rupees; an eightieth is US dollars. This list
      used to say INR; check it again if you set it.
- [ ] **What Plivo's call charges are counted in**: only after the first real call (OPERATIONS E-14).
- [ ] (0.12.0) **Plivo calls started per second**: **2** (Organization settings > Account limits shows the plan's
      figure; change ours if Plivo raises it).
- [ ] **Simultaneous calls on our call loop**: the smaller of what Plivo allows (50 on Professional with
      business KYC, 5 on individual KYC) and what the loop takes, which **Check now** shows ("0 of 10
      calls in use"). On today's server that is **10**, which is already set.
- [ ] (0.12.0) **Plivo applications we accept**: after the first `plivo_application_unknown` alarm, add the ids
      of any application on the account that we knowingly keep (for example Bolna's).

## 3. Complaints about calls (UCC) (0.12.0)

- [ ] Admin console > **Call complaints** > **Show the callback address** > copy it into Plivo's
      console under Phone Numbers > UCC as the callback URL. Set it again after any rotation of the
      webhook intake key, because the key is in the address.

## 4. Free trials

- [ ] After our own business KYC is approved, **buy one number for the shared trial line** on the
      main account, then choose it in Platform configuration > Free trials > Shared trial number.
      Until then, trial test calls cannot ring.

## 5. Before turning on the landline check (0.12.0)

- [ ] Look up one Indian number in Plivo's console Lookup. Only if it answers with a line type,
      switch on **Check which campaign numbers are landlines**. It costs USD 0.004 a number.

## 6. Questions to send Plivo in writing

1. Is there any charge for audio streaming on an India-region Professional account? The console
   price list and their assistant say it is included; the Streams API has a per-stream
   `billed_amount` in USD.
2. In what currency are a call's `total_amount`/`TotalCost`, a stream's `billed_amount`, a number's
   `monthly_rental_rate` and the Pricing API's figures on an India account, and at what rupees per dollar?
   (`cash_credits` is dollars at 80: our account, 19 Dec 2026.)
3. Does a call's `total_amount` already include its audio stream's charge? (We add the two.)
4. ~~Is India billing in 30-second or 60-second steps?~~ Answered by Plivo's account-limits page
   (mirrored 2 Dec 2026): "Calls in the India data region are billed at a 30-second pulse". The
   calls page's "Minimum charge is 60 seconds" is its general rule.
5. Must our audio-stream (WebSocket) server itself be in India for media anchoring?
6. Is a JSON-body callback (stream status) signed over its fields like a form post?
7. Can `#ct=..&rt=..` timeouts be added to `answer_url` without breaking V3 signatures?
8. Does PATCH on a compliance application accept `callback_url`?
9. Is there a maximum number of sub-accounts? Are the 50 calls at once and 2 calls a second shared
   across sub-accounts?
10. Does a main-account listing of numbers, applications and calls include sub-account items?
11. For UCC: which time zone and hour end the five-business-day window, and are public holidays
    excluded? What is the UCC API's rate limit?
12. Does Lookup work for +91 numbers on an India-region account?
13. ~~Do the 140/160 series have a smaller pool of simultaneous calls of their own?~~ Yes, per the
    account-limits page (mirrored 2 Dec 2026): a separate allocation per series, set by Plivo when
    the numbers are provisioned; above it a dial is refused `403` "Series Concurrency Limit
    Breached for 91140/91160". Ask Plivo what ours is when such numbers are rented.
14. Does Plivo keep a compliance application's documents after we delete it?
15. A data processing agreement (DPA): none is offered in the console.
