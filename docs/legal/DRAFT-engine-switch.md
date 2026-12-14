# Legal text for the engine switch (D-1097, D-1124, D-1125): what was put in, and what the founder signs off

**Version L** (our own call program, carrier Plivo) was chosen by the founder on 10 Dec 2026
(D-1125). Its text is now in the page modules in `apps/web/src/lib/legal/` as:

| Document | Revision | Material | Re-acceptance |
|---|---|---|---|
| Privacy Policy | 29 | yes | every owner accepts again (blocking) |
| Data Processing Addendum | 19 | yes | every owner accepts again (blocking) |
| Sub-processors | 26 | yes | readable, not accepted; DPA clause 5 notice applies |
| Terms of Service | 20 | no | none (a definition and a description, as revisions 11 and 16) |

The home page and `/security` carry one paragraph on where a call runs (`WHERE_IT_RUNS` in
`apps/web/src/lib/marketing/compliance.ts`). It said every call runs on a hosted platform that keeps
data in India; it now says what the sub-processor page says, and is part of the same sign-off.

The revisions ship with the release that removes ThinnestAI, which deploys only after calls have
moved to our own program (deploy precondition 1). **The founder signs this text off before that
release ships.** Reading order for the sign-off: the `/security` paragraph; sub-processors §2 (the table) and §3.4, §3.7;
privacy §6, §8 "The call itself", §9, §12; DPA clauses 2, 5 and 8.

## Who is behind each public category now

The public pages print no vendor names (D-679); `SUBPROCESSOR-REGISTER.md` is the named list.

| Company | Public category | Status on the pages |
|---|---|---|
| Plivo | telephony | Core |
| Exotel | telephony | Configured, not enabled |
| Sarvam | voice-platform, text-to-speech, post-call-extraction, language-models (standby) | Core |
| Google (Gemini, our key) | voice-platform, language-models | Core |
| Cartesia | text-to-speech | Enabled for Studio agents |
| Daily.co (Pipecat Cloud, Mumbai) | voice-platform | Configured, not enabled |
| Hostinger | hosting | Core; runs our call program while it runs there |
| Bolna | voice-platform, telephony | Configured, not enabled (backup) |
| ThinnestAI | former-voice-platform | Former, until its deletion is recorded |

## How the draft's open items were handled

1. **B or L.** L. Bolna stays on the pages as the backup, "configured, not enabled", with its
   United States processing and its missing per-call deletion stated (sub-processors §3.1, §3.7),
   so a switch to it needs no new text, only the notice DPA clause 5 promises (or, in an
   emergency like-for-like replacement, notice within 72 hours). Version B's separate passages
   are no longer needed and were removed from this file.
2. **Where the program runs: NOT DECIDED** (D-1125 lists it as open). The pages state what is
   true for both: the program runs on our own application server (the hosting row) or on Pipecat
   Cloud's Mumbai region, and Pipecat Cloud is "configured, not enabled" until calls are moved
   onto it. **Founder:** if Pipecat Cloud is chosen, moving calls there adds a sub-processor that
   receives each call; with a live client that is 30 days' email notice under DPA clause 5 first.
3. **Sarvam's training clause (gate E-5): OPEN, founder's decision.** The pages state today's
   fact: no order form is signed, so a company whose terms permit training hears every caller
   live and speaks every Clear agent (sub-processors §3.4, privacy §6, DPA clauses 2 and 5).
   Publishing this text is accepting that passage. If the order form is signed, those passages
   change in a new revision.
4. **Bolna erasure (gate E-4): unchanged.** The pages say a request to erase a person is sent to
   its support in writing and recorded as done only when they confirm it.
5. **Data processing agreements (gate E-6): OPEN.** DPA clause 5's exceptions now name the
   carrier, the cloud service, the backup platform, Sarvam (no order form), ThinnestAI (no DPA
   recorded) and Cartesia (unsettled). Delete each one, in a new revision, on the day it stops
   being true.
6. **Notice: founder's to confirm.** DPA clause 5 promises 30 days' email notice before a new
   sub-processor receives a client's data. Plivo is new, and Sarvam now receives the caller's live
   voice. Whether a live client is owed that notice for the switch is a fact only the founder has
   (who is a live client today); if one is, the email goes out before the switch or the switch is
   treated as the emergency replacement the clause allows, with notice within 72 hours.
7. **Versions.** Done as above, with hashes printed by `pnpm -C apps/web legal:hashes`.

## Where the text differs from the draft

- **ThinnestAI does not "leave".** The draft said it leaves the list. It may still hold the
  recordings, transcripts and numbers of the calls it ran, and `runbooks/processor-erasure.md` §6
  forbids telling anyone its copy is gone before it confirms. So the sub-processor page keeps it
  as a **Former** row (category `former-voice-platform`, with a definition of "Former" in §1) that
  says it ran calls from 7 October 2026 until December 2026 and may hold those records until it
  deletes them; privacy §8, §9 and §12 and DPA clauses 2, 5 and 7 say the same. The row, its
  category and `REGISTER_ONLY["ThinnestAI"]` in `scripts/check_subprocessor_coverage.py` go
  together once its written confirmation that it holds nothing of ours is filed.
- **No switch date is printed.** The pages say "December 2026": the switch cannot be earlier (the
  0.10.0 release of 3 Dec 2026 still ran on ThinnestAI) or later (ThinnestAI announced it shuts
  down on 31 Dec 2026).
- **The carrier's location** is stated as Plivo's own documentation: Indian numbers only on
  accounts kept in its India data region. No India residency is claimed for any speech or model
  leg.
- **What our program leaves behind.** The draft said "Nothing keeps a copy of the call but us".
  Sarvam keeps what it receives for 30 days after last access by default and Google keeps prompts
  for a limited time to detect misuse, so the pages say no recording or transcript is left with
  anyone else, and that those two keep what they receive on their own terms. A person's erasure is
  not passed to either, and privacy §12 and the DPA's erasure callout now say so.
- **Stale hosting text corrected in the same revisions.** The pages said the server was not
  provisioned because no client data was in production; it has run the service since 7 Oct 2026.

## What does not change

The AI and recording notices, the truthful answers, the do-not-call rules, the 90-day recording
floor, every retention period of ours, and the in-app assistant's consent and masking rules.
