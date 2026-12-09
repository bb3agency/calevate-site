"use client";

import { Section } from "@/components/console/section";

/**
 * A PHONE NUMBER IN THE BUSINESS'S OWN NAME — three steps, and where this account stands on
 * each (D-693).
 *
 * The server says which step the account is on (`status.step`) and this screen only draws
 * it: verify the business, have the business details approved for phone numbers, then buy.
 * A step the server has not reached yet is shown as waiting, never as something to do, so a
 * client is not sent to a button the purchase gate will refuse.
 *
 * WHITE LABEL: nothing here names the company that hosts the calls, its plans or its price.
 * The account is "your calling account" and the price is ours (`inr_per_month`).
 *
 * The charge sentence after a purchase is worded from `first_period`, the server's record
 * of what the purchase actually did to the account — never from what we expected it to do.
 */

import Link from "next/link";
import { useState, type ReactNode } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { LoadMore } from "@/components/interior/load-more";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  MonoValue,
  NoticeBox,
  PRIMARY_BUTTON,
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatIST,
  formatPhone,
} from "@/components/ui";
import { formatPayableINR } from "@/lib/numberDisplay";
import { useAgents } from "@/lib/api/agents";
import { ApiProblem } from "@/lib/api/client";
import { useWriteAccess } from "@/lib/api/hooks";
import { useInboundLine } from "@/lib/api/inboundLines";
import { codeOf } from "@/lib/authn/problems";
import {
  SEARCH_DIGITS_MAX,
  newRequestKey,
  searchDigits,
  useOwnAvailableNumbers,
  useOwnNumberCities,
  usePurchaseOwnNumber,
  useReleaseOwnNumber,
  useSendOwnBusinessDetails,
  numberStage,
  type FirstPeriod,
  type OwnAvailableNumber,
  type CallingNumbersAtPurchase,
  type OwnNumberDirection,
  type OwnNumbersStatus,
  type PurchasedOwnNumber,
} from "@/lib/api/ownNumbers";
import { useClientRealm } from "@/lib/api/session";
import { resolvePlaceholders } from "@/lib/legal/placeholders";
import { lookup } from "@/lib/lookup";

import { StatusPill } from "@/components/console/statusPill";
import { PutLineLive } from "../inbound/PutLineLive";
import { PurchaseCallingNumberTick } from "./CallingNumberConfirm";
import type { NoticeTone } from "@/components/ui";

/** The refusals this journey can meet, each in the words of what to do next. */
const REFUSALS: Record<string, string> = {
  trial_numbers_unavailable: "Add credit and verify first. Nothing was charged.",
  engine_workspace_not_provisioned: "Still setting up. Try again soon. Nothing charged.",
  kyc_not_verified: "Verify your business first. Nothing was charged.",
  business_details_kyc_not_verified: "Verify your business first.",
  business_details_not_approved: "Business details not approved yet. Nothing charged.",
  number_price_not_attested: "Numbers are not on sale yet. Nothing was charged.",
  number_price_changed: "The price has changed. Nothing was charged.",
  // The server sends this for every refusal of the number itself: it may have been taken,
  // or the business details may still be under check. Nothing tells the two apart.
  engine_number_unavailable: "Taken, or your details are in review. Nothing charged.",
  // Pressing Buy again replays the same request key, so it can never buy a second number.
  engine_number_purchase_unconfirmed: "Not confirmed. Press Buy again. You won't pay twice.",
  engine_number_agent_not_moved: "That agent isn't published. Pick no agent, or publish.",
  number_is_the_last_that_answers: "It is your last number that answers. Get a new one first.",
  number_insufficient_credit: "Not enough credit for the first month. Top up first.",
  // The tick on the purchase listed numbers that are no longer the confirmed ones (D-1116).
  a2p_declaration_numbers_changed: "Your calling numbers changed. Reload. Nothing charged.",
  a2p_declaration_version_stale: "The statement changed. Reload. Nothing charged.",
};

/** A refusal in plain words where we know the code, and the server's own sentence where not. */
export function OwnNumberProblem({ error }: { error: unknown }) {
  if (!error) return null;
  const sentence = error instanceof ApiProblem ? lookup(REFUSALS, error.code) : undefined;
  if (sentence === undefined) return <ProblemNotice error={error} />;
  return (
    <div role="alert">
      <NoticeBox tone="warn">
        <p>{sentence}</p>
      </NoticeBox>
    </div>
  );
}

/**
 * What a purchase did to the account, from `first_period`. Claims a charge only when the
 * server says one happened.
 */
export function firstPeriodSentence(period: FirstPeriod, inrPerMonth: string | null): string {
  const monthly = inrPerMonth === null ? null : `${formatPayableINR(inrPerMonth)} a month`;
  switch (period) {
    case "charged":
      return inrPerMonth === null
        ? "The first month was charged now."
        : `${formatPayableINR(inrPerMonth)} charged now, then monthly.`;
    case "invoiced":
      return `${monthly ?? "The monthly charge"}. First month on your next invoice.`;
    case "trial":
      return `${monthly ?? "The monthly charge"}. Free until your trial ends.`;
    case "replayed":
      return "Your earlier try already bought this number.";
    default:
      return monthly === null ? "" : `${monthly}.`;
  }
}

/**
 * "later" is a step that opens only after the account adds credit: it carries no badge,
 * because nothing in it can be done yet and "Waiting" would read as if we were the ones
 * holding it up.
 */
type StepState = "done" | "now" | "waiting" | "later";

const STEP_BADGE: Record<Exclude<StepState, "later">, { text: string; tone: NoticeTone }> = {
  done: { text: "Done", tone: "ok" },
  now: { text: "Next step", tone: "warn" },
  waiting: { text: "Waiting", tone: "neutral" },
};

function StepRow({
  index,
  title,
  state,
  children,
}: {
  index: number;
  title: string;
  state: StepState;
  children: ReactNode;
}) {
  const badge = state === "later" ? null : STEP_BADGE[state];
  return (
    <li className="py-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className={`text-body font-semibold ${state === "later" ? "text-ink-muted" : "text-ink"}`}>
          {index}. {title}
        </h3>
        {badge && (
          <StatusPill tone={badge.tone}>{badge.text}</StatusPill>
        )}
      </div>
      <div className="mt-2 space-y-2 text-body text-ink-muted">{children}</div>
    </li>
  );
}

const KYC_COPY: Record<string, string> = {
  verified: "Your business is verified.",
  submitted: "Your documents are with our review team.",
  in_review: "Your documents are with our review team.",
  rejected: "Not verified. See what to fix.",
  expired: "Your verification has lapsed. Verify again.",
  not_started: "Needs your certificate and the owner's ID.",
};

/** The business-details application, in the client's words. */
const DETAILS_COPY: Record<string, string> = {
  none: "Not sent yet.",
  draft: "Started, but not sent yet.",
  submitted: "Being checked. Usually a few minutes.",
  accepted: "Approved.",
  rejected: "Not approved.",
  // A suspension is not resubmittable (`RESUBMITTABLE` on the server), so it says to contact us.
  suspended: "Approval withdrawn. Please contact us.",
  expired: "Approval lapsed. Send the details again.",
  unknown: "Status unclear. We keep checking.",
};

/**
 * The same application where our team sends it (`business_details_by: "our_team"`): nothing for the
 * owner to send, and its review takes about a day rather than minutes.
 */
const DETAILS_BY_US_COPY: Record<string, string> = {
  none: "Our team sends them for approval. Nothing for you to do.",
  submitted: "Being checked. Usually within a day.",
  accepted: "Approved.",
  rejected: "Not approved.",
  needs_gst: "Needs your GST registration. Please contact us.",
  unknown: "Status unclear. We keep checking.",
};

/** The business-details sentence, worded for whoever sends them. */
export function detailsSentence(status: OwnNumbersStatus): string {
  const copy = status.business_details_by === "our_team" ? DETAILS_BY_US_COPY : DETAILS_COPY;
  return lookup(copy, status.business_status ?? "none") ?? copy.unknown;
}

/**
 * Before the first payment: say where the account stands, offer the one action that moves
 * it (adding credit), and list the three steps as what comes after, with no step marked
 * next. Work already done (a verified business) is said, so it does not read as lost.
 */
function CreditFirst({ status, stage }: { status: OwnNumbersStatus; stage: "trial" | "needs_credit" }) {
  const { session, href } = useClientRealm();
  const kycDone = status.kyc_status === "verified";
  const kycInReview = status.kyc_status === "submitted" || status.kyc_status === "in_review";
  const lead =
    stage === "trial"
      ? "Trial calls use a shared number. Add credit for yours."
      : status.trial === "ended"
        ? "Your trial has ended. Add credit to get a number."
        : "Add credit to get your own number.";

  return (
    <Section
      title={
        stage === "trial"
          ? "Your own phone number comes after the trial"
          : "Add credit to get your own phone number"
      }
    >
      <div className="space-y-4 p-4">
        <p className="text-body text-ink">{lead}</p>
        <Link
          href={href(`/c/${session.orgSlug}/billing?tab=credits`)}
          className={`${PRIMARY_BUTTON} w-full justify-center sm:w-auto`}
        >
          Add credit
        </Link>

        <div className="border-t border-line pt-4">
          <h3 className="text-body font-semibold text-ink">After you add credit</h3>
          <ol>
            <StepRow index={1} title="Verify your business" state={kycDone ? "done" : "later"}>
              {!kycDone && (
                <p>
                  {kycInReview ? KYC_COPY.submitted : KYC_COPY.not_started}
                </p>
              )}
            </StepRow>
            <StepRow index={2} title="Business details for phone numbers" state="later">
              <p>We send them for approval.</p>
            </StepRow>
            <StepRow index={3} title="Buy a number" state="later">
              <p>
                {status.inr_per_month !== null
                  ? `${formatPayableINR(status.inr_per_month)} a month per number.`
                  : "Pick a number in your business's name."}
              </p>
            </StepRow>
          </ol>
        </div>
      </div>
    </Section>
  );
}

/** The three steps, and the purchase once the server says the account is ready. */
export function OwnNumbersJourney({ status }: { status: OwnNumbersStatus }) {
  const stage = numberStage(status);
  if (stage !== "journey") return <CreditFirst status={status} stage={stage} />;
  return <Journey status={status} />;
}

function Journey({ status }: { status: OwnNumbersStatus }) {
  const { session, href } = useClientRealm();
  const send = useSendOwnBusinessDetails(session);
  const sendFeedback = useActionFeedback(send, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "org:manage", "get a phone number");
  const verifyHref = href(`/c/${session.orgSlug}/verify-business`);

  const kycDone = status.kyc_status === "verified";
  // Documents with the review team: nothing for the owner to do, so no "Next step" badge
  // and no button sending them to a page that says the same.
  const kycWithUs = status.kyc_status === "submitted" || status.kyc_status === "in_review";
  const detailsStatus = status.business_status ?? "none";
  const detailsDone = detailsStatus === "accepted" && status.step !== "business_details";
  const ready = status.step === "ready";

  return (
    <Section title="Get a phone number in your business's name">
      <div className="space-y-4 p-4">
        {status.step === "workspace" && (
          <NoticeBox tone="neutral" title="Your calling account is being set up">
            Nothing to do. This updates by itself.
          </NoticeBox>
        )}

        <ol className="space-y-3">
          <StepRow
            index={1}
            title="Verify your business"
            state={kycDone ? "done" : kycWithUs ? "waiting" : "now"}
          >
            <p>{lookup(KYC_COPY, status.kyc_status) ?? KYC_COPY.not_started}</p>
            {!kycDone && !kycWithUs && (
              <Link href={verifyHref} className={SECONDARY_BUTTON_SM}>
                Verify your business
              </Link>
            )}
          </StepRow>

          <StepRow
            index={2}
            title="Business details for phone numbers"
            state={detailsDone ? "done" : status.step === "business_details" ? "now" : "waiting"}
          >
            {!kycDone ? (
              <p>Starts after step 1.</p>
            ) : (
              <>
                <p>{detailsSentence(status)}</p>
                {status.business_submitted_at && detailsStatus === "submitted" && (
                  <p className={FIELD_HINT}>Sent {formatIST(status.business_submitted_at)}.</p>
                )}
                {status.business_review_note &&
                  (detailsStatus === "rejected" || detailsStatus === "suspended") && (
                    <NoticeBox tone="stop" title="What the review said">
                      <p className="mt-1">{status.business_review_note}</p>
                    </NoticeBox>
                  )}
                {/* Only a rejection is corrected and sent again; a suspension is not
                    (`RESUBMITTABLE` on the server), so its sentence above says to contact us. */}
                {/* The details sent are the verified ones, which Verify your business no
                    longer lets the owner change, so a correction goes through us. */}
                {detailsStatus === "rejected" && (
                  <a
                    className={SECONDARY_BUTTON_SM}
                    href={`mailto:${resolvePlaceholders("{{SUPPORT_EMAIL}}")}?subject=${encodeURIComponent("Correct our business details")}`}
                  >
                    Ask us to correct them
                  </a>
                )}
                {(detailsStatus === "suspended" || detailsStatus === "needs_gst") && (
                  <a
                    className={SECONDARY_BUTTON_SM}
                    href={`mailto:${resolvePlaceholders("{{SUPPORT_EMAIL}}")}?subject=${encodeURIComponent("Our phone number approval was withdrawn")}`}
                  >
                    Contact us
                  </a>
                )}
                {status.can_send_business_details && (
                  <ActionButton
                    variant="primary-sm"
                    status={sendFeedback.status}
                    disabled={!write.allowed}
                    onClick={() => sendFeedback.run()}
                    pendingLabel="Sending…"
                    successLabel="Sent"
                  >
                    {detailsStatus === "none" || detailsStatus === "draft"
                      ? "Send business details"
                      : "Send the details again"}
                  </ActionButton>
                )}
                <OwnNumberProblem error={send.error} />
              </>
            )}
          </StepRow>

          <StepRow index={3} title="Buy a number" state={ready ? "now" : "waiting"}>
            {status.inr_per_month !== null && (
              <p>{formatPayableINR(status.inr_per_month)} a month per number.</p>
            )}
            {status.step === "price" ? (
              <p>Not on sale yet. We will tell you.</p>
            ) : !ready ? (
              <p>Opens after steps 1 and 2.</p>
            ) : null}
          </StepRow>
        </ol>

        <RestrictionNote reason={write.reason} />
        {ready && <BuyOwnNumber canBuy={write.allowed} />}
      </div>
    </Section>
  );
}

const NO_AGENT = "";

/** City, then numbers a page at a time, then a confirmation that names the price. */
function BuyOwnNumber({ canBuy }: { canBuy: boolean }) {
  const { session, href } = useClientRealm();
  const cities = useOwnNumberCities(session, true);
  const agents = useAgents(session);
  const purchase = usePurchaseOwnNumber(session);
  // Refusals render inside the dialog in the words of what to do next.
  const purchaseFeedback = useActionFeedback(purchase, { errorDisplay: "inline" });
  const [city, setCity] = useState("");
  const [pattern, setPattern] = useState("");
  const [search, setSearch] = useState<{ city: string; pattern: string } | null>(null);
  const available = useOwnAvailableNumbers(session, search);

  const [chosen, setChosen] = useState<OwnAvailableNumber | null>(null);
  const [agentId, setAgentId] = useState(NO_AGENT);
  // ONE key per press of Buy, held across that purchase's retries. Changing what is being
  // bought (the agent) is a different request and gets a fresh key.
  const [requestKey, setRequestKey] = useState("");
  const [bought, setBought] = useState<PurchasedOwnNumber | null>(null);
  // A number bought to take calls is answered by a line (D-997); one bought only to call out is not.
  const [boughtTakesCalls, setBoughtTakesCalls] = useState(false);
  // The calling-numbers statement ticked on this purchase (D-1116), or null.
  const [declaring, setDeclaring] = useState<CallingNumbersAtPurchase | null>(null);
  const [boughtDeclaring, setBoughtDeclaring] = useState(false);

  const creditsHref = href(`/c/${session.orgSlug}/billing?tab=credits`);

  function open(offer: OwnAvailableNumber) {
    purchase.reset();
    setDeclaring(null);
    setAgentId(NO_AGENT);
    setRequestKey(newRequestKey());
    setChosen(offer);
  }

  if (cities.isLoading) return <Skeleton rows={2} label="Loading cities" />;
  if (cities.error || !cities.data) {
    return <ProblemNotice error={cities.error ?? new Error("The list of cities did not load.")} onRetry={() => void cities.refetch()} />;
  }

  const pages = available.data?.pages;
  const numbers = pages === undefined ? undefined : pages.flatMap((page) => page.numbers);
  const chosenAgent = agents.data?.find((agent) => agent.id === agentId);
  // The number does what its agent does (`agents/service.attach_number_to_agent`); with no
  // agent yet it stays open for both, so any agent can be put on it later.
  const direction: OwnNumberDirection = chosenAgent?.direction === "outbound" ? "outbound" : "both";

  return (
    <section aria-labelledby="buy-own-number" className="space-y-3">
      <h3 id="buy-own-number" className="text-body font-semibold text-ink">
        Choose a number
      </h3>

      {bought && (
        <NoticeBox
          tone="ok"
          title={`${formatPhone(bought.e164)} is yours`}
        >
          {firstPeriodSentence(bought.first_period, bought.inr_per_month) && (
            <p className="mt-1">{firstPeriodSentence(bought.first_period, bought.inr_per_month)}</p>
          )}
          {(bought.attachment === "partial" || bought.attachment === "refused") && (
            <p className="mt-1">Not on the agent yet. Pick it on the number below.</p>
          )}
          {bought.attachment === "other_workspace" && (
            <p className="mt-1">Publish the agent again, then pick it below.</p>
          )}
          {bought.calling_number_confirmed ? (
            <p className="mt-1">Confirmed as a calling number.</p>
          ) : (
            boughtDeclaring && <p className="mt-1">Not confirmed as a calling number. Confirm it below.</p>
          )}
          {boughtTakesCalls && <BoughtNumberLine lineId={bought.inbound_line_id ?? null} />}
        </NoticeBox>
      )}

      {cities.data.length === 0 ? (
        <p className="text-body text-ink-muted">No numbers free right now. Check again later.</p>
      ) : (
        <form
          noValidate
          className="flex flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (!city) return;
            const next = { city, pattern: searchDigits(pattern) };
            // The same search again is a retry: setting an identical key would not re-run
            // a query that failed (retry is off for this rate-limited read).
            if (search !== null && search.city === next.city && search.pattern === next.pattern) {
              void available.refetch();
            } else {
              setSearch(next);
            }
          }}
        >
          <label className="block">
            <span className={FIELD_LABEL}>City</span>
            <select className={FIELD} value={city} onChange={(event) => setCity(event.target.value)}>
              <option value="">Choose a city…</option>
              {cities.data.map((option) => (
                <option key={option.name} value={option.name}>
                  {option.name} ({option.available} free)
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className={FIELD_LABEL}>Digits it contains (optional)</span>
            <input
              className={FIELD}
              value={pattern}
              inputMode="numeric"
              maxLength={SEARCH_DIGITS_MAX}
              onChange={(event) => setPattern(searchDigits(event.target.value))}
            />
          </label>
          <ActionButton
            type="submit"
            variant="secondary-sm"
            status={available.isFetching && !available.isFetchingNextPage ? "pending" : "idle"}
            pendingLabel="Searching…"
            // While the list below loads its next page, this holds rather than spins.
            disabled={!city || available.isFetchingNextPage}
          >
            Show numbers
          </ActionButton>
        </form>
      )}

      {available.error && <OwnNumberProblem error={available.error} />}

      {search !== null &&
        !available.error &&
        (numbers === undefined ? (
          <Skeleton rows={3} label="Finding numbers" />
        ) : numbers.length === 0 ? (
          <p className="text-body text-ink-muted">
            {search.pattern
              ? `No free number in ${search.city} has ${search.pattern} in it. Try other digits.`
              : `No number is free in ${search.city} right now. Try another city.`}
          </p>
        ) : (
          <>
            <ul className="border-y border-line">
              {numbers.map((offer) => (
                <li
                  key={offer.number}
                  className="flex flex-wrap items-center justify-between gap-3 border-b border-line py-3 last:border-b-0"
                >
                  <div>
                    <MonoValue className="text-ink">{formatPhone(offer.e164)}</MonoValue>
                    {offer.city && <p className="mt-1 text-meta text-ink-muted">{offer.city}</p>}
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    {offer.inr_per_month !== null && (
                      <span className="text-body font-medium text-ink">{formatPayableINR(offer.inr_per_month)} a month</span>
                    )}
                    <button
                      type="button"
                      className={PRIMARY_BUTTON_SM}
                      disabled={!canBuy}
                      aria-label={`Buy ${formatPhone(offer.e164)}`}
                      onClick={() => open(offer)}
                    >
                      Buy
                    </button>
                  </div>
                </li>
              ))}
            </ul>
            {available.hasNextPage && (
              <LoadMore
                auto={false}
                hasMore={available.hasNextPage}
                onLoad={async () => {
                  const result = await available.fetchNextPage();
                  if (result.isError) throw result.error;
                  return result.hasNextPage;
                }}
                className="py-1"
              />
            )}
          </>
        ))}

      {chosen && (
        <ConfirmDialog
          title={`Buy ${formatPhone(chosen.e164)}`}
          confirmLabel="Buy this number"
          pendingLabel="Buying…"
          successLabel="Bought"
          status={purchaseFeedback.status}
          error={null}
          onCancel={() => setChosen(null)}
          onConfirm={() =>
            purchase.mutate(
              {
                number: chosen.number,
                agent_id: agentId === NO_AGENT ? null : agentId,
                direction,
                request_key: requestKey,
                // The price this dialog showed: a rate changed since is refused, not charged.
                inr_per_month: chosen.inr_per_month,
                ...(declaring !== null ? { calling_numbers: declaring } : {}),
              },
              {
                onSuccess: (result) => {
                  setBought(result);
                  setBoughtTakesCalls(direction !== "outbound");
                  setBoughtDeclaring(declaring !== null);
                  setChosen(null);
                },
              },
            )
          }
        >
          {chosen.inr_per_month !== null && (
            <p className="text-ink">{formatPayableINR(chosen.inr_per_month)} a month while you keep it.</p>
          )}
          <p>Registered in your business&apos;s name.</p>
          <label className="block">
            <span className={FIELD_LABEL}>Agent (optional)</span>
            <select
              className={FIELD}
              value={agentId}
              onChange={(event) => {
                setAgentId(event.target.value);
                setRequestKey(newRequestKey());
              }}
            >
              <option value={NO_AGENT}>No agent yet, I will choose later</option>
              {agents.data
                ?.filter((agent) => agent.status !== "archived")
                .map((agent) => (
                  <option key={agent.id} value={agent.id}>
                    {agent.name}
                  </option>
                ))}
            </select>
          </label>
          {chosenAgent && (
            <p>
              {chosenAgent.direction === "outbound"
                ? `${chosenAgent.name} calls out from it.`
                : `Calls to it reach ${chosenAgent.name}.`}
            </p>
          )}
          <PurchaseCallingNumberTick e164={chosen.e164} value={declaring} onChange={setDeclaring} />
          <OwnNumberProblem error={purchase.error} />
          {codeOf(purchase.error) === "number_insufficient_credit" && (
            <Link href={creditsHref} className={SECONDARY_BUTTON_SM}>
              Top up credit
            </Link>
          )}
          {/* A changed price is refused on the price this dialog sent, so pressing Buy
              again here would be refused again: the list has to be read afresh. */}
          {(codeOf(purchase.error) === "engine_number_unavailable" ||
            codeOf(purchase.error) === "number_price_changed") && (
            <button
              type="button"
              className={SECONDARY_BUTTON_SM}
              onClick={() => {
                setChosen(null);
                void available.refetch();
              }}
            >
              {codeOf(purchase.error) === "number_price_changed"
                ? "See the new price"
                : "See what is still free"}
            </button>
          )}
        </ConfirmDialog>
      )}
    </section>
  );
}

/**
 * Which line answers the number just bought (founder, 16 Nov 2026: the account's first
 * inbound line). A draft line answers nobody until it is put live, so that is said with its
 * button; an account with no line yet is asked to make one.
 */
function BoughtNumberLine({ lineId }: { lineId: string | null }) {
  const { session, href } = useClientRealm();
  const line = useInboundLine(session, lineId ?? "", lineId !== null);
  if (lineId === null) {
    return (
      <div className="mt-2 space-y-2">
        <p>No inbound line answers it yet, so callers hear nothing.</p>
        <Link href={href(`/c/${session.orgSlug}/inbound`)} className={SECONDARY_BUTTON_SM}>
          Make a line
        </Link>
      </div>
    );
  }
  if (!line.data) return null;
  if (line.data.live) return <p className="mt-1">{line.data.name} answers it.</p>;
  return (
    <div className="mt-2">
      <PutLineLive line={line.data} />
    </div>
  );
}

/** Give a number up — permanent, and this month is not refunded. */
export function ReleaseOwnNumber({ numberId, e164 }: { numberId: string; e164: string }) {
  const { session } = useClientRealm();
  const release = useReleaseOwnNumber(session);
  const releaseFeedback = useActionFeedback(release, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "org:manage", "give a phone number up");
  const [confirming, setConfirming] = useState(false);

  if (release.data?.released) {
    return (
      <p className="text-body text-ink-muted">
        {formatPhone(e164)} is released. Its monthly charge has stopped.
      </p>
    );
  }
  return (
    <div className="border-t border-line pt-4">
      <button
        type="button"
        className={SECONDARY_BUTTON_SM}
        disabled={!write.allowed}
        title={write.reason ?? undefined}
        onClick={() => {
          release.reset();
          setConfirming(true);
        }}
      >
        Release this number
      </button>
      {confirming && (
        <ConfirmDialog
          title={`Release ${formatPhone(e164)}`}
          confirmLabel="Release it for good"
          pendingLabel="Releasing…"
          successLabel="Released"
          status={releaseFeedback.status}
          error={null}
          onCancel={() => setConfirming(false)}
          onConfirm={() =>
            release.mutate(numberId, { onSuccess: () => setConfirming(false) })
          }
        >
          <NoticeBox tone="warn">
            <ul className="list-disc space-y-1 pl-4">
              <li>Permanent. It stops ringing now.</li>
              <li>Anyone may take it next. You cannot get it back.</li>
              <li>No refund for this month. The monthly charge stops.</li>
            </ul>
          </NoticeBox>
          <OwnNumberProblem error={release.error} />
        </ConfirmDialog>
      )}
    </div>
  );
}
