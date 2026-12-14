"use client";

import Link from "next/link";

import {
  NoticeBox,
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  type NoticeTone,
} from "@/components/ui";
import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { useTenant } from "@/lib/api/admin";
import { useTenantReadiness, type ReadinessActor, type ReadinessRow } from "@/lib/api/adminAccount";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";
import { lookup } from "@/lib/lookup";

import { StatusPill } from "@/components/admin/kit";

/** Where a readiness rule is cleared in this console, and what the link says. */
export type RuleScreen = { href: (tenantId: string) => string; cta: string };

const ACTOR_COPY = {
  calevate: {
    heading: "Ours to clear",
    tone: "warn",
    blurb: "Waiting on us. Nothing the client does moves these.",
  },
  client: {
    heading: "Theirs to clear",
    tone: "info",
    blurb: "The client's own to do. We can explain them, not do them.",
  },
  outside: {
    heading: "Not available yet",
    tone: "neutral",
    blurb:
      "Neither we nor the client can clear these today. The national do-not-call check needs a registered telemarketer, and Calevate is not one: an open legal question.",
  },
} as const satisfies Record<ReadinessActor, { heading: string; tone: NoticeTone; blurb: string }>;

/**
 * Everything standing between this client and outbound calling, grouped by whose move it
 * is — the one decision an operator makes here: act, or chase the client.
 *
 * Read-only by design. Each row LINKS to the screen that clears it, because every gate is
 * an audited write with its own permission and confirmation; a shortcut here would be a
 * second door to a compliance decision. The first row that is ours carries the screen's
 * one primary action: it is the next thing to do.
 *
 * Not a `Checklist`: the server returns only the BLOCKERS, never the cleared gates, so a
 * "0 of 3 done" bar would describe a list the server never sent.
 */
export function ReadinessScreen({
  tenantId,
  ruleScreens,
}: {
  tenantId: string;
  ruleScreens: Record<string, RuleScreen>;
}) {
  const tenantQuery = useTenant(tenantId);
  const readiness = useTenantReadiness(tenantId);

  const rows = readiness.data?.rows ?? [];
  const ours = rows.filter((row) => row.actor === "calevate");
  const theirs = rows.filter((row) => row.actor === "client");
  const outside = rows.filter((row) => row.actor === "outside");
  const groups: [ReadinessActor, ReadinessRow[]][] = [
    ["calevate", ours],
    ["client", theirs],
    ["outside", outside],
  ];
  const firstOurs = ours.find((row) => lookup(ruleScreens, row.rule) !== undefined);

  /*
   * The rule names and the counts, not the prose: several `reason` strings interpolate an
   * operator's own free text (a rejection note), which is not ours to forward to a model.
   */
  useCopilotSurface({
    route: "/admin/tenants/{id}/readiness",
    title: "Readiness",
    realm: "admin",
    fields: [],
    facts: [
      { key: "tenant_id", label: "Tenant id", value: tenantId },
      { key: "client", label: "Client", value: tenantQuery.data?.name ?? "could not be read" },
      {
        key: "may_operate",
        label: "Is anything blocking this account's outgoing calls",
        value: readiness.data
          ? readiness.data.may_operate
            ? "no, nothing"
            : "yes"
          : readiness.error
            ? "could not be read"
            : "still loading",
      },
      {
        key: "blocking_rules",
        label: "The blocking gates, by rule name",
        value: readiness.data ? rows.map((row) => row.rule).join(", ") || "none" : "not known",
      },
      {
        key: "ours",
        label: "How many of them are Calevate's to clear",
        value: readiness.data ? String(readiness.data.blocked_on_calevate) : "not known",
      },
    ],
    apply: noFill,
  });

  const blocked = readiness.data !== undefined && !readiness.data.may_operate && rows.length > 0;

  return (
    <PageStack>
      <PageTop
        status={
          blocked ? (
            <StatusPill tone={ours.length ? "warn" : "neutral"}>
              {ours.length
                ? `${ours.length} of ${rows.length} are ours to clear`
                : theirs.length === rows.length
                  ? `All ${rows.length} are the client's to clear`
                  : `${theirs.length} of ${rows.length} are the client's to clear`}
            </StatusPill>
          ) : null
        }
        summary={
          <>
            {blocked ? (
              <>
                <b>{rows.length}</b> account-level {rows.length === 1 ? "condition" : "conditions"}
              </>
            ) : (
              "Account-level conditions"
            )}{" "}
            holding up outgoing calls, and whose move each is.{" "}
            <InfoTip label="this list">
              <p>
                This is the same list the client sees on their own readiness screen, with
                the same sentences, so a support call is two people quoting one line.
              </p>
              <p>
                A campaign&apos;s own blockers — its template, its number, its contact list
                — belong to that campaign and are not here.
              </p>
            </InfoTip>
          </>
        }
      />

      {readiness.isLoading ? (
        <Panel>
          <Skeleton rows={4} />
        </Panel>
      ) : readiness.error ? (
        /* A failed read must not render as "nothing is in the way": that sentence would
           send an operator to tell a client they are clear to dial. */
        <Panel>
          <ProblemNotice error={readiness.error} onRetry={() => void readiness.refetch()} />
        </Panel>
      ) : readiness.data?.may_operate ? (
        <Panel>
          <NoticeBox tone="ok" title="Nothing is in the way">
            Every account-level gate is clear, so this client&apos;s outgoing calls are not
            being refused for any reason this screen can see. A campaign of theirs may still
            have its own blockers.
          </NoticeBox>
        </Panel>
      ) : rows.length === 0 ? (
        /* Unreachable by construction (`may_operate` is `not rows` on the server), and
           rendered rather than ignored so the screen is never blank under a blocked verdict. */
        <EmptyState
          message="This account is blocked, but nothing was listed. That is a disagreement inside the readiness answer itself — report it before telling the client anything."
        />
      ) : (
        groups.map(([actor, group]) =>
          group.length ? (
            <Section
              key={actor}
              panel
              headingLevel={3}
              title={ACTOR_COPY[actor].heading}
              action={<StatusPill tone={ACTOR_COPY[actor].tone}>{`${group.length} of ${rows.length}`}</StatusPill>}
            >
              <p className="-mt-2 max-w-prose text-body text-ink-muted [text-wrap:pretty]">{ACTOR_COPY[actor].blurb}</p>
              <ul className="mt-3 divide-y divide-line border-t border-line">
                {group.map((row) => (
                  <RuleRow
                    key={row.rule}
                    row={row}
                    tenantId={tenantId}
                    screen={lookup(ruleScreens, row.rule)}
                    primary={row === firstOurs}
                  />
                ))}
              </ul>
            </Section>
          ) : null,
        )
      )}
    </PageStack>
  );
}

function RuleRow({
  row,
  tenantId,
  screen,
  primary,
}: {
  row: ReadinessRow;
  tenantId: string;
  screen: RuleScreen | undefined;
  primary: boolean;
}) {
  return (
    <li className="flex flex-col gap-3 py-4 last:pb-0 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
      <div className="min-w-0">
        <p className="text-body font-semibold text-ink">{row.title}</p>
        {/* The gate's own sentence, verbatim: the client is reading this same string. */}
        <p className="mt-1 max-w-prose text-body text-ink-muted">{row.reason}</p>
        <p className="mt-1.5 max-w-prose text-body text-ink">{row.next_step}</p>
        {/* The rule code is for engineers and support, so it sits behind Details. */}
        <details className="mt-1.5 text-meta text-ink-muted">
          <summary className="w-fit cursor-pointer">Details</summary>
          <p className="mt-1 break-all font-mono">{row.rule}</p>
        </details>
      </div>
      {screen && (
        <Link
          href={screen.href(tenantId)}
          className={`${primary ? PRIMARY_BUTTON_SM : SECONDARY_BUTTON_SM} w-full shrink-0 justify-center sm:w-auto`}
        >
          {screen.cta}
        </Link>
      )}
    </li>
  );
}
