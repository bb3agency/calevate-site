# The call loop (`apps/voice-worker`)

What answers and places our calls when `ENGINE=pipecat` (D-1097), the production engine, with
Plivo as the carrier and Bolna as the backup (D-1125). One process takes a phone
carrier's audio stream, hears through Sarvam, answers with our Gemini, speaks through Sarvam
(Clear) or Cartesia (Studio), and tells our API what happened. Running it, deploying it and what its
log lines mean: `runbooks/voice-worker.md`.

**Evidence.** Everything below was run against local doubles of Sarvam, Gemini, Cartesia, both
carriers and our API, which follow the pages under `own-loop-findings/2026-12-02/`. No real
provider, carrier or phone has been used. What only a real account can show is the last section.

## One call

```
carrier --wss--> serve.py or bot.py
                  read the carrier's `start` and our claim from the address
                  POST /v1/worker/voice/open        -> VoiceSession, or a refusal: close
                  talk
                  PUT the audio to the signed address
                  POST /v1/worker/voice/{ref}/end   -> one CallReport
```

The process holds one standing secret, `WORKER_API_TOKEN`. The prompt, the voice, the provider keys,
the tools and the manners of a call arrive in `VoiceSession` when it connects
(`whyb_shared/voice_session.py`) and leave with it, so a change in the console reaches the next
call. It holds no carrier credential: closing the stream ends the call on both carriers.

```
carrier in -> hearing -> Ear -> caller's turns -> Turns -> model -> SpokenGuard -> voice
           -> carrier out -> Mouth -> agent's turns
```

| File | Holds |
|---|---|
| `serve.py`, `bot.py` | Our own server (many calls, a cap, a drain); Pipecat Cloud's entry point (one call) |
| `voice_worker/call.py` | One call from its socket to its report; the pipeline |
| `voice_worker/carrier.py` | The two carriers' first message, our claim, the framing |
| `voice_worker/api_client.py` | Our API: open, report, hand-over, tools, the recording |
| `voice_worker/providers.py` | Sarvam, Gemini and Cartesia, and where Pipecat's own services are overridden |
| `voice_worker/gemini_turns.py` | A request to Gemini in the shape Google takes, and the second one beside a slow answer |
| `voice_worker/shapes.py` | Asks the real model whether it takes every request a call can make |
| `voice_worker/stages.py` | The three points where a call is watched |
| `voice_worker/turn_taking.py` | Has the caller finished, are they only listening, is it the agent's own voice |
| `voice_worker/manners.py` | When it opens, waits, asks, recovers and hangs up: one clock |
| `voice_worker/ledger.py` | What was really said, heard and spent |
| `voice_worker/guard.py` | What the model wrote, made fit to be said |
| `voice_worker/wording.py` | Figures, names, everyday words and stray marks, before the voice |
| `voice_worker/opening.py` | When each step before the first word happened, and the opening made ahead |
| `voice_worker/letters.py` | Which of the agent's languages a line is in |
| `voice_worker/ambience.py` | The office sound, made from noise when the process starts |
| `voice_worker/tools.py` | The business's tools, hang up, recorded message, hand-over |
| `voice_worker/recorder.py` | Both sides of the call on disk, then one stereo file |
| `voice_worker/lines.py` | The few sentences the loop says itself: the ones our API sends with the call, else the ones in the image (below, "What it says itself") |

It is a project of its own with its own `uv.lock`, not a member of the root workspace: Pipecat holds
protobuf and numpy to ranges the API does not share. From `apps/voice-worker`:

```
uv sync
uv run pytest -q          # whole calls in real time, about six minutes
uv run mypy
```

Those tests run the loop alone. `python scripts/walk_own_loop.py`, from the repository's root, makes
whole calls through every process of ours at once; `runbooks/voice-worker.md`, "Walk whole calls
before a release", says what it covers.

## How it behaves

- **When a turn ends.** Sarvam hears the pause (`saaras:v4`, its own detector, `stream_type=fast`).
  What its words mean for the turn depends on the agent's turn detection
  (`turn_taking.FinishedTurn`): on Silence the pause ends it; on Ear, the default, a sentence that
  ends on "and" or "my", and a mobile number with digits missing, are waited for; on Silence + check
  the agent's own model is also asked, with one second to answer. No local detector runs. Pipecat
  carries one (Smart Turn v3.2, 8.7 MB, BSD-2, in the package already), and it knows Hindi, Marathi
  and Bengali and neither Telugu, Tamil, Kannada nor Malayalam
  (`own-loop-findings/2026-12-03/pipecat/smart-turn-README.md`), so the words decide.
- **The answer is begun early.** As the pause is heard, the model is asked about the words so far.
  Sarvam's last words for it come most of a second later, and the answer is held until they do: the
  same words, and it is spoken at once; other words, or a caller who goes on, and it is thrown away
  unsaid. With `own_loop_ask_after_quiet_ms` (0, off) it is begun sooner still: once the line itself
  has been that quiet, against the loudest of what was just said, and again when the recogniser's
  words change after that. A tool is never run early. What is thrown away is charged and is in the call's cost
  (`call_early_answers` turns it off).
- **Talking over the agent.** `interrupt_words` of them stop it; a sound with no words never does.
  Nor do a listener's words, however many ("haan ji, haan ji, okay"), or the agent's own voice
  coming back down the line. "Wait" and "ఆగండి" stop it at once. What did not stop it stays in the
  transcript, except an echo, which nobody said. A short answer spoken over the agent's last two
  seconds is answered once it stops: "yes" over the end of a question is the answer.
- **Noise.** A fan or a road can keep Sarvam hearing speech after the caller has finished. With no
  new word for two seconds they are taken to have (`own_loop_noise_wait_ms`).
- **The words it listens for** are lists by language in `call_words.json` (`turn_taking.*`), edited
  on Ops > How agents speak and sent with each call, so an edit reaches the next one.
- **The language it hears in.** The recogniser is told the agent's main language, also when English
  is spoken beside it. Only with another Indian language does it find each turn's own, because Sarvam
  takes one language or `auto` and never a list. A turn it then takes for a language the agent does
  not speak is sent once more to Sarvam's plain request, told the language the call is in
  (`providers.Hearing`): at most 1.5 seconds, on those turns alone, and if that fails the first
  words stand. It is given no key terms (D-948).
- **The language it speaks in.** A reply in the letters of another of the agent's languages is
  spoken as that language, from its first sentence, and so are the loop's own lines and its fillers.
  English is the exception: a first sentence in English changes the language only when the reply
  before it was in nothing else, or the caller's last words were (`letters.ReplyLanguage`).
- **Figures.** The model is told to write them in words, and copies digits out of the business's
  facts all the same. Before the voice sees them, rupee amounts, lakhs and crores, percent, simple
  ranges and units are written out in English words where the language says amounts that way
  (Telugu, English), and phone numbers and codes are said digit by digit in every language
  (`whyb_shared/spoken_numbers.py`). Dates, clock times and whatever could be something else are left
  for the voice to read.
- **Names.** Every reply says a name as the agent's own script teaches it, else as the business
  teaches all its agents (What your agents know, Company training), whatever the model wrote
  (`VoiceSession.said_names`). The business's and the agent's names are changed by no other rule.
- **Everyday words.** A textbook word is swapped in speech only when its entry is marked "Swap it as
  the agent speaks" on Ops > How agents speak. The rest guide the writers.
- **The voice's lead-in.** The silence a voice begins with is cut to 30 ms.
- **The opening is made ahead.** When an agent is saved, its opening is made as sound in its own
  voice and kept on its record (`apps/api/engine/opening_sound.py`); the session carries it and it
  is played as the pipeline starts, whatever the voice's socket is doing. It is kept under a digest
  of the exact words and every voice setting, so any change leaves nothing to play, and the loop
  checks the words, the language and the length again (`voice_worker/opening.py`). Spoken live
  instead, with no gap: an opening with a value of the call in it (a name), a stopped agent's, a
  Gnani voice's, and one not made yet, which the call asks for. In the transcript, the recording
  and an interruption it is a line like any other; its characters are charged once, when it is
  made, and to no call. `own_loop_opening_ahead` turns it off.
- **No socket holds the first word back.** The hearing and the voices open theirs beside the
  pipeline (`providers._OwnSocket`); what is said meanwhile is kept and heard, and a live opening
  waits for its own voice alone.
- **The opening** is said word for word. Our API writes out its figures and the business's names, and
  touches no sentence that says a notice. Until it has begun to sound, nothing the caller says takes
  its place, because the notices are in it. After that it can be interrupted like any other line.
- **What was heard is what is remembered.** A reply cut off is trimmed to the sound that had played,
  in whole words, in the conversation the model sees and in the report. Where in the sentence the
  sound had got to is an ESTIMATE from its length.
- **Goodbye.** `end_call` closes the line 1.5 seconds after the goodbye
  (`own_loop_goodbye_wait_ms`), unless the caller speaks.
- **A question nobody answered** is asked once more after `reask_after_ms`, in other words, by the
  model. The quiet is counted from the first time of asking. An opening's question counts also when
  the recording notice follows it.
- **The waiting line of a business's own action** is in the transcript and not in the conversation,
  as a filler is: after the action's answer the model reads it as a reply already begun.
- **A wait** is covered by one of the client's filler lines after `filler_after_ms`, and by another
  `filler_repeat_ms` after the first. It is one wait however many steps the answer takes: a tool that
  starts or ends does not begin it again. An answer that is being looked up takes the model twice, so
  it is covered sooner, `own_loop_lookup_filler_ms` (2,200) after the caller's last sound: half a
  second past an ordinary reply, which never has a line this early.
- **Something done while the caller talked** (a booking, a message sent) is told at the next quiet
  moment, unless a reply asked for since then has told it. What a search found is not: they have gone
  on from that question.
- **Background sound** runs under the whole call when the client chose one. Only the agent's own
  sound counts as speech, and the recording holds both.
- **Silence.** The nudge comes after `nudge_after_s` of quiet, up to `nudge_count` times; the line
  closes after `end_after_silence_s` without the caller's words, and never within four seconds of a
  nudge (`own_loop_nudge_answer_ms`).
- **Limit.** Half a minute (`own_loop_wrap_up_seconds`) before `max_call_seconds` the model is told
  to finish. Six seconds before it, the agent says it must stop, so the call ends inside the carrier's own limit.
- **Recorded message.** On a call we place, the model may end it when it hears one
  (`leave_on_voicemail`). It is told by what the voice says, not by a word list.

## Mistakes it stops

`whyb_shared/speech_stops.py` reads each sentence before the voice has it, with the checks that
count the same mistakes after a call (`whyb_shared/turn_checks.py`, D-1139). Its `HANDLING` table
names every kind and what is done about it:

- **Not said**: a line, greeting or goodbye the caller has heard, the same reaction a third time, a
  second "anything else?", a direction in brackets, the agent's own answer to its question, "is it
  done?" in the turn that gives the step, and the next step while this one is being done. What was
  not said is not in the model's history either, so a step held back is given on a later turn.
- **Always said**: a figure the caller has not heard, what a tool found, an answer about being an AI
  or being recorded, and a repeat the caller asked for or did not hear.
- **Asked again, at most once a turn**: when nothing else is left, the model is sent the same
  request with the reason at its end. It is sent as soon as the first sentence is held, so the
  caller waits for the difference; a sayable sentence later in the first answer is said instead. A
  thinking line covers the wait after `own_loop_ask_again_filler_ms` (700), once a turn and never
  the line said last; after `own_loop_ask_again_limit_ms` (2,000) the original line is said.
- **Told to the model for that turn**: which step of the script is open and what it waits for, and
  what code cannot put right. One line of at most 320 characters after the conversation, where it
  leaves the cached part of the request as it was, and kept nowhere.

Off, with the four switches on Platform configuration (`own_loop_stop_repeats`, `_steps`, `_wording`,
`_guesses`), a sentence is said as the model wrote it. `own_loop_ask_again` stops the second request
alone.

The founder's edits on Ops > How agents speak come with each call
(`VoiceSession.speech_swaps`, `edited_words`); the image holds only the files they ship in.

## What it says itself

Four lines: it asks for a lost turn again, says the call cannot go on, says the time is up, and
declines to read its instructions out. The shipped ones are in
`packages/shared/src/whyb_shared/voice_lines.json`. The founder writes over any of them, one
language at a time, on **Ops > How agents speak**, which says which lines still need his words and what
callers hear until then: a machine's draft (Telugu, Hindi), or the English line in a language with
none. The lines of every language the agent speaks are sent in `VoiceSession.own_lines` when a
call opens, and a line is said in the language the agent is speaking then, so the next call says it
without a deploy. The file in the image is said only for a line the API did not send. The same screen holds
the agents' own fixed lines, which every engine says: the hand-over and the questions to a quiet caller.

## Where a reply's time goes

Whole calls against the doubles on 3 Dec 2026, six turns each, medians in milliseconds from the
caller's last sound. The doubles take what the providers are said to: 0.8 s from Sarvam's pause to
its final words (1.31 s from the end of speech with 0.5 s of pause,
`own-loop-findings/2026-12-02/sarvam/pipecat-production-guide.md`, section 12), and 1 s to Gemini's
first word (REPORTED: measured on calls of the engine D-1124 retired, not on our loop).
The voice answers at once, because neither voice's page gives a figure.

| Step | One after the other | Begun early |
|---|---|---|
| The pause that ends the turn (`silence_ms`) | 250 | 250 |
| The model is asked | 1052 | 251 |
| Sarvam's final words, and the turn is over | 1052 | 1052 |
| The model's first word | 2063 | 1259 |
| The first sentence goes to the voice | 2365 | 1562 |
| **The caller hears the answer** | **2374** | **1567** |

**These figures start a little late.** The recogniser sends no time with its word that the caller
stopped, so the loop takes that word's arrival less the quiet it waits for. How long the word took to
come is in no figure of ours and cannot be read from the call; the delay measure knows when its own
caller stopped and prints it ("loop's caller stop less the real one").

On 19 Dec 2026, 12 calls each against doubles told to take 250 ms for our API, 150 for the hearing's
and Cartesia's sockets, 300 for the spare voice's and 180 to a voice's first sound (a busy laptop, so
read them as about right):

| Median, ms | Before D-1145 | After |
|---|---|---|
| The phone's stream to the first word, opening spoken live | 1005 | 768 and 835 (two runs) |
| The same, opening made ahead | | 457 |
| The answer, from the caller's last sound (model 1 s) | 1492 | 1500 |
| The answer with `own_loop_ask_after_quiet_ms` at 120 | | 1318 |

What is left is the model and the voice. What is ours in it is under 20 ms. The first sentence takes
as long as the model takes to write it, so a short first sentence is the cheapest way to a quicker
answer, and both voices' pages advise against cutting one in half. Sarvam speaks nothing until it
has 30 characters: a first sentence shorter than that waits for the next one.

## When something fails

| What fails | What the caller hears |
|---|---|
| Gemini is slow | Nothing, most times: the same question is asked again beside the first after 1.2 seconds and whichever speaks first is said ("A second request", below). Else the filler line |
| Gemini errors or answers nothing | A second try at once, of another model where one is chosen; then "could you say it again?"; twice in a row, an apology and the end |
| Sarvam's hearing drops | Nothing: it reopens, and up to 8 seconds spoken meanwhile are heard |
| Hearing cannot be reached | An apology and the end |
| The voice drops or makes no sound | The sentence again, on a new socket |
| The voice cannot be reached | An apology over plain HTTP in the same voice, else a stand-in Sarvam voice, then the end |
| Gnani refuses, errors or makes no sound in 1.2 seconds | The same sentence in a Sarvam voice of the same gender, which speaks for the rest of the call ("A Gnani voice", below) |
| Gnani drops part-way through a sentence | The rest of the sentence in that Sarvam voice, from about a word before it broke |
| Our Gnani account has no connection free | Sarvam's voice from the first word |
| Both voices fail | As "The voice cannot be reached" |
| A tool fails or takes over 8.5 seconds | The agent says it did not work; it is told never to say it was done |
| The caller speaks while a tool runs | An "okay" changes nothing. Anything more is answered, and the tool still finishes and the model learns what came of it |
| Our API is down when a call connects | Up to 8 seconds of quiet while it is asked again, then the line closes; the call is kept as one we missed |
| Our API is down or busy during a hand-over | Asked again for up to 9 seconds after the first try; then the agent says nobody could be reached |
| Our API is down when it ends | The report is tried for about five minutes |
| The disk is full | Nothing: the call goes on without its recording, and an alarm says so |
| The process is stopped | Calls finish, for `DRAIN_SECONDS`. Then Plivo's are left to the next process between two sentences, as if it had died; Exotel's get a goodbye. Their reports are waited for as long as each is tried, so one still being tried while our API restarts is not lost |
| The process dies, or the line to it breaks | On Plivo, about five seconds of quiet, then the agent says sorry and goes on (below). On Exotel, and when that cannot work, the business's own phone rings if it gave one; otherwise one sentence, or the end |
| The process is down, or has no room, when somebody rings | Their own business's phone rings, if it gave one for callers its agent cannot take. Otherwise a busy line; or, when only the stream failed, one sentence and the end. The call is kept as missed, and nothing is charged |
| The business already has its share of the places | The same, for that caller |
| The process is down when we would place a call | Nobody is rung; the person is tried again once it answers |
| Our own code cannot begin a call | Silence, then their business's phone if it gave one, else one sentence. Not a second stream, which would fail alike; `voice_call_broke` names what broke. The client pays nothing for a call that ended in a fault before the agent spoke (D-1144) |
| The process hangs | A thread ends it after half a minute, and the row above applies |

### A second request

Most answers begin in about a second and one in ten takes much longer. With no word by
`own_loop_second_request_ms` (1,200; 0 is off) the question is asked again beside the first, and the
other is dropped when one speaks, before anything of it is read: nothing is said twice and no action
runs twice. Off, or with none left, a slow answer is given up after three seconds and asked again.

- **Which model.** `own_loop_second_model`, another Gemini model on the same key, where one is chosen;
  else the same. It is also asked at once when the first fails with a 5xx or a 429, because Google's
  limits are each model's own. Saving it is refused until its price is attested, and a price taken
  away later stops it on the next call. What it answers is metered at its own price
  (`CallReport.second_model`, `CallSpend.second_model_*`).
- **The limit.** At most `own_loop_second_request_share_pct` (25) for each hundred answers, over the
  whole process, and none for half a minute after a 429. On Pipecat Cloud a process is one call.
- **The cost.** Google bills nothing for a request dropped before its first piece, and may bill one
  dropped later up to that piece (aistudio.google.com/docs/billing, read 19 Dec 2026), so what is
  counted of a dropped one is what Google had counted.
- The report says how often it was asked and how often it spoke first (`second_requests`,
  `second_requests_won`).

### What Google refuses

Google checks a whole request before it answers any of it, and one fault in it ends the call: Pipecat
takes a 400 for permanent. So a tool that takes nothing is declared without its empty object
(`gemini_turns.GeminiTurns`), and the agent's words and the tool it then calls go as one turn. The
doubles refuse what Google is known to (`doubles.refused_by_google`, each rule with its source), and
the measure with `--shapes` (`runbooks/voice-worker.md`, "Measure the delay") asks the real model
about every request a call can make.

### A Gnani voice

Gnani speaks some Clear voices (D-1141); Sarvam still hears every caller. The call opens two sockets,
Gnani's and the Sarvam stand-in's, so a sentence moves across with no connection to wait for
(`voice_worker/gnani.py`, `voice_links.py`).

- One change of voice a call at the most. It comes back to Gnani only if the stand-in fails too.
- The wait for a first sound is **Wait for a Gnani voice to start** (`own_loop_first_sound_ms`, 1200 unless
  changed). While earlier words are still being heard, the wait runs to just before they end, so
  nothing is given up that nobody would have noticed.
- Gnani has no way to cancel a sentence, so an interruption drops the socket and opens the next one
  behind it. On the doubles it was open in about 3 ms and first needed some 600 ms later, so no
  spare is kept: a spare would take a second of our 20 connections for every call.
- Once a call is on the stand-in its Gnani socket is closed, which frees the place for another call.
- Our own code adds the same to either voice: on the doubles, 11 to 12 ms from a sentence to its
  first sound for Gnani and 13 to 17 ms for Sarvam (medians of two runs).

`failed_provider` on the report names the first part that failed badly enough for the caller to
notice; a failure that was hidden leaves it empty.

## A caller who comes back

A person a caller is put through to may not pick up. The caller then comes back to the agent, on a new
stream and perhaps on another process: no process keeps anything of a call that has left it.

1. The loop's part ends with `handed_over` and is reported like any other, its recording first.
2. The carrier asks us what the call does next (Plivo: the `action` address of `<Dial>`; Exotel: the
   second Voicebot step of the flow) and is given a stream address again. Busy, failed, timed out and
   not answered come back. A conversation that is over, or a caller who hung up on the ringing, ends.
3. `open` finds the same call and gives out its next part: `part` is 1, `first_words` is empty, and
   `came_back` holds what was said so far and what the model is told. The agent says in its own words
   that nobody is free and offers a call-back or to take a message. The opening and its notices are
   not said twice.
4. A report that is still on its way holds `open` back for up to 3 seconds. Later than that, the agent
   goes on without the earlier words and they are added to the call when they arrive.
5. The last part's recording is put back as one file: the audio so far, silence while the person's
   phone rang, then the rest. When the audio so far cannot be read, what is in the store is left alone.

The API makes one report of the parts (`apps/api/engine/voice_parts.py`), so a call has one row, one
transcript on one clock and one length. The client is charged for the caller's whole time. Our cost is
the agent's minutes for the parts together, and the line alone for the rest. The agent's time limit
counts from the first answer, with at least 45 seconds left to agree a call-back. `HAND_OVER_TRIES`
(Platform configuration, 1 unless changed) is how often one caller may be put through. No call-back is
booked on our own account when the caller came back and spoke: what they agreed stands.

## A caller our loop lost

A stream that closes says nothing of why (D-1122). So the loop tells our API before it closes one
itself (`POST …/leaving`), from the moment it decides to end the call. Every caller it has is held in
Redis until then (`apps/api/reliability/held_callers.py`). When a stream has closed, Plivo asks
`voice-runtime` what the call does next:

| Held | What the caller gets |
|---|---|
| No | The call ends |
| Yes, put back fewer times than `own_loop_reconnects` allows (2 unless changed, 0 to 3) | Two seconds of quiet, then a new stream to whichever process has room |
| Yes, and put back that many times already | The business's own phone, else one sentence and the end; `voice_reconnects_used_up` |

A caller who hung up is never asked about: the carrier ends that call. The new stream is the same call:
the next part of it, one row, one lead, one length, one recording, as after a transfer. The agent is told
the line broke, what was said and what each business tool answered (`CameBack.tool_runs`), and says
sorry in one sentence of its own before going on. That comes from the report of the process that had
them, if it is alive, else from what it had sent so far (`POST …/so-far`): sent when either side's turn
ends or a tool answers, and every ten seconds while anything else changes, but never more often than
`max_calls` × 60 / 300 seconds apart on one call (4 s at 20 calls), so the whole process stays inside
half of the 600 requests a minute our API allows the loop's secret. What a process that dies takes with
it is what was said since its last keeping: the caller's unfinished sentence, the end of a reply still
playing, and at most that gap of finished turns. If the agent had not said a word yet, its opening is
said, with the notices in it.

How many times is counted twice: our API counts the breaks it opened again, and the address the phone
company is given counts the streams handed out, so a stream that dies before any process opened it is
counted too and a loop that drops every caller at once cannot keep one going round. The recording is one
file: each part puts the audio before it in front of its own. A part whose process died leaves silence
in its place, since its audio was only on that process's disk; and a part whose line broke while its
process lived uploads its audio a few seconds after the break, so a next part shorter than that may be
joined to the audio before it without it.

The loop cannot tell a caller who hung up from a line that broke. Its report says the stream was `cut_off`,
and such a call is settled when the carrier says it is over, or two minutes later by the sweep.

Exotel's flow can ring a phone after our step and cannot open a stream, so there the business's phone is
rung at once; if nobody answers, the flow's second Voicebot step brings the caller back to the agent.
Time talked on the business's phone is not charged.

A loop from before this says nothing (`OpenSession.announces`), and its calls end with their stream, as
they always did.

## Sound from before there was anybody to hear it

Plivo streams from the moment it connects. Until our API has opened the call, and on Pipecat Cloud until a
copy has started, that sound waits and then arrives all at once. After a wait of more than five seconds
`carrier.LateAudio` leaves out what is more than a second old by Plivo's own stamp, up to the first piece
that is not, and never anything after that: a stall later in the call loses no word. An ordinary call is
open sooner and loses nothing, the "hello?" an opening waits for included. Keys pressed are kept. A clock that is wrong does not make the agent
deaf: sound arriving at the pace of speech is live whatever its stamp says. The report's `stale_audio_ms` is
how much was left out, which is about how long the caller was on the line before anybody heard them.

## The report

- Times are milliseconds from the moment the carrier's stream started, and the recording keeps the
  same clock. A turn's steps count from the caller's last sound, so the silence that ended the turn
  is inside them, as it is for the caller: `asked_ms` (the model), `heard_ms` (the final words),
  `decided_ms` (the turn), `first_token_ms`, `first_sentence_ms` (to the voice), `first_audio_ms`
  (any sound) and `answer_audio_ms` (the answer's). They are on the call's page, on Voice response
  time and in Reply speed by language; the healer reads the slow replies and the long silences made
  of them (`apps/api/engine/pipecat.py`, `report_quality` and `report_timeline`).
- `spoken_characters` is every character sent to a voice, the spaces between sentences, fillers and
  words nobody heard included, because that is what is billed. `heard_seconds` is the audio sent to
  Sarvam. `input_tokens` includes `cached_input_tokens`. A model request abandoned before its first
  piece counts nothing, and Google bills nothing for it.
- The recording is 16-bit stereo WAV at 8 kHz, the caller left and the agent right, about 2 MB a
  minute, sent with `Content-Type: audio/wav`. An address signed for another type refuses it.
- `prompt_sha256` is of the text the model service holds, read back from it.
- `speech_stops` counts each kind of mistake stopped, by what was done, and never its words; it is
  kept on `calls.speech_stops`. `second_answers_asked` and `_said` count the second requests, whose
  tokens are in `spend` and `side_spend`.

## Privacy

Logs are one JSON line each and carry ids, counts and codes. A record from Pipecat or a provider's
SDK keeps only its place, its level and the kind of exception: their warnings and errors quote
speech, so no level is safe (`voice_worker/logs.py`). Nothing of a call stays on disk: its audio is
deleted once uploaded, and what a killed process left is deleted when the next one starts.

## How many calls

Measured on 2 Dec 2026 with `scripts/load_voice_worker.py`: one process in a container with a CPU
limit, recording on, every phone talking for the whole minute (nine turns). Every call in every row
was reported, with no provider failure.

| CPU limit | Calls at once | CPU used | Memory | Answer, median | Answer, 95th | Gaps in a minute of sound |
|---|---|---|---|---|---|---|
| 1 | 1 | 0.05 | 119 MB | 590 ms | too few turns | 0.0 |
| 1 | 10 | 0.30 | 137 MB | 587 ms | 597 ms | 0.0 |
| 1 | 20 | 0.47 | 162 MB | 595 ms | 614 ms | 0.0 |
| 1 | 30 | 0.63 | 187 MB | 607 ms | 648 ms | 0.0 |
| 1 | 40 | 0.83 | 211 MB | 633 ms | 953 ms | 5.91 |
| 1 | 50 | 0.91 | 235 MB | 975 ms | 1372 ms | 14.43 |
| 2 | 20 | 0.57 | 161 MB | 589 ms | 904 ms | 0.0 |
| 2 | 30 | 0.58 | 187 MB | 604 ms | 637 ms | 0.0 |
| 2 | 40 | 0.79 | 211 MB | 630 ms | 781 ms | 0.0 |
| 2 | 50 | 0.91 | 237 MB | 745 ms | 984 ms | 2.09 |

"Answer" is the caller's last sound to the agent's first, which includes 250 ms of silence that ends
the turn and about 250 ms the doubles wait on purpose. A gap is sound over 80 ms behind the piece
before it.

**One process carries 30 calls on one CPU with no change the caller could hear; at 40 it starts to
be late, and at 50 it is.** A second CPU barely helps, because Python runs one thread: more calls
means more processes, one to a CPU. 20 is the most to set for one with a CPU to itself, a third below
the measured figure, for what this leaves out: TLS on every socket, a slower server core than the one
measured on, and calls all starting at once. The measuring machine (a 16-thread laptop running Docker) was also
building images and running other work during some rows, so read them as about right and measure
again on the real host before raising the cap:

```
python scripts/load_voice_worker.py --cpus 1 --calls 20,30,40
```

**On a CPU it shares.** The starter server has one, with everything on it. The same measurement on
3 Dec 2026 with the loop and two programs that never rest held to one core, where "share" is Docker's
`cpu_shares`:

| Share | Calls at once | Answer, median | Answer, 95th | Gaps in a minute of sound |
|---|---|---|---|---|
| 1024, the ordinary one | 10 | 608 ms | 703 ms | 0.0 |
| 1024 | 20 | 1414 ms | 1829 ms | 131 |
| 4096 | 10 | 590 ms | 608 ms | 0.0 |
| 4096 | 20 | 626 ms | 849 ms | 0.4 |

So `compose.voice.yml` gives the loop 4096 and 10 calls. The laptop was doing other work: one run at 20
calls with a still larger share broke up as the ordinary one does, so 20 on a shared CPU is not proven.
To repeat it: `--core 2 --neighbours 2 --shares 4096`.

Two stalls found this way are gone (`voice_worker/warm_up.py`, `providers._gemini`): a full garbage
collection held every call for about 110 ms, and building a Gemini client for each call for about 80.
At 20 calls they were 11 gaps in a minute of sound, and are now none.

## A server of its own

A machine that runs the loop and nothing else (D-1140). Setting one up: `runbooks/voice-worker.md`, under
the same heading.

**Measured again on 19 Dec 2026**, with the checks of D-1139 in the loop. Same script and same laptop as
above, fifty seconds a row; the last column is what other work on the laptop was using.

| CPU limit | Calls at once | CPU used | Memory | Answer, median | Answer, 95th | Gaps in a minute of sound | Other work |
|---|---|---|---|---|---|---|---|
| 1 | 10 | 0.31 | 141 MB | 554 ms | 561 ms | 0.0 | 1.1 CPUs |
| 1 | 20 | 0.45 | 163 MB | 555 ms | 568 ms | 0.0 | 1.1 |
| 1 | 25 | 0.54 | 174 MB | 561 ms | 597 ms | 0.0 | 1.1 |
| 1 | 30 | 0.63 | 186 MB | 562 ms | 612 ms | 0.0 | 1.1 |
| 1 | 40 | 0.91 | 208 MB | 620 ms | 816 ms | 7.0 | 1.1 to 2.0 |
| 2 | 30 | 0.61 | 186 MB | 561 ms | 657 ms | 0.0 | 1.1 to 2.0 |
| 4 | 30 | 0.73 | 185 MB | 570 ms | 702 ms | 0.0 | 2.1 to 2.4 |
| Two processes, 1 each | 20 and 20 | 0.67 and 0.65 | 168 and 159 MB | 568 ms | 686 ms | 0.0 | about 5 |
| 1, shared with two programs that never rest, share 4096 | 10 | 0.34 | 134 MB | 565 ms | 595 ms | 0.0 | 1.1 |
| the same | 15 | 0.36 | 150 MB | 565 ms | 603 ms | 0.0 | 1.1 |
| the same | 20 | 0.43 | 162 MB | 572 ms | 620 ms | 0.0 | 1.0 |

- **One process carries 30 calls on one CPU and is late at 40.** A second or a fourth CPU changes nothing
  for it; a second process does, and two carried 40 between them. The checks of D-1139 cost nothing that
  shows: 20 calls used 0.47 of a CPU before them.
- **A call takes about 2.2 MB**, over some 119 MB for the process.
- **A busy laptop ruins it.** With three to seven CPUs of other work, 20 calls were answered
  anywhere from 597 ms to 2,231 ms at the 95th, and at the slow end the sound broke up.
  That is what a crowded host does to a shared processor, and why `voice_server_steal` exists. Rows taken
  then are left out, and so is 40 calls on four CPUs, where the test's own phones failed.
- **A deploy under load**: one caller was held through it while 45 others rang, one a second. All 45 were
  answered, the slowest in 1.6 seconds, and the held call was not cut. That was one call at a time and not
  twenty; the last row stands for the image being built beside twenty.

So **20 calls for each process with a CPU of its own**, a third under what was measured. The set-up starts at
**10** (`VOICE_MAX_CALLS`), because no figure here is from the machine that will be bought.

### What to buy

Prices read on the companies' own pages on 19 Dec 2026. Hostinger's are for 24 months paid at once, then the
renewal price; its page does not mention GST, which `docs/evidence/cost-per-minute-2026-12-19.md` counts as
18% on top. A shorter term costs more and its price was not read.

| Machine | CPUs, memory, disk | First price a month | Renewal a month | Processor |
|---|---|---|---|---|
| Hostinger KVM 1 | 1, 4 GB, 50 GB | ₹599 | ₹999 | shared |
| **Hostinger KVM 2** | 2, 8 GB, 100 GB | **₹799** (₹19,176 at once) | **₹1,199** | shared |
| Hostinger KVM 4 | 4, 16 GB, 200 GB | ₹1,099 (₹26,376 at once) | ₹2,399 | shared |
| Linode Dedicated 4 GB, Mumbai | 2, 4 GB | $36 | $36 | dedicated |
| Linode Dedicated 8 GB, Mumbai | 4, 8 GB | $72 | $72 | dedicated |

**Buy the KVM 2 for launch.** One CPU for the loop and one for nginx, the builds and the second process of a
deploy. KVM 1 has nothing left over for a deploy. KVM 4 buys processors that one process cannot use.
At ₹1,415 a month with GST on renewal it costs less than one Pipecat Cloud copy kept ready ($0.0005 a minute,
about ₹2,052 a month at ₹95), so with a copy kept ready there it is the cheaper at any number of minutes;
against Pipecat Cloud with none kept ready, from about 1,490 minutes a month (₹0.95 each).
The cost record says ₹1,992 and 1,530 minutes for the same dollars, at that day's ₹92.21; ₹95 is the rate we plan with.

**Its risk is the shared processor.** Hostinger says a server is slowed after hours of heavy use, gives no
figure, and calls 1 to 10% taken by others normal. Gates L-2 and L-5 (`docs/OPERATIONS.md`) decide. If either
fails, the Linode Dedicated 4 GB is the same set-up on a processor nobody shares, at about two and a half times
the price.

Sources: hostinger.com/in/vps-hosting; hostinger.com/support, articles 6899741 (limits on use) and 9615642
(processor taken by others); akamai.com/cloud/pricing/cpu; techdocs.akamai.com, "How to choose a data
center". Linode adds tax where it applies. Vultr's page refused to be read, and DigitalOcean's price for Bangalore was not confirmed.

### Moving up

1. **Past 10 calls at once**: run `scripts/load_voice_worker.py` on the machine with no call on it, then set
   `VOICE_MAX_CALLS=20` if 20 and 30 are clean.
2. **Past 20**: start the second service as well ("More calls at once" in the runbook). On two CPUs a deploy
   then shares them with live calls, so deploy when it is quiet, or take four CPUs.
3. **`voice_server_steal` more than once in a week, or answer times that grow with it**: a dedicated processor.
   More shared ones do not help.

### What only the real server shows

What a call costs its processor; how much of it others take at Indian office hours; the way to Plivo,
Sarvam and Google from its data centre; a reboot; and how long a caller waits while Pipecat Cloud stands in.
Gates L-1 to L-5.

## What other code must match

- `POST .../hand-over` has no body. 200 means the carrier is moving the call, or with `close` that it
  will once the loop has closed its stream (Exotel); 409 means nobody can
  take it, and its `say` is what the model is told. It is asked twice if the answer is lost. A stream
  that closes while it is being asked waits for the answer before the report names the end.
- The recording is put at its address before the report is sent, so `recorded` is true only when the
  audio is already there. That address is where the recording stays: the work after a call looks at
  the object in our store (`storage.seen_recording`) and never fetches it as it would a vendor's.
- `end_call`, `voicemail_reached` and `transfer_call_to_team` are the loop's own tools
  (`whyb_shared.voice_session.LINE_TOOLS`). A business's action of the same name reaches the
  model as `our_<name>`, because two functions of one name are refused.
- `GET /v1/worker/voice` answers 200 to the loop's secret and 401 to another. The loop asks every
  minute, or every 5 seconds until it is a yes, and says the answer on `/healthz` as `api`, so a wrong secret raises an alarm before a caller
  meets it.
- `POST .../open` is tried up to five times in 8 seconds, so opening the same call again must return the same session. A 4xx
  is taken as "no such call".
- The claim of a call is `body` on a Plivo address and one short parameter, `c`, on an Exotel one,
  whose parameters may hold 256 characters in all. Exotel gives them back in its first message, and
  the loop reads them there before it looks at the address (`apps/api/reliability/call_claims.py`).
- Each side ignores fields it does not know in what it receives and is strict about what it sends, so
  the loop and the API can be deployed in either order.
- A tool is a POST of the model's values as one JSON object, with the session's headers. Its answer
  must be a JSON object.
- Before every dial our API reads `/healthz` at the public address (one reading serves all dials for
  5 seconds, `apps/api/engine/loop_health.py`). A loop that does not answer, is stopping, holds another
  secret or cannot reach our API: nobody is rung, and the second such dial holds every other until the
  loop answers. A full loop: the contact waits a minute. On Pipecat Cloud its API is asked instead, and a
  loop with no copy ready is started before anybody is rung (`apps/api/engine/loop_wake.py`, D-1146).
- How the loop stands is read every ten seconds (`read_voice_loop`) and kept in Redis, because
  voice-runtime makes no request of its own. A reading older than 30 seconds is not believed and the
  loop is tried. What follows `<Stream>` in our answer to Plivo is our own address: its page says the
  rest of the document runs "only after stream disconnects", so a stream our loop did not take ends
  there too, and not in silence. On Exotel the step after the stream is the flow's Connect step
  (`runbooks/carriers.md`); without it, or without a phone to ring, the call ends.
- One business has at most `own_loop_places_per_business_pct` of the places (70% unless changed), and
  never more than its plan's calls at once. Inside that its callers come before its campaigns, and the
  last places of the whole loop are kept from every campaign.
- `/healthz` tells anybody `status` and `api`. `calls`, `max_calls` and the rest need
  `Authorization: Bearer` with the loop's own secret.
- `calls` on `/healthz`, and the room it leaves, count only calls our API has opened. Anybody can open
  the address, so a socket that has not named a call of ours takes no caller's place.
- On our own server a Plivo stream must also carry Plivo's own signature over its address
  (`X-Plivo-Signature-V3`), which the API checks with the account's token
  (`packages/shared/src/whyb_shared/plivo_signature.py`). Pipecat Cloud's gateway hands the
  bot a socket of its own, so there only our claim is checked.
- A stream whose address carries no claim of ours is looked up at the phone company, for at most 30
  of them a minute.
- Both carriers are told apart by their first message, so `/ws/plivo` and `/ws/exotel` are the same
  door.
- The speaking rules (`spoken_style.json`, `call_words.json`) are the ones in the image. A word the
  founder edits in the console reaches calls through the prompt at once and through this guard at
  the next build.

## What only a real account can show

1. That Plivo and Exotel reach the address, stream as their pages say and end the call when the
   stream closes. Exotel's page gives 60 minutes as the longest stream.
   After a transfer nobody answers: that Plivo does what its `action` address says, and that Exotel
   goes on to the second Voicebot step and sends `DialCallStatus` to `dial_passthru_event_url`. Its
   page names that address and not what it sends, so a call whose word never comes is settled by the
   sweep within about ten minutes instead.
2. Delay. The doubles answer in milliseconds; the target is the caller's last word to the agent's
   first sound, on a Mumbai host, over a phone.
3. How well `saaras:v4` hears Telugu at 8 kHz, and what `silence_ms`, `interrupt_words` and the
   waits should be. How often its partial words at the pause are its final ones, which is what makes
   the early answer worth having: the call's page shows **Model asked** before **Wait before
   decision** when it was. What to listen for: `runbooks/new-engine-go-live.md`, step 5.
4. That the model calls `end_call` and `voicemail_reached` when it should, and only then.
5. How near the estimate of where a cut-off reply stopped is. Compare it with the recording.
6. That Cartesia's API version `2026-03-01`, which Pipecat's socket names, takes a locale such as
   `te-IN` as the current version does. Its page for that version was not read.
7. How often the real model has to be asked again, how long that takes, and whether a line about the
   turn changes what it writes: the replays hold recorded calls, and no model answers them.
8. Pipecat Cloud: the image builds, starts and takes a call here on its own base image; their
   gateway, scaling and deploy have not been used.
