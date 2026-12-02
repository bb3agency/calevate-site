# After-call text the owner reads: map and fixes (2 Dec 2026)

Founder, 2 Dec 2026: "map all such non-user facing content and fix them all". This lane covers
text our code writes about a call and a lead that the business owner reads. The trigger was
a real call page (1 Dec 2026):

- the summary ended `The call stopped before "Dashboard".`, a quoted step name, on a call
  that stopped at step 2 of 7 where Dashboard was the seventh;
- key moments read `Why not using yet captured · Details · Suggested`: our words
  ("captured", "Suggested") and the field label used as it stands;
- `Caller deferred installation steps to later`, a tag the model wrote, shown as written.

Out of scope here: captured-detail VALUES (lane `cq/extraction`) and the call page's "What
went wrong" section (lane `cq/call-page`). Owner screens are English for now (D-1070).

## Map: producer, what the owner sees, verdict

| Producer | Owner-visible string | Verdict |
|---|---|---|
| `apps/workers/step_truth.where_it_got_to` (summary's code-built sentence, also `call_translation`) | `The call stopped before "X"` / `reached "X" and did not reach "Y" or the N after it` / `did not get to "X"` | **Fixed.** Wrong step on calls where only a late step was judged; step names quoted with no number |
| `step_truth.settle` goal reason | `The call did not get as far as X.` / `stopped before X and…` / `does not show that X was done.` | **Fixed.** Step named with its number |
| `crm/service.get_call` / `list_calls` summary (read path) | stored summary with the old sentence | **Fixed.** Rebuilt from the stored step reading on the call page; dropped in the list (no reading loaded) |
| `apps/workers/moments._field_label` (derived and model field markers) | `<Label> captured` | **Fixed.** `Gave their phone type` / `Said why not using yet` / `Said whether …` |
| `crm/service._moments_out` (call page and lead history) | model moment label = model's own words; old `… captured` markers | **Fixed.** A model moment shows its kind's sentence; old markers rewritten on read |
| `calevate_shared.extraction.MOMENT_KINDS` labels | `Detail captured`, `Call back agreed`, `Caller sounded frustrated`, `Strong interest`, `Complaint or objection`, `Price quoted`, `Booking agreed` | **Fixed.** Owner sentences (`Asked to be called back`, `Sounded upset`, `Sounded keen`, …) |
| web `KeyMomentsCard`, `MomentTag`, `LeadTimeline` | `· Suggested`, `(suggested)` in the button name | **Fixed.** Removed |
| web `lib/callMoments.CATEGORY_LABEL` | `Details` (also read aloud and copied as `Details: …`) | **Fixed.** `What they said` |
| web `CapturedDetails` section title | `Captured details` | **Fixed.** `What they told you` (marketing mockups keep their own copy) |
| `crm/service._project_event` status change | `Moved to Interested` with no reason when a call took "Goal reached" back | **Fixed.** Detail `The latest call did not reach the goal.` plus the call link |
| `crm/outcomes` + web `callReview.OUTCOME_WORDS` | `Needs you`, `Call-back booked`, … ; unknown tag sentence-cased | OK |
| `CallVerdict` "For your business:" | the business's own outcome label | OK |
| `next_step` (`calevate_shared.extraction.owner_step`, write and read) | owner's instruction | OK (W-3, 6 Nov) |
| `crm/captured.unclear_fields`, "Not mentioned:" | owner reasons; business labels | OK |
| `CallTalkShare` "Who talked more", `CallQualityCard` client figures | plain | OK (the turn table and signal list are operator-only) |
| `CallStepsCard` "Where the call got to" | `Done` / `Not done` / `Not clear` / `Not needed` with step numbers | OK |
| lead history call rows | `Call <status words>` via `export_words` | OK |
| Times on these screens | `formatIST` | OK |

## What changed in code

- `apps/api/crm/review_words.py` (new): the one place these sentences are written.
  `where_sentence` anchors on the furthest step reached ("The call got as far as step 2 of 7,
  Sign in."); with nothing reached it says the first step was not reached, or only that no
  step was clearly done, never a later step. From the transcript alone it names the step the
  call ended on. `summary_where` repairs stored summaries on read; `field_said` /
  `stored_field_said` give detail moments.
- `apps/workers/step_truth.py`, `apps/workers/moments.py`, `apps/api/crm/service.py`,
  `packages/shared/src/calevate_shared/extraction.py` (`MOMENT_KINDS` labels), web as above.
- No prompt change and no `RULES_VERSION` bump: stored calls are corrected on read.

## Trade-off recorded

A model moment no longer shows the model's own phrasing. Its words stay stored (the read
path still files a mislabelled suggestion by them, `corrected_moment_kind`), but the owner
reads only the kind's sentence. A suggestion filed under a broad kind ("complaint") reads
broadly ("Raised a complaint or doubt"). D-36's "Suggested" provenance marker is no longer
shown; `source` stays on the wire.

## Guard

`tests/after_call_owner_words_test.py` over `tests/fixtures/after_call_owner_words.json`
(the 1 Dec call's shapes, a side step, a finished call, a first-step stop, old stored
markers and model tags): fails on "captured", "suggested", "extraction", "goal_reached",
"hot", a snake_case key, a uuid, or a quote mark in any owner sentence, and on a sentence
that names a later step than the one the call stopped at.
