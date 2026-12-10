# DRAFT — legal text for the engine switch (D-1097)

**Version chosen: L** (our own call program, carrier Plivo), by the founder on 10 Dec 2026 (D-1125), so the decisions below apply to version L. Where it runs, Pipecat Cloud or our own server, is not decided.

**Not published and not in force.** The public pages in `apps/web/src/lib/legal/` and their
versions are untouched: they still describe ThinnestAI, which still carries every call. The founder
signs this text off, then it is put in with the engine switch, in one change.

Two versions are drafted, because the switch goes to one of two engines:

- **B**: Bolna (`ENGINE=bolna`).
- **L**: our own call program (`ENGINE=pipecat`) on Plivo or Exotel, running on Pipecat Cloud or on
  our own server.

## Who is behind each category

The public pages print no vendor names (D-679). This is what each draft row means. The evidence is
in `SUBPROCESSOR-REGISTER.md`.

| Company | What it does after the switch | Public category | Today | In B | In L |
|---|---|---|---|---|---|
| ThinnestAI | Runs the whole call | telephony, voice-platform | In use | Leaves | Leaves |
| Bolna | Runs the call on our keys | voice-platform, telephony | Configured, not enabled | In use | Configured, not enabled |
| Daily.co (Pipecat Cloud) | Hosts our call program | voice-platform | Configured, not enabled | Configured, not enabled | In use, unless on our own server |
| Plivo | Numbers and the phone line | telephony | Configured, not enabled | In use if our account is connected at Bolna | In use when it is the chosen carrier |
| Exotel | The same | telephony | Configured, not enabled | As Plivo | As Plivo |
| Sarvam | Hears the caller, speaks Clear | voice-platform, text-to-speech | In use for extraction only | In use | In use |
| Google (Gemini, our key) | Answers the caller | voice-platform, language-models | In use | In use | In use |
| Cartesia | Speaks Studio | text-to-speech | In use | In use | In use |

## Before it can be published

1. **Choose B or L**, and for L the carrier and where the program runs. Delete the other version's
   passages. A page may not describe two systems as if both ran.
2. **Sarvam's training clause.** Its terms let it train on what it receives unless a signed order
   form says otherwise (ToS v2.0, s.17.5 and s.6.2). Today it reads transcripts. After the switch
   it hears every caller live and reads every Clear agent's words. Either sign the order form, or
   accept publishing the passage marked `SARVAM` below. This is the founder's decision
   (OPERATIONS gate E-5).
3. **For B: the United States.** Bolna runs a call on US servers whenever any of our own keys is
   used, and ours always are. The draft says so outright.
4. **For B: erasure.** Bolna's API has no way to delete one call's recording and transcript. Ask
   their support in writing how it is done and how long it takes, and correct the passage
   (gate E-4). Until then an erasure certificate may not say Bolna's copy is gone.
5. **A data processing agreement** with each company marked "In use" (gate E-6). Clause 5 of the
   DPA makes no exception for a company it does not list, so one is drafted for each gap.
6. **Notice.** DPA clause 5 promises 30 days' email notice before a new sub-processor receives a
   client's data, or 72 hours after an emergency like-for-like replacement. There are no live
   clients on 2 Dec 2026, so nobody is owed one yet. A client who joins before the switch is.
7. **Versions.** All three documents change materially. Add a revision to each in `versions.ts`
   and in `apps/api/legal/catalogue.py`, with the hash `pnpm -C apps/web legal:hashes` prints:
   privacy after 28, DPA after 18, sub-processors after 25. Privacy and DPA ask every owner to
   accept again. Terms §1, §7 and the exit clause say "hosted voice platform": true in B, and
   "the call platform" in L.

---

## 1. Sub-processors page

### Row `telephony`

**B**

- Does: "The calling numbers and the phone line the calls run over. The numbers are rented either
  from the voice platform in the next row or from a phone carrier where we hold our own account."
- Receives: "The caller's and the called number, when each call happened and how long it lasted,
  and the sound of the call as it is carried. To rent a number in a business's own name: the
  business's legal name, its GST number, its registration or GST certificate and, at one company,
  the owner's name."
- Location: "An Indian number is carried by an Indian phone network. Where the carrier keeps its
  records has not been verified for every carrier we can use."
- Status: "Core: every call is carried by one of them."

**L**

- Does: "The calling numbers and the phone line. A phone carrier where we hold an account rents the
  numbers, places and answers the calls, and passes their sound to our own call program."
- Receives: as B, plus "We do not ask the carrier to record."
- Location: "One carrier rents Indian numbers only to accounts kept in its India data region, and
  ours would be one. The other is an Indian company whose storage location has not been verified."
- Status: "Core: every call is carried by the one we have chosen. The other is configured, not
  enabled."

### Row `voice-platform`

**B**

- Does: "RUNS THE CALL. Since [DATE] the service uses a hosted voice platform that answers and
  places the calls and conducts them with speech and language services on our own accounts: a
  speech company turns what the caller says into text, a language-model provider answers, and a
  speech company speaks (the text-to-speech row). It records the call."
- Receives: "The most sensitive combination anything in this table receives. The platform and the
  speech company receive the caller's live audio. The platform also receives the agent's voice, the
  transcript, the caller's and called numbers, the agent's instructions, the details a campaign
  holds about the person called, and the recording, which we copy into our own storage and keep for
  90 days. The language-model provider receives the words of the conversation and the agent's
  instructions. Your knowledge is not stored with any of them: the agent asks our own store during
  the call, and the passage that answers is then part of the conversation."
- Location: "The United States for the platform. Its published documentation says calls that use
  our own accounts are processed on United States servers whatever else is set. The speech company
  is Indian and its published policy allows processing outside India (section 3.4). The language
  model's provider lets us choose no region."
- Status: "Core: every call runs on it."

**L**

- Does: "RUNS THE CALL. Since [DATE] calls are run by our own program, which answers, listens,
  thinks, speaks and records with services on our own accounts: a speech company turns what the
  caller says into text, a language-model provider answers, and a speech company speaks (the
  text-to-speech row). The program runs on [a cloud service made for such programs, in its Mumbai
  region / our own server, described in the hosting row]."
- Receives: "The speech company receives the caller's live audio. The language-model provider
  receives the words of the conversation and the agent's instructions, with the passages of your
  knowledge the agent looked up. The cloud service runs the program and holds the call in its
  memory while it lasts. The program writes nothing said on a call to its logs. The recording is
  made by our program and goes straight to our own storage."
- Location: "The program: India (Mumbai). The speech company is Indian and its published policy
  allows processing outside India (section 3.4). The language model's provider lets us choose no
  region. So the call's sound and words should be assumed to leave India while the call lasts."
- Status: "Core: every call runs on it."

### Row `text-to-speech` (B and L)

- Does: "Turns what an agent says into speech. The cheaper voice quality is spoken by the same
  speech company that hears the caller. The dearer one is spoken by a separate voice company. Both
  are on our own accounts."
- Receives: "The words the agent speaks, as text, which can include something the caller said when
  the agent repeats it back." Keep the existing sentences on the voice clone.
- Location: "The cheaper quality: an Indian company whose policy allows processing outside India
  (section 3.4). The dearer quality: not verified." Keep the existing quotation.
- Status: "Core for the cheaper quality. Enabled for the dearer one, for each agent you put on it."

### Row `post-call-extraction`

Replace "It no longer hears calls or produces the voice your caller hears." with: "It also hears
every call and speaks the cheaper voice quality (the rows above)."

### Row `language-models`

Replace the first sentence with: "The model that answers callers runs on our own account with the
third provider in this row, which is also the first to answer the in-app assistant."

### Section 3.1

**B**: "Every call is processed in the United States. The platform that runs it says that calls
using our own speech and language accounts run on its servers there, and all of ours do. We copy
the recording into our own storage."

**L**: "Our program runs in India. The speech company that hears the caller and the provider whose
model answers may process outside India, so the sound and the words of a call should not be assumed
to stay in India while it lasts. The recording goes from our program to our own storage."

Delete the paragraph about the platform used until 2 October 2026. **In B it is the same company**,
and the sentence "That platform is no longer used and has left this list" would be false.

### Section 3.4 — `SARVAM`

Add: "Since [DATE] this company receives much more than it did. It hears every caller, live, and
reads the words of every agent on the cheaper voice quality. Its terms permit it to train on what it
receives, on every plan it sells, unless a signed order form says otherwise. [We have not signed
one. / We signed one on DATE, under which it does not.] We cannot mask a live voice."

### Section 3.7

**B** — title: "The platform the call runs on, and what we have not established about it".
"Its published documentation says that it stores the recording, the transcript and the collected
details in each call's record, encrypted, and keeps our keys encrypted. It does not say for how
long it keeps a call, or whether it trains on them, and its interface gives us no way to delete one
call. [We asked; its answer of DATE is …] Until a data processing agreement is signed, we represent
nothing beyond what it publishes. A request to erase a person is passed to its support, and we
record it as done only when they confirm it in writing."

**L** — title: "Our own call program, and the companies it calls". "No company runs your calls for
us. The companies that receive something from a call are the phone carrier, the speech company, the
language-model provider, the dearer voice quality's company where an agent uses it, [and the cloud
service the program runs on]. No recording or transcript is left with any of them by us: the
recording goes to our own storage and the transcript to our own database. The speech company's own
retention is in section 3.4."

---

## 2. Privacy Policy

### Section 6, the paragraph that begins "Calls run on a hosted voice platform"

**B**: "Calls run on a hosted voice platform that conducts them with speech and language services on
our own accounts. An Indian speech company turns what you say into text and speaks for agents on
the cheaper voice quality. Its terms permit it to train on what it receives [unless a signed order
form says otherwise; we have not signed one]. The model that answers you is run on our paid account
with a language-model provider, whose terms for paid accounts say it does not use what is sent to
improve its products. We have not found a published position from the platform itself on training."

**L**: the same, with the first sentence: "Calls are run by our own program, which uses speech and
language services on our own accounts." Delete the last sentence.

### Section 8, "The call itself"

**B**: "Calls are processed in the United States: the platform that runs them documents that calls
using our own speech and language accounts run on its servers there. It records the call and we copy
the recording into our own storage. Our own copies are the system of record."

**L**: "Our own program runs the call in India. Your voice goes to an Indian speech company whose
policy allows processing outside India, and the words go to a language-model provider that lets us
choose no region, so they should not be assumed to stay in India while the call is happening. We
record the call into our own storage."

In the entry on the first reading of the transcript, change "Voice synthesis … is not done by that
provider for any agent" to "That provider also hears the call and speaks the cheaper voice quality."

### Section 9, the paragraph on the platform's own copy

**B**: "The voice platform also keeps the recording and transcript in its own record of the call. It
publishes no period for this and gives us no way to delete one call ourselves, so we ask it in
writing [every MONTH / when a person asks to be erased]."

**L**: delete. Nothing keeps a copy of the call but us.

### Section 10, incoming callbacks

**B**: "Incoming callbacks from the voice platform are accepted only from its published addresses and
with a secret only it was given, and every result is read back from the platform before it is used."

**L**: "The phone carrier's callbacks are accepted only with a secret only it was given. Each call our
program takes carries a signed ticket for that one call."

---

## 3. Data Processing Addendum

- **Clause 2, the voice paragraph.** "The cheaper is spoken by the hosted voice platform that runs
  the call" becomes "The cheaper is spoken by the same Indian company that hears the caller and
  reads the transcript, under the terms described above". Delete "and providers it has not named to
  us voice by voice".
- **Clause 2, the Sarvam paragraph.** Add "and, since [DATE], the caller's live audio and the words of
  agents on the cheaper voice quality" to what it receives.
- **Clause 2, the platform paragraph.** **B**: "The hosted voice platform that runs every call
  publishes no position on training that we have found, and no data-processing agreement with it is
  in place. We promise nothing on its behalf." **L**: delete.
- **Clause 5, the exceptions.** **B**: the first exception becomes "the hosted voice platform that
  runs every call, with which no data-processing agreement is in place". **L**: it becomes "the phone
  carrier [and the cloud service our call program runs on], with which none is in place yet". Add
  Sarvam in both, until its order form is signed. Delete each one on the day it stops being true.
- **Clause 8, the material facts.** Use the section 3.1 text above for the first one.
- **Schedule, incoming callbacks.** As Privacy section 10.

## 4. What does not change

The AI and recording notices, the truthful answers, the do-not-call rules, the 90-day recording
floor, every retention period of ours, and the in-app assistant's consent and masking rules.
