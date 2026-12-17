import { IndustryTabs } from "@/components/marketing/industryTabs";
import { Reveal } from "@/components/marketing/motion";
import { Band, Chapter, HOME } from "./band";
import { VoicePickerMock } from "./mockups/featureMockups";
import { MockStage } from "./mockups/stage";
import { founderLine } from "@/lib/founderLines";

/**
 * CHAPTER 4 — your language, your trade. BANDS 07 AND 08, ON THE ONE GROUND THEY SHARE.
 *
 * These were the furthest-apart bands on the old page (verticals at 07, Telugu at 08, with
 * a rule and a colour flip between them) and they are the same argument: *this is built for
 * YOUR context, not for a generic buyer*. A clinic in Guntur is being asked to believe two
 * things — that the agent will speak to their callers in Telugu, and that it will ask the
 * questions a clinic actually asks — and those two beliefs reinforce each other.
 *
 * ## Why this chapter is the one with a tinted ground
 *
 * Telugu-first is the positioning, and on the old page it was the least visible band on the
 * page: an unremarkable two-column at band 08, indistinguishable from "Before and after" at
 * 04. The brand tint is the cheapest way to say "this is the part that is ours" without
 * inventing a claim, and it is the only brand-coloured ground on the page apart from the
 * dark chapter, so it cannot become another alternating stripe.
 *
 * ## What is deliberately NOT said here
 *
 * No score for how well any language is understood. D-36 records Telugu extraction quality
 * as UNMEASURED until task #87 scores it, and `TESTED_SCENARIOS` publishes the LIST of test
 * calls with no rating of any kind. The paragraph that says so is kept verbatim.
 *
 * The vertical field lists are read from `calevate_shared/verticals.json`'s fields by
 * `industryTabs.tsx`, and `publicLanding.test.tsx` matches the rendered chips against the
 * seed's own labels — so a page advertising a column the product stopped shipping fails
 * rather than ships.
 */

/** The same question, in the three languages the product offers. */
const SAME_QUESTION: readonly { lang: string; label: string; text: string }[] = [
  { lang: "te", label: founderLine("marketing.language_and_trade.0"), text: founderLine("marketing.language_and_trade.1") },
  { lang: "hi", label: founderLine("marketing.language_and_trade.2"), text: founderLine("marketing.language_and_trade.3") },
  { lang: "en", label: "English", text: "Is the doctor available tomorrow?" },
];

export function LanguageAndTrade() {
  return (
    <Chapter tone="raised">
      <Band
        id="languages"
        eyebrow="Telugu-first"
        weight="standard"
        title="Your customers shouldn’t have to change language to reach you"
      >
        <div className={`${HOME.contentGap} grid gap-10 lg:grid-cols-2 lg:items-start lg:gap-16`}>
          <Reveal>
            <p className={`max-w-xl text-pretty text-ink-muted ${HOME.body}`}>
              Your callers do not switch to English for your convenience. A new agent is a
              Telugu agent until somebody changes it — that is the default setting,
              not a suggestion in a guide — and the opening line, the script and the answers
              all move with the language it speaks.
            </p>
            {/* `-muted`, not `-faint`: `--text-faint` is held to 4.5:1 on `--surface` and
                `--app` only, and measures 4.43:1 on this chapter's brand tint. */}
            <p className={`mt-6 max-w-xl text-ink-muted ${HOME.bodySm}`}>
              Three languages are offered, and only three, because those are the ones we
              are willing to put a client’s callers in front of. We publish no score for
              how well it understands any of them: a number we cannot show you the working
              for is worth nothing.
            </p>
            <MockStage className="mt-10 max-w-md">
              <VoicePickerMock />
            </MockStage>
          </Reveal>
          <Reveal delay={0.06} as="section" className={`${HOME.panel} shadow-raised`}>
            <h3 className={`${HOME.itemTitle} font-semibold text-balance text-ink`}>
              The same question, asked three ways
            </h3>
            <p className={`mt-2 text-ink-muted ${HOME.bodySm}`}>
              Your agent can answer all three on the same number.
            </p>
            <ul className="mt-7 space-y-3">
              {SAME_QUESTION.map(({ lang, label, text }, index) => (
                <li
                  key={lang}
                  className={`flex flex-col gap-1.5 rounded-xl border px-5 py-4 ${
                    index === 0 ? "border-brand/30 bg-brand-soft/50 dark:bg-brand-strong/20" : "border-line bg-app/60"
                  }`}
                >
                  <span className="text-sm font-medium text-ink-muted">
                    {label}
                  </span>
                  <span lang={lang} className="text-xl text-ink sm:text-2xl">
                    {text}
                  </span>
                </li>
              ))}
            </ul>
            <p className={`mt-7 border-t border-line pt-5 text-ink-muted ${HOME.bodySm}`}>
              Each of them comes back to you as the same row: who rang, what they wanted,
              and when they can come in.
            </p>
          </Reveal>
        </div>
      </Band>

      <Band
        id="industries"
        eyebrow="Your line of work"
        weight="quiet"
        className={HOME.bandGap}
        title="It asks the questions your trade actually asks"
        lede="A clinic needs to know what hurts and how soon. A property office needs a budget and an area. These are the field lists a new agent starts from — and then you change them, because the columns are yours rather than ours."
      >
        <IndustryTabs />
        <p className={`mt-10 max-w-2xl text-ink-muted ${HOME.bodySm}`}>
          Nothing is locked to a line of work. If yours is not one of these, you write the
          list of things the agent has to find out, and that is the whole setup — the same
          as it is for the four above.
        </p>
      </Band>
    </Chapter>
  );
}
