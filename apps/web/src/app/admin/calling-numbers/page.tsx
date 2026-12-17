"use client";

import { useState } from "react";

import { StatusPill } from "@/components/admin/kit";
import { DatePicker } from "@/components/arc/calendar";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { formatDateLong, todayIST } from "@/components/arc/ist-dates";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatPhone,
} from "@/components/ui";
import { useAdminAccess, type AdminAccess } from "@/app/admin/access";
import { useFilingBoard, useMarkFiled, type ClientFiling } from "@/lib/api/callingNumberFilings";

/**
 * The numbers clients authorised us to register with the telephone company (D-941, amended
 * 30 Oct 2026), and whether we have. Clients with numbers still to file come first. The
 * client's calls never wait for this; the health board raises `calling_numbers_unfiled`
 * from a week before the enforcement date. No `<h1>`: the shell takes the title from the
 * nav list.
 */
export default function CallingNumbersPage() {
  const board = useFilingBoard();
  const write = useAdminAccess("admin:tenants", "mark calling numbers filed");
  const description = "Numbers clients authorised us to register. File them, then mark them filed.";
  if (board.isLoading) {
    return (
      <PageStack>
        <PageTop summaryPending />
        <Panel>
          <Skeleton rows={6} />
        </Panel>
      </PageStack>
    );
  }
  if (!board.data) {
    return (
      <PageStack>
        <PageTop summary={description} />
        <Panel>
          <ProblemNotice
            error={board.error ?? new Error("The calling numbers did not load.")}
            what="The calling numbers did not load."
            onRetry={() => void board.refetch()}
          />
        </Panel>
      </PageStack>
    );
  }
  const { clients, alarm, enforced_from } = board.data;
  const late = clients.some((client) => client.unfiled > 0);
  const toFile = clients.reduce((sum, client) => sum + client.unfiled, 0);
  const lateClients = clients.filter((client) => client.unfiled > 0).length;
  return (
    <PageStack>
      <PageTop
        summary={
          <>
            {toFile > 0 ? (
              <>
                <b>
                  {toFile} {toFile === 1 ? "number" : "numbers"}
                </b>{" "}
                of {lateClients} {lateClients === 1 ? "client is" : "clients are"} still to file.{" "}
              </>
            ) : null}
            {description}
          </>
        }
      />
      {alarm && late && (
        <NoticeBox tone="warn" title={`Register these before ${formatDateLong(enforced_from)}`}>
          Clients&apos; calls keep going, but unfiled numbers break the rule from that day.
        </NoticeBox>
      )}
      {clients.length === 0 ? (
        <Panel>
          <EmptyState message="No client has authorised numbers yet." />
        </Panel>
      ) : (
        <ul aria-label="Clients' calling numbers" className="flex flex-col gap-(--panel-gap,1.25rem)">
          {clients.map((client) => (
            <li key={client.tenant_id}>
              <Panel className="@container">
                <ClientRow client={client} write={write} />
              </Panel>
            </li>
          ))}
        </ul>
      )}
    </PageStack>
  );
}

function ClientRow({ client, write }: { client: ClientFiling; write: AdminAccess }) {
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="min-w-0 text-heading text-ink [overflow-wrap:anywhere]">{client.name}</h2>
        {client.unfiled > 0 ? (
          <StatusPill tone="warn">{client.unfiled} to file</StatusPill>
        ) : (
          <StatusPill tone="ok">All filed</StatusPill>
        )}
      </div>
      <p className="mt-0.5 text-meta text-ink-muted">Authorised {formatDateLong(client.authorised_on)}</p>
      <div className={`mt-3 grid grid-cols-1 gap-x-8 gap-y-5 ${client.unfiled > 0 ? "@3xl:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]" : ""}`}>
        <ul aria-label={`${client.name}: numbers`} className="divide-y divide-line text-body text-ink">
          {client.numbers.map((n) => (
            <li key={n.number} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2.5 first:pt-0 last:pb-0">
              <span className="tabular-nums">{formatPhone(n.number)}</span>
              {n.filed_on ? (
                <span className="text-meta text-ink-muted">
                  {`Filed ${formatDateLong(n.filed_on)}${n.filing_reference ? ` · ${n.filing_reference}` : ""}`}
                </span>
              ) : (
                <StatusPill tone="warn">Not filed</StatusPill>
              )}
            </li>
          ))}
        </ul>
        {client.unfiled > 0 && <MarkFiled client={client} write={write} />}
      </div>
    </>
  );
}

function MarkFiled({ client, write }: { client: ClientFiling; write: AdminAccess }) {
  const mark = useMarkFiled(client.tenant_id);
  const feedback = useActionFeedback(mark, { errorDisplay: "inline" });
  const unfiled = client.numbers.filter((n) => !n.filed_on).map((n) => n.number);
  // What the operator UNticked, not what is ticked: the board refetches after a partial
  // filing, and a ticked list captured at mount would still hold the numbers just filed,
  // so the next submit would record them again under that filing's date and reference.
  const [unticked, setUnticked] = useState<string[]>([]);
  const ticked = unfiled.filter((number) => !unticked.includes(number));
  const [filedOn, setFiledOn] = useState<string>(todayIST());
  const [reference, setReference] = useState("");
  const referenceId = `filing-reference-${client.tenant_id}`;

  const toggle = (number: string, on: boolean) =>
    setUnticked((current) => (on ? current.filter((n) => n !== number) : [...current, number]));

  return (
    <form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        // The reference belongs to the filing just recorded; the numbers still unfiled were
        // not in it, so the next filing starts with all of them ticked and no reference.
        mark.mutate(
          { numbers: ticked, filed_on: filedOn, filing_reference: reference.trim() },
          {
            onSuccess: () => {
              setReference("");
              setUnticked([]);
            },
          },
        );
      }}
    >
      <RestrictionNote reason={write.reason} />
      <fieldset className="space-y-1">
        <legend className={FIELD_LABEL}>Numbers you filed</legend>
        {unfiled.map((number) => (
          <label key={number} className="flex items-center gap-3 text-body text-ink touch:min-h-11">
            <input
              type="checkbox"
              className="h-4 w-4 shrink-0 accent-brand-strong touch:h-5 touch:w-5"
              checked={ticked.includes(number)}
              disabled={!write.allowed}
              onChange={(event) => toggle(number, event.target.checked)}
            />
            <span className="tabular-nums">{formatPhone(number)}</span>
          </label>
        ))}
      </fieldset>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <DatePicker
          label="Filed on (IST)"
          value={filedOn || null}
          max={todayIST()}
          disabled={!write.allowed}
          onChange={(day) => setFiledOn(day ?? "")}
        />
        <div>
          <label htmlFor={referenceId} className={FIELD_LABEL}>
            Reference
          </label>
          <input
            id={referenceId}
            value={reference}
            maxLength={200}
            disabled={!write.allowed}
            onChange={(event) => setReference(event.target.value)}
            className={FIELD}
          />
          <span className={FIELD_HINT}>What the filing gave back.</span>
        </div>
      </div>
      <ActionButton
        type="submit"
        variant="secondary"
        status={feedback.status}
        pendingLabel="Saving…"
        successLabel="Marked filed"
        disabled={!write.allowed || ticked.length === 0 || !filedOn || !reference.trim()}
      >
        Mark filed
      </ActionButton>
      <ProblemNotice error={mark.error} />
    </form>
  );
}
