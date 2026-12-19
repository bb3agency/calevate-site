"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";

import { SegmentedControl, type SegmentedOption } from "@/components/interior/segmented-control";
import { AgentMark } from "@/components/console/agentMark";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel, PanelSections } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { NoticeBox, ProblemNotice, SECONDARY_BUTTON_SM, Skeleton, formatCount, formatCountOf, formatPhone } from "@/components/ui";
import { resolvePlaceholders } from "@/lib/legal/placeholders";
import { useAgents, type Agent } from "@/lib/api/agents";
import { useCampaignNumbers, type CampaignNumber } from "@/lib/api/campaigns";
import { callsAtOnce, useMyCallLines } from "@/lib/api/callLines";
import { useNewNumber } from "@/lib/api/newNumbers";
import { useOwnNumbersStatus } from "@/lib/api/ownNumbers";
import { useClientRealm } from "@/lib/api/session";
import { EXISTING_SECTION, FROM_WHYB_SECTION } from "@/lib/phoneNumbersSection";

import { ConfirmCallingNumber } from "./CallingNumberConfirm";
import { SpamLabels } from "./SpamLabels";
import { CallsAtOnce, ExistingNumberSection, SaveNumber } from "./ExistingNumber";
import { AskForANumber, NewNumberTask, NewNumberWords, doneByBuying } from "./NewNumber";
import { NumberAssignment } from "./NumberAssignment";
import { OwnNumbersJourney, ReleaseOwnNumber } from "./OwnNumbers";
import { TrialLockNotice } from "../TrialLockNotice";
import { HeldNumberLine } from "../HeldNumberNotice";
import { StatusPill } from "@/components/console/statusPill";

/**
 * PHONE NUMBERS: the numbers this business answers and calls from, in two sections of one
 * screen. "Numbers from WHYB Voice" are the ones we provide (D-537); "Your existing number" is
 * the line callers already know, forwarded to one of them (D-746). One screen, because a
 * client setting up forwarding needs both halves and used to find them under two sidebar
 * entries with near-identical names. The section is in the address (`?section=existing`), so
 * the retired forwarding screen's redirect, a bookmark and "Get codes and test" all open the
 * right half.
 */
export function PhoneNumberScreen() {
  const { session, href } = useClientRealm();
  const router = useRouter();
  const params = useSearchParams();
  const section = params.get("section") === EXISTING_SECTION ? EXISTING_SECTION : FROM_WHYB_SECTION;
  const sectionHref = (to: string) =>
    href(`/c/${session.orgSlug}/phone-number${to === FROM_WHYB_SECTION ? "" : `?section=${to}`}`);

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            The numbers your agents answer and call from.
            {section === FROM_WHYB_SECTION ? <NumbersSentence /> : null}
          </>
        }
      />
      <SegmentedControl
        label="Which numbers"
        options={SECTIONS}
        value={section}
        onValueChange={(to) => router.replace(sectionHref(to), { scroll: false })}
        fill
      />
      {section === EXISTING_SECTION ? (
        <ExistingNumberSection fromWhybHref={sectionHref(FROM_WHYB_SECTION)} />
      ) : (
        <WhybNumbers />
      )}
    </PageStack>
  );
}

/** How many numbers, how many are ready or stopped, and how many calls at once: from the same
 *  reads the panels below print, so nothing more is asked of the server. */
function NumbersSentence() {
  const { session } = useClientRealm();
  const rows = useCampaignNumbers(session).data;
  const agents = useAgents(session).data;
  const lines = useMyCallLines(session).data;
  if (!rows || rows.length === 0 || !agents) return null;
  const ready = rows.filter(
    (number) => numberState(number, agents.find((agent) => agent.id === number.agent_id), false).tone === "ok",
  ).length;
  const stopped = rows.filter((number) => number.held).length;
  return (
    <>
      {" "}
      <b>{formatCountOf(rows.length, "number")}</b>, {formatCount(ready)} ready
      {stopped > 0 ? <>, {formatCount(stopped)} stopped</> : null}.{lines ? <> {callsAtOnce(lines.call_lines)}.</> : null}
    </>
  );
}

/**
 * NUMBERS FROM WHYB VOICE (D-537). PRIMARY JOB: see every number this business rents and put
 * each on an agent. One list, one choice per number (`NumberAssignment`); the number does
 * what its agent does, so there is nothing else to ask. Getting another number sits below.
 */
function WhybNumbers() {
  const { session } = useClientRealm();
  const numbers = useCampaignNumbers(session);
  const agents = useAgents(session);
  const rows = numbers.data;
  const none = rows !== undefined && rows.length === 0;
  // Where numbers are sold on this screen (D-1097, D-1134), one way: the journey. Elsewhere we add
  // a number when the business asks.
  const own = useOwnNumbersStatus(session);
  const ownNumbers = own.data?.available === true;
  // A business moving to its new number does that one thing: the screen offers no other way to
  // get one, and buying one where its calls are leaving would be money spent on nothing. Where it
  // buys its own, choosing it is that one thing, so the buying screen stands in for the task.
  const newNumber = useNewNumber(session);
  const buying =
    newNumber.data !== undefined && own.data?.available !== false && doneByBuying(newNumber.data);
  const moving =
    newNumber.data !== undefined && !buying && !["not_started", "done"].includes(newNumber.data.step);
  // Its numbers are where calls no longer run, so the next one is its own new one, not one more.
  const old = newNumber.data?.old_numbers ?? [];
  const left = newNumber.data?.step === "not_started" && old.length > 0;
  const getNumber = moving ? null : own.isLoading || newNumber.isLoading ? (
    <Panel>
      <Skeleton rows={3} label="Loading how to get a number" />
    </Panel>
  ) : own.error || !own.data ? (
    <Panel>
      <ProblemNotice
        what="Your number options did not load."
        error={own.error ?? new Error("Your number options did not load.")}
        onRetry={() => void own.refetch()}
      />
    </Panel>
  ) : ownNumbers ? (
    <OwnNumbersJourney status={own.data}>
      {buying && newNumber.data && <NewNumberWords task={newNumber.data} />}
    </OwnNumbersJourney>
  ) : own.data.trial !== null ? (
    <Panel className="empty:hidden">
      <TrialLockNotice lock="numbers" />
    </Panel>
  ) : (
    <Panel>{none || left ? <AskForANumber /> : <AskForAnother />}</Panel>
  );

  return (
    <PageColumns
      side={
        <>
          <CallsAtOnce session={session} />
          <SaveNumber session={session} />
          <SpamLabels />
        </>
      }
    >
      {newNumber.error && (
        <Panel>
          <ProblemNotice
            what="Where your new number stands did not load."
            error={newNumber.error}
            onRetry={() => void newNumber.refetch()}
          />
        </Panel>
      )}
      {moving && newNumber.data && <NewNumberTask task={newNumber.data} />}
      {/* With no number yet, or on the way to its new one, getting one IS the job, so it comes
          first. */}
      {(none || buying) && getNumber}

      {numbers.error && (
        <Panel>
          <ProblemNotice what="Your numbers did not load." error={numbers.error} onRetry={() => numbers.refetch()} />
        </Panel>
      )}
      {numbers.isLoading || !rows ? (
        !numbers.error && (
          <Panel>
            <Skeleton rows={3} />
          </Panel>
        )
      ) : none ? null : agents.isLoading ? (
        <Panel>
          <Skeleton rows={3} label="Loading your agents" />
        </Panel>
      ) : agents.data === undefined ? (
        // Each card's state is read off its agent, so without the agents it would claim
        // "No agent yet" for a number that has one.
        <Panel>
          <ProblemNotice
            what="Your agents did not load."
            error={agents.error ?? new Error("Your agents did not load.")}
            onRetry={() => void agents.refetch()}
          />
        </Panel>
      ) : (
        <Section panel title="Your numbers">
          <PanelSections>
            {rows.map((number) => (
              <NumberCard
                key={number.id}
                number={number}
                old={!ownNumbers && old.includes(number.e164)}
                anotherCalls={moving || buying || rows.some((other) => other.places_calls)}
                agent={agents.data.find((agent) => agent.id === number.agent_id && agent.status !== "archived")}
                releasable={ownNumbers && number.releasable === true}
              />
            ))}
          </PanelSections>
        </Section>
      )}

      {!none && !buying && getNumber}
    </PageColumns>
  );
}

/** One more, where numbers are not picked and paid for on this screen: we add it when asked. */
function AskForAnother() {
  return (
    <NoticeBox
      tone="neutral"
      title="Need another number?"
      action={
        <a className={SECONDARY_BUTTON_SM} href={`mailto:${resolvePlaceholders("{{SUPPORT_EMAIL}}")}?subject=${encodeURIComponent("A phone number")}`}>
          Contact us
        </a>
      }
    >
      Tell us your city and we will add one here for you.
    </NoticeBox>
  );
}

const SECTIONS: SegmentedOption[] = [
  { value: FROM_WHYB_SECTION, label: "From WHYB Voice" },
  { value: EXISTING_SECTION, label: "Your existing number" },
];

/** A number's state in a word. `old`: calls no longer run where it is, so it waits for the new
 *  number and not for us. */
function numberState(
  number: CampaignNumber,
  agent: Agent | undefined,
  old: boolean,
): { text: string; tone: "ok" | "warn" | "stop" | "neutral" } {
  if (number.held) return { text: "Calls stopped", tone: "stop" };
  if (!number.supplied_by_us && number.dlt_status !== "registered") return { text: "Registration in progress", tone: "neutral" };
  if (agent === undefined || agent.status === "archived") return { text: "No agent yet", tone: "neutral" };
  // Only a switched-on agent answers or calls (`engine_numbers.wanted_attachment` needs
  // `live`). An answering number is Ready only once the platform routes it (`answerable`);
  // until then it is still being set up, which is ours to finish, not the owner's.
  if (agent.status !== "live") return { text: `${agent.name} is off`, tone: "neutral" };
  if (agent.direction !== "outbound" && number.supplied_by_us && !number.answerable)
    return { text: old ? "Old number" : "Setting up", tone: "neutral" };
  if (receivesOnlyOf(number)) return { text: "Receives calls only", tone: "warn" };
  return { text: "Ready", tone: "ok" };
}

/** It was got to call out from and no longer can (`places_calls`, the launch gate's own rule). */
function receivesOnlyOf(number: CampaignNumber): boolean {
  return !number.held && !number.places_calls && number.direction !== "inbound";
}

/** One number: the number, one word for its state, what happens on it, and its agent. */
function NumberCard({
  number,
  old,
  anotherCalls,
  agent,
  releasable,
}: {
  number: CampaignNumber;
  /** Calls no longer run where this one is: it waits for the new number, not for us. */
  old: boolean;
  /** One of this business's numbers can call out or is on its way, so nothing is needed when this
   *  one cannot. */
  anotherCalls: boolean;
  /** The number's agent, when it has one that is not deleted. */
  agent: Agent | undefined;
  releasable: boolean;
}) {
  const { session, href } = useClientRealm();
  const answers = agent !== undefined && agent.direction !== "outbound";
  const receivesOnly = receivesOnlyOf(number);
  const status = numberState(number, agent, old);
  // A number on an Inbound line answers with the line (`NumberAssignment` says which), so
  // naming its agent here would describe the agent-centred model the line replaced.
  const doing = number.inbound_line_id
    ? null
    : agent === undefined
      ? "Pick an agent to use this number."
      : agent.direction === "inbound" || (receivesOnly && answers)
        ? `${agent.name} answers calls to this number.`
        : agent.direction === "outbound"
          ? receivesOnly
            ? `${agent.name} can no longer call out from this number.`
            : `${agent.name} calls out from this number.`
          : `${agent.name} answers calls to this number and calls out from it.`;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {/* The client's OWN number, not a called party's (hard rule 6 is about those). */}
        <p className="font-mono text-[19px] leading-7 font-semibold tabular-nums text-ink">{formatPhone(number.e164)}</p>
        <StatusPill tone={status.tone}>{status.text}</StatusPill>
      </div>
      {(doing !== null || (agent !== undefined && agent.status !== "live")) && (
        <div className="flex items-start gap-2 text-body text-ink-muted">
          {agent !== undefined && <AgentMark id={agent.id} name={agent.name} />}
          <p className="min-w-0 [overflow-wrap:anywhere]">
            {doing}
            {agent !== undefined && agent.status !== "live" && (
              <>
                {doing !== null && " "}
                <Link href={href(`/c/${session.orgSlug}/agents/${agent.id}`)} className="underline">
                  Switch {agent.name} on
                </Link>
              </>
            )}
          </p>
        </div>
      )}
      {receivesOnly && !anotherCalls && (
        <p className="text-body text-ink-muted">To call out again, get a new number below.</p>
      )}
      <HeldNumberLine number={number} topUpHref={href(`/c/${session.orgSlug}/billing?tab=credits`)} />
      <ConfirmCallingNumber e164={number.e164} />
      <NumberAssignment
        numberId={number.id}
        currentAgentId={number.agent_id ?? null}
        line={
          number.inbound_line_id ? { id: number.inbound_line_id, name: number.inbound_line_name ?? "" } : null
        }
      />
      {releasable && <ReleaseOwnNumber numberId={number.id} e164={number.e164} />}
    </div>
  );
}
