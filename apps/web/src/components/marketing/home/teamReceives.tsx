import { Reveal } from "@/components/marketing/motion";

import { Band, Chapter, HOME } from "./band";
import { CampaignBoardMock } from "./mockups/featureMockups";
import { LeadsWorkspace } from "./mockups/leadsWorkspace";
import { MockStage } from "./mockups/stage";

/**
 * CHAPTER 5 — THE GREEN ONE. What your team receives, and what that does to their day.
 *
 * ## Why this chapter is the one on the green tint
 *
 * It holds the largest product screen on the page — the leads list and one opened lead —
 * so it keeps its rank by its ground and its heading size. A tint, not the dark fill it once
 * had: the console it shows has no large dark panels, so the page that sells it has none
 * either, and its white panels stand on the tint as they stand on the console's canvas.
 *
 * The second band ("your sales team") is what the first one is FOR: the list is the
 * artefact, the shortlist is what it means. Ranked `anchor` then `quiet`, beside the
 * campaign screen that works the list.
 *
 * ## What is NOT here, and the guard that keeps it out
 *
 * No conversion statistic, no multiple, no "studies show". Every figure this play is
 * normally sold with traces back to a source this repository could not read, so hard rule 11
 * forbids repeating it and `docs/POSITIONING-QUALIFICATION-LAYER.md` names each refused one.
 * `publicLanding.test.tsx` scopes a second, narrower ban to the `#sales` section for exactly
 * the shapes a conversion claim takes.
 *
 * Every card is a shipped surface:
 *  - the first call to every lead: `apps/api/ingest/service.py` (webhook-in → lead →
 *    compliance gate → outbound) and `apps/api/campaigns/service.py`; the form→dial gap is
 *    timed by `apps/api/core/alerting.py:632::record_speed_to_lead`;
 *  - sorted and written down: the extraction schema drives the columns
 *    (`apps/api/crm/columns.py`), the statuses are the fixed enum in
 *    `apps/api/crm/schemas.py:29`, and the hot-lead alert fires off the extracted fields
 *    (`apps/workers/pipeline.py:179`);
 *  - the funnel the owner reads it back on: `apps/api/crm/performance.py:42,46`.
 */

/** The steps' panel: white on the green tint, as every panel stands on its ground. */
const STEPS_PANEL = "rounded-xl border border-line bg-surface";

const QUALIFICATION: readonly { title: string; body: string }[] = [
  {
    title: "The list gets its first calls, in order",
    body:
      "Every number on it that may be called, in the order it came in. A fresh web " +
      "enquiry becomes a call without waiting for someone to notice it, and the gap " +
      "between the form and the dial is timed on every one.",
  },
  {
    title: "They come back sorted, not just recorded",
    body:
      "Each one lands as a row, marked contacted, interested or hot. A hot lead alerts " +
      "you while they are still thinking about it.",
  },
  {
    title: "Your people open the day on a shortlist",
    body:
      "Your team talks to people who already said yes. Nobody spends the morning " +
      "finding out who didn’t.",
  },
];

export function TeamReceives() {
  return (
    <Chapter tone="brand">
      <Band
        id="leads"
        eyebrow="What your team receives"
        weight="anchor"
        title="Stop replaying calls to find out who is serious"
        lede="This is what your employee opens tomorrow morning instead of a list of numbers nobody can explain."
      >
        <LeadsWorkspace />
      </Band>

      <Band
        id="sales"
        eyebrow="Your sales team"
        weight="quiet"
        className={HOME.bandGap}
        title="Your salespeople should be closing, not finding out who is interested"
        lede="WHYB Voice is not your salesperson. It is the layer that makes your salesperson more productive: it takes the first call to every enquiry and every name on your list, works out who is worth a conversation, and hands your people the shortlist."
      >
        {/* The three steps as one panel of rows — a sequence, read as one consequence —
            beside the campaign screen that produces them. */}
        <div className={`${HOME.contentGap} grid gap-6 lg:grid-cols-[1fr_1.05fr] lg:items-center lg:gap-12`}>
          <Reveal as="ul" className={`${STEPS_PANEL} divide-y divide-line`}>
            {QUALIFICATION.map(({ title, body }, index) => (
              <li key={title} className="flex gap-4 p-5 sm:gap-5 sm:p-7">
                <span aria-hidden className="w-6 shrink-0 pt-1 text-sm font-semibold tabular-nums text-brand-strong">
                  {index + 1}
                </span>
                <div>
                  <h3 className={`${HOME.itemTitle} font-semibold text-balance text-ink`}>
                    {title}
                  </h3>
                  <p className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>{body}</p>
                </div>
              </li>
            ))}
          </Reveal>
          <MockStage
            label="Illustration of a running campaign: the contacts on the list, how many calls were answered, how many were not called because they are on the do-not-call list, and a pause control."
          >
            <CampaignBoardMock />
          </MockStage>
        </div>
        <p className={`mt-10 max-w-2xl text-ink-muted ${HOME.bodySm}`}>
          This is not your team replaced. It is the part of their day that was never
          selling. The goal is not to automate your business — it is to automate the parts
          of the phone workflow your team should not be spending their day on.
        </p>
      </Band>
    </Chapter>
  );
}
