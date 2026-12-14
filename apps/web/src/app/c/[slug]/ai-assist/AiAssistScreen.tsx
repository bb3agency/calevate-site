"use client";

import { InfoTip } from "@/components/console/infoTip";
import { Metric, MetricRow } from "@/components/console/metric";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel, PanelSections } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { ProgressBar } from "@/components/interior/progress-bar";
import { ProblemNotice, RestrictionNote, Skeleton, formatCount, formatINR } from "@/components/ui";
import { useAiQuota, type AiQuota } from "@/lib/api/aiQuota";
import { useMe } from "@/lib/api/hooks";
import { useClientSession } from "@/lib/api/session";
import { formatBillingMonth } from "@/lib/billingMonth";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { Row, StateNotice } from "./notices";
import { WhyTip } from "../agreements/_ui/WhyTip";
import { AI_ASSIST_COPY as COPY, aboutMore, overBy, prepJobs, usedOf } from "./copy";

/**
 * AI help: what this month includes, what it has used, and what more costs (D-127 —
 * G-3, G-4, G-5).
 *
 * ## What this screen is for
 *
 * Calevate owns the AI credential and absorbs the cost (G-3), which is invisible until
 * the moment it stops — so this screen exists to make the ceiling visible BEFORE it is
 * reached, and to be the one place a person can agree to spend money on more.
 *
 * ## Two units, and which one is real
 *
 * The ceiling is RUPEES; the assist counts are what an owner can plan around. Nobody can
 * reason about "₹41.70 of ₹100 of language-model inference", and a count alone would be
 * a promise we cannot keep — one long document costs what a hundred short questions do.
 * So both are shown, the count carries the word "about", and the rupee figure is the one
 * every sentence about blocking refers to. Neither number is computed here: the server
 * publishes both, because a browser dividing a rupee amount is hard rule 7 waiting to
 * happen (`lib/api/aiQuota.ts`).
 *
 * ## §52
 *
 * Loading is a skeleton and failure is a refusal, and neither is a number: there is no
 * `?? 0` and no `?? "—"` anywhere below. A failed read leaves the tiles unrendered and a
 * `ProblemNotice` with a retry in their place — an allowance figure invented while the
 * request was in flight is exactly the class of defect that has an owner planning around
 * a ceiling that is not theirs.
 *
 * ## The modal (G-5)
 *
 * Nothing leaves the wallet until a person accepts, so the button opens a dialog that
 * names the exact figure, says what it buys, says plainly that the unused part is not
 * carried over, and says that nothing has been charged YET. "Not now" is a real answer
 * and is the button that gets focus semantics for free by being first in the DOM after
 * the text. The accept button is the only control in this console that debits a wallet.
 *
 * The offer is gated on the SERVER's `extra_available`, never on the browser's reading
 * of three other fields, and it is disabled with the reason beside it when the person
 * lacks `org:manage` — a 403 after the click would be a refusal we could see coming.
 */
export function AiAssistScreen() {
  const session = useClientSession();
  const quota = useAiQuota(session);
  const me = useMe(session);

  /**
   * `GET /v1/billing/ai-quota` requires `billing:read` (billing/ai_quota_routes.py),
   * which `staff` does not hold — spend is an owner's business (SEC-COMP §5). Read off
   * `/v1/me` rather than from a role list this build would have to keep in step with
   * `core/rbac.py`, and NOT through `useWriteAccess`: that refuses every permission to
   * an impersonating operator (D-22), which is right for a control that spends money and
   * wrong for a panel an operator on a support call should be able to see.
   *
   * While `/v1/me` is in flight nothing is refused, so the screen never flashes an
   * explanation it is about to withdraw.
   */
  /*
   * THIS SCREEN, DECLARED TO THE ASSISTANT (`lib/copilot/registry.ts`) — including the
   * one screen that is ABOUT the assistant, which is the screen a person opens when it
   * has just refused them.
   *
   * The whole of it is money and counts. The one act here — buying another block of AI
   * help — spends the client's money behind an explicit charge dialog, so nothing is
   * declared writable and the dialog's own controls are not declared at all.
   */
  useCopilotSurface({
    route: "/c/{slug}/ai-assist",
    title: "AI help",
    realm: "client",
    fields: [],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value:
          me.data !== undefined && !me.data.permissions.includes("billing:read")
            ? "a refusal — this session may not read billing, so the allowance is not shown"
            : quota.data
              ? "the allowance below has loaded"
              : quota.error
                ? "the allowance failed to load"
                : "still loading",
      },
      ...(quota.data
        ? [
            { key: "month", label: "Billing month (IST)", value: quota.data.month },
            { key: "plan_tier", label: "Plan", value: quota.data.plan_tier },
            { key: "quota_state", label: "State of the allowance", value: quota.data.state },
            {
              key: "requests_used",
              label: "AI requests used this month",
              value: String(quota.data.requests_used),
            },
            {
              key: "requests_included",
              label: "AI requests included",
              value: String(quota.data.requests_included),
            },
            {
              key: "requests_remaining",
              label: "AI requests remaining",
              value: String(quota.data.requests_remaining),
            },
            { key: "used_inr", label: "Spent on AI help this month (INR)", value: quota.data.used_inr },
            {
              key: "kb_used_inr",
              label: "Of that, spent preparing what you added for your agents (INR)",
              value: quota.data.kb_used_inr,
            },
            {
              key: "kb_requests_used",
              label: "Files and facts prepared for your agents this month",
              value: String(quota.data.kb_requests_used),
            },
            {
              key: "balance_inr",
              label: "Allowance left, signed — negative means overdrawn (INR)",
              value: quota.data.balance_inr,
            },
            { key: "allowance_inr", label: "Allowance for AI help (INR)", value: quota.data.allowance_inr },
            { key: "remaining_inr", label: "Allowance left", value: formatINR(quota.data.remaining_inr) },
            {
              key: "extra_available",
              label: "May another block be bought?",
              value: quota.data.extra_available
                ? `yes — ${quota.data.extra_block_requests} more requests for ${formatINR(quota.data.extra_block_inr)}`
                : `no — ${quota.data.extra_unavailable_reason ?? "no reason given"}`,
            },
            {
              key: "extra_purchased_inr",
              label: "Extra already bought this month (INR)",
              value: quota.data.extra_purchased_inr ?? "none",
            },
          ]
        : []),
    ],
    apply: noFill,
  });

  const refused = me.data !== undefined && !me.data.permissions.includes("billing:read");
  if (refused) {
    return (
      <Panel>
        <RestrictionNote reason={COPY.refused} />
      </Panel>
    );
  }

  const data = quota.data;

  return (
    <>
      <PageTop
        summaryPending={!data && !quota.error}
        summary={
          data ? (
            <>
              {formatBillingMonth(data.month)}: <b>{formatINR(data.remaining_inr)}</b> left
              {" · "}
              {data.requests_remaining > 0 ? aboutMore(formatCount(data.requests_remaining)) : COPY.noneLeft}
            </>
          ) : undefined
        }
      />
      <PageStack>
        {quota.error && (
          <Panel>
            <ProblemNotice error={quota.error} onRetry={() => void quota.refetch()} />
          </Panel>
        )}

        {/* A skeleton is not a number and a failure is not a zero. */}
        {!data ? (
          quota.error ? null : (
            <Panel>
              <Skeleton rows={5} label={COPY.loading} />
            </Panel>
          )
        ) : (
          <>
            <Panel className="space-y-3 empty:hidden">
            <StateNotice quota={data} session={session} />
          </Panel>

            {/* THE METER. Rupees lead because every figure on this screen shares that unit. The
              bar's length is the server's two estimate counts (included minus remaining, over
              included), on the same reference price as "about N more uses", never a division
              of rupee strings. The raw request count beside those estimates read as a sum that
              did not add up (39 used + 1,019 more is not 1,041). */}
            <PageColumns side={<Billed data={data} />}>
              <Panel>
                <PanelSections>
                  <div className="space-y-3">
                    <div>
                      <h2 className="flex items-center gap-1 text-heading text-ink">
                        {COPY.used}
                        <InfoTip label="AI help">
                          <p>{COPY.usedTip}</p>
                        </InfoTip>
                      </h2>
                      <p className="mt-2 flex flex-wrap items-baseline gap-x-2">
                        <span className="text-figure tabular-nums text-ink">{formatINR(data.used_inr)}</span>
                        <span className="text-body text-ink-muted">
                          {usedOf(formatINR(data.allowance_inr))}
                        </span>
                      </p>
                    </div>
                    {data.requests_included > 0 ? (
                      <ProgressBar
                        value={Math.max(0, data.requests_included - data.requests_remaining)}
                        max={data.requests_included}
                        label={COPY.meterLabel}
                        completeLabel={COPY.meterDone}
                      spent={data.requests_remaining <= 0}
                        /* The figures above already say it in words; the bar's own label row stays
                   for assistive technology (it names the progressbar) but not on screen. */
                        className="[&>div:first-child]:sr-only"
                      />
                    ) : (
                      <p className="text-body text-ink-muted">{COPY.notIncluded}</p>
                    )}
                  </div>
                  <MetricRow>
                    <Metric
                      label={COPY.prepLabel}
                      value={formatINR(data.kb_used_inr)}
                      hint={
                        data.kb_requests_used > 0
                          ? prepJobs(data.kb_requests_used, formatCount(data.kb_requests_used))
                          : COPY.prepNone
                      }
                    />
                    <Metric
                      label={COPY.extraLabel}
                      value={
                        data.extra_purchased_inr === null
                          ? COPY.extraNone
                          : formatINR(data.extra_purchased_inr)
                      }
                      hint={data.extra_purchased_inr === null ? COPY.extraNoneHint : COPY.extraHint}
                    />
                  </MetricRow>
                </PanelSections>
              </Panel>
            </PageColumns>
          </>
        )}
      </PageStack>
    </>
  );
}

/** The month as a bill: what is included, added, used and left. */
function Billed({ data }: { data: AiQuota }) {
  return (
    <Section panel title={COPY.billedTitle}>
      <dl className="space-y-2 text-body">
        <Row label={COPY.rowIncluded} value={formatINR(data.included_inr)} />
        {data.extra_purchased_inr !== null && (
          <Row label={COPY.rowExtra} value={formatINR(data.extra_purchased_inr)} />
        )}
        <Row label={COPY.rowUsed} value={formatINR(data.used_inr)} />
        {/* "of which" (D-608): the knowledge line is a COMPONENT of the amount used,
                  so it must never read as a second charge. */}
        <Row label={COPY.rowPrep} value={formatINR(data.kb_used_inr)} muted />
        <Row label={COPY.rowLeft} value={formatINR(data.remaining_inr)} emphasis />
      </dl>
      <p className="mt-3 text-meta text-ink-muted">{COPY.neverAffected}</p>
      {/* THE OVERDRAFT, IN WORDS, ONLY WHEN IT IS REAL (D-608). Uploading is not
                blocked at the ceiling, so the balance can go negative and `remaining_inr`
                clamps at zero; saying nothing would hide a number this screen knows. It is
                not dressed as a demand, because what happens next is undecided. */}
      {data.balance_inr.trimStart().startsWith("-") && (
        <div className="mt-3 space-y-0.5 text-meta text-ink-muted">
          <p className="font-medium text-ink">{overBy(formatINR(data.balance_inr.replace("-", "")))}</p>
          <p className="flex flex-wrap items-center gap-x-1">
            {COPY.overNothing}
            <WhyTip about="the overdraft" label="Why?" className="-my-2.5 -ml-1.5">
              <p>{COPY.overWhy}</p>
            </WhyTip>
          </p>
        </div>
      )}
    </Section>
  );
}
