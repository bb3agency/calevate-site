"use client";

import { useState } from "react";
import Link from "next/link";
import { PhoneCall } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Field } from "@/components/arc/field";
import { ConfirmDialog } from "@/components/confirmDialog";
import { EmptyState } from "@/components/console/emptyState";
import { AgentName } from "@/components/console/agentMark";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import {
  Disclosure,
  FIELD,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatCountOf,
  formatIST,
} from "@/components/ui";
import {
  normaliseIndianMobile,
  useDecideProposal,
  useFallbackPhone,
  useHealerProposals,
  useLineIncidents,
  useRestoreLine,
  useSetFallbackPhone,
  type HealerProposal,
  type LineIncident,
} from "@/lib/api/healer";
import { isIndianMobile } from "@/lib/phoneNumber";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { StatusPill } from "@/components/console/statusPill";

/**
 * What callers get when an agent cannot take calls properly, and what went wrong lately.
 *
 * Problems with their lines first (each in the server's own three sentences: what happened,
 * what we did, what they need to do), then suggested fixes for a struggling agent, which
 * change nothing until approved. The backup phone stands beside them: it is set once.
 */
export function LineProtectionScreen() {
  const { session, href } = useClientRealm();
  const slug = session.orgSlug;
  const write = useWriteAccess(session, "org:manage", "change line protection");
  // The same reads the panels below make, from the cache, for the sentence at the top.
  const incidents = useLineIncidents(session);
  const phone = useFallbackPhone(session);
  // Only from a read that arrived; while it is in flight or failed the sentence says nothing about
  // the lines, and the problems panel below shows the loading or the refusal.
  const items = incidents.isSuccess ? incidents.data.items : null;
  // Lines, not incidents: one agent can have two open problems.
  const open = items ? new Set(items.filter((item) => item.state === "open").map((item) => item.agent_id ?? item.id)).size : 0;
  const restorable = items ? items.some((item) => item.can_restore) : false;
  return (
    <PageStack>
      <PageTop
        summary={
          <>
            {items ? (
              <>
                <b>
                  {open === 0
                    ? "No line has a problem now."
                    : `${formatCountOf(open, "line")} ${open === 1 ? "has" : "have"} a problem now.`}
                </b>{" "}
              </>
            ) : null}
            {phone.data && !phone.data.phone_e164 ? "No backup phone yet. " : null}
            Keep callers covered if your agent fails.
          </>
        }
      />
      <RestrictionNote reason={write.reason} />
      <PageColumns side={<BackupPhone session={session} allowed={write.allowed} quiet={restorable} />}>
        <Problems session={session} slug={slug} href={href} allowed={write.allowed} />
        <Suggestions session={session} slug={slug} href={href} allowed={write.allowed} />
      </PageColumns>
    </PageStack>
  );
}

type Realm = ReturnType<typeof useClientRealm>;

function BackupPhone({
  session,
  allowed,
  quiet,
}: {
  session: Realm["session"];
  allowed: boolean;
  /** A stopped line can be turned back on: that is the page's one filled button, not this one. */
  quiet: boolean;
}) {
  const phone = useFallbackPhone(session);
  const save = useSetFallbackPhone(session);
  const saveFeedback = useActionFeedback(save, { errorDisplay: "inline" });
  // One write sets or clears the phone; its face shows on the button that was pressed.
  const [pressed, setPressed] = useState<"save" | "remove">("save");
  const [draft, setDraft] = useState<string | null>(null);
  const value = draft ?? phone.data?.phone_e164 ?? "";
  const normalised = normaliseIndianMobile(value);
  const invalid = value.trim() !== "" && !isIndianMobile(normalised);

  return (
    <Section panel title="Backup phone">
      {phone.error != null && <ProblemNotice error={phone.error} onRetry={() => phone.refetch()} />}
      {phone.isLoading ? (
        <Skeleton rows={2} label="Loading your backup phone" />
      ) : phone.data === undefined ? (
        // A failed first read: the notice above says so. An empty form here would claim
        // no backup phone is set and invite overwriting one that is.
        null
      ) : (
        <form
          noValidate
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (invalid || normalised === "") return;
            setPressed("save");
            save.mutate(normalised, { onSuccess: () => setDraft(null) });
          }}
        >
          <p className="text-body text-ink-muted">
            {phone.data?.forwarding_best_effort
              ? "If your agent stops, it tries to pass callers to this phone."
              : phone.data?.forwarding_supported
                ? "If your agent stops or is busy, callers ring this phone."
                : "If your agent stops, callers hear “try again later”."}
          </p>
          <Field
            id="backup-phone"
            label="Indian mobile number"
            hint="A mobile your team answers."
            error={invalid ? "Enter an Indian mobile number, like +91 98765 43210." : null}
          >
            {(control) => (
              <input
                {...control}
                type="tel"
                inputMode="tel"
                autoComplete="tel"
                className={FIELD}
                value={value}
                disabled={!allowed || save.isPending}
                placeholder="+91 98765 43210"
                onChange={(event) => setDraft(event.target.value)}
              />
            )}
          </Field>
          {save.error != null && <ProblemNotice error={save.error} />}
          <div className="flex flex-wrap gap-2">
            <ActionButton
              type="submit"
              variant={quiet ? "secondary" : "primary"}
              status={pressed === "save" ? saveFeedback.status : "idle"}
              successLabel="Saved"
              disabled={
                !allowed || invalid || normalised === "" || (pressed === "remove" && save.isPending)
              }
            >
              Save backup phone
            </ActionButton>
            {phone.data?.phone_e164 && (
              <ActionButton
                variant="secondary"
                status={pressed === "remove" ? saveFeedback.status : "idle"}
                successLabel="Removed"
                disabled={!allowed || (pressed === "save" && save.isPending)}
                onClick={() => {
                  setPressed("remove");
                  save.mutate(null, { onSuccess: () => setDraft(null) });
                }}
              >
                Remove
              </ActionButton>
            )}
          </div>
        </form>
      )}
    </Section>
  );
}

function Problems({
  session,
  slug,
  href,
  allowed,
}: {
  session: Realm["session"];
  slug: string;
  href: Realm["href"];
  allowed: boolean;
}) {
  const incidents = useLineIncidents(session);
  const restore = useRestoreLine(session);
  // The dialog shows a refusal inside itself and closes on success, so the success is said
  // in a toast where the person is still looking.
  const restoreFeedback = useActionFeedback(restore, {
    errorDisplay: "inline",
    successToast: "Your line is back on",
  });
  const [confirming, setConfirming] = useState<LineIncident | null>(null);

  return (
    <Section panel title="Problems with your lines">
      {incidents.error != null && (
        <ProblemNotice error={incidents.error} onRetry={() => incidents.refetch()} />
      )}
      {incidents.isLoading ? (
        <Skeleton rows={3} label="Checking your lines" />
      ) : !incidents.data ? null : incidents.data.items.length === 0 ? (
        <EmptyState message="No problems in the last 30 days." />
      ) : (
        <ul className="divide-y divide-line">
          {incidents.data.items.map((item) => (
            <li key={item.id} className="space-y-2 py-4 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="min-w-0 text-body font-semibold text-ink [overflow-wrap:anywhere]">{item.headline}</h3>
                <StatePill open={item.state === "open"} />
              </div>
              <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-ink-muted">
                {item.agent_name ? <AgentName id={item.agent_id} name={item.agent_name} className="text-ink" /> : null}
                <span>
                  {item.state === "open" ? "Since" : "From"} {formatIST(item.opened_at)}
                  {item.resolved_at && <> to {formatIST(item.resolved_at)}</>}
                </span>
              </p>
              {/* The server's three sentences: the one the owner acts on stays in view; how
                  it happened and what we did sit behind a tap (progressive disclosure). */}
              <dl className="space-y-1 text-body">
                <Sentence term="Your part" text={item.your_part} />
              </dl>
              <Disclosure variant="inline" headingLevel={4} title="What happened">
                <dl className="space-y-1 text-body">
                  <Sentence term="What happened" text={item.what_happened} />
                  <Sentence term="What we did" text={item.what_we_did} />
                </dl>
              </Disclosure>
              {item.call_backs.length > 0 && (
                <div>
                  <p className="text-body font-medium text-ink">
                    Ring back · {formatCount(item.call_backs.length)}
                  </p>
                  <ul className="mt-2 flex flex-wrap gap-2">
                    {item.call_backs.map((call) => (
                      <li key={call.call_id}>
                        <Link href={href(`/c/${slug}/calls/${call.call_id}`)} className={SECONDARY_BUTTON_SM}>
                          <PhoneCall aria-hidden className="h-3.5 w-3.5" />
                          Call at {formatIST(call.at)}
                        </Link>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {item.can_restore && (
                <ActionButton
                  className="mt-1 w-full sm:w-auto"
                  status={restore.isPending && restore.variables === item.id ? "pending" : "idle"}
                  disabled={!allowed || (restore.isPending && restore.variables !== item.id)}
                  onClick={() => setConfirming(item)}
                >
                  Turn line back on
                </ActionButton>
              )}
            </li>
          ))}
        </ul>
      )}
      {confirming && (
        <ConfirmDialog
          title={`Turn ${confirming.agent_name ?? "this line"} back on?`}
          confirmLabel="Turn it back on"
          tone="primary"
          pendingLabel="Turning it on…"
          status={restoreFeedback.status}
          error={restore.error}
          onCancel={() => {
            // Or the refusal would greet the next line's dialog.
            restore.reset();
            setConfirming(null);
          }}
          onConfirm={() =>
            restore.mutate(confirming.id, { onSuccess: () => setConfirming(null) })
          }
        >
          Callers reach your agent again now. If calls fail again, we step back in.
        </ConfirmDialog>
      )}
    </Section>
  );
}

function Sentence({ term, text }: { term: string; text: string }) {
  return (
    <div className="sm:flex sm:gap-2">
      <dt className="shrink-0 font-medium text-ink sm:w-40">{term}</dt>
      <dd className="text-ink-muted">{text}</dd>
    </div>
  );
}

function StatePill({ open }: { open: boolean }) {
  return <StatusPill tone={open ? "stop" : "ok"}>{open ? "Ongoing" : "Fixed"}</StatusPill>;
}

function Suggestions({
  session,
  slug,
  href,
  allowed,
}: {
  session: Realm["session"];
  slug: string;
  href: Realm["href"];
  allowed: boolean;
}) {
  const proposals = useHealerProposals(session);
  const decide = useDecideProposal(session);
  // A decided suggestion leaves the list, so its outcome is said in a toast.
  const decideFeedback = useActionFeedback(decide, {
    errorDisplay: "inline",
    successToast: (_data, vars) =>
      vars.decision === "apply" ? "Fix applied" : "Suggestion dismissed",
  });
  const [deciding, setDeciding] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<HealerProposal | null>(null);
  if (proposals.error || !proposals.data) {
    return proposals.error ? (
      <Panel>
        <ProblemNotice error={proposals.error} onRetry={() => proposals.refetch()} />
      </Panel>
    ) : null;
  }
  const pending = proposals.data.items.filter((p) => p.status === "pending");
  if (pending.length === 0) return null;

  const screenHref = (p: HealerProposal): string =>
    p.screen === "knowledge"
      ? href(`/c/${slug}/knowledge`)
      : href(`/c/${slug}/agents/${p.agent_id}`);

  return (
    <Section panel title="Suggested fixes" description="Nothing changes until you approve.">
      <ul className="divide-y divide-line">
        {pending.map((p) => (
          <li key={p.id} className="space-y-2 py-4 first:pt-0 last:pb-0">
            <h3 className="text-body font-semibold text-ink">
              {p.title}
            </h3>
            {p.agent_name && (
              <p className="text-meta text-ink">
                <AgentName id={p.agent_id} name={p.agent_name} />
              </p>
            )}
            <p className="text-body text-ink-muted">{p.body}</p>
            <div className="flex flex-wrap gap-2">
              {p.can_apply ? (
                <ActionButton
                  variant="secondary"
                  status={
                    decide.isPending && decide.variables?.id === p.id && decide.variables.decision === "apply"
                      ? "pending"
                      : "idle"
                  }
                  disabled={!allowed || (decide.isPending && decide.variables?.id !== p.id)}
                  onClick={() => setConfirming(p)}
                >
                  {p.action_label}
                </ActionButton>
              ) : (
                <Link href={screenHref(p)} className={SECONDARY_BUTTON}>
                  {p.action_label}
                </Link>
              )}
              <ActionButton
                variant="text"
                status={deciding === p.id && !confirming ? decideFeedback.status : "idle"}
                successLabel="Dismissed"
                disabled={!allowed || (decide.isPending && deciding !== p.id)}
                onClick={() => {
                  setDeciding(p.id);
                  decide.mutate({ id: p.id, decision: "dismiss" });
                }}
              >
                Dismiss
              </ActionButton>
            </div>
          </li>
        ))}
      </ul>
      {decide.error != null && !confirming && <ProblemNotice error={decide.error} />}
      {confirming && (
        <ConfirmDialog
          title={confirming.title}
          confirmLabel={confirming.action_label}
          tone="primary"
          pendingLabel="Applying…"
          status={decideFeedback.status}
          error={decide.error}
          onCancel={() => {
            decide.reset();
            setConfirming(null);
          }}
          onConfirm={() => {
            setDeciding(confirming.id);
            decide.mutate(
              { id: confirming.id, decision: "apply" },
              { onSuccess: () => setConfirming(null) },
            );
          }}
        >
          {confirming.body}
        </ConfirmDialog>
      )}
    </Section>
  );
}
