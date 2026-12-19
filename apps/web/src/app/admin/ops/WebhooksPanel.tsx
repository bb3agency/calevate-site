"use client";

import Link from "next/link";
import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { CopyButton } from "@/components/interior/copy-button";
import {
  FIELD,
  FIELD_LABEL,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatIST,
  type NoticeTone,
} from "@/components/ui";
import { Why } from "@/components/why";
import { API_BASE } from "@/lib/api/client";
import {
  useConnectResend,
  useTestWebhook,
  useVendorWebhooks,
  type VendorWebhook,
} from "@/lib/api/vendorWebhooks";

import type { OpsAccess } from "./opsAccess";
import { ToolFold } from "./ToolFold";

const STATES: Record<VendorWebhook["state"], { text: string; tone: NoticeTone }> = {
  not_set_up: { text: "Not set up", tone: "neutral" },
  waiting: { text: "Nothing heard yet", tone: "info" },
  receiving: { text: "Working", tone: "ok" },
  refusing: { text: "Refusing reports", tone: "stop" },
  silent: { text: "Gone quiet", tone: "warn" },
};

/**
 * WEBHOOKS. Primary job: *is a vendor still reaching us, and if not, what do I press or paste?*
 *
 * One line per address: its state and when we last heard. Everything an operator needs only while
 * setting it up (the address, the events, where it goes) is behind "Open", so the list stays
 * readable at a glance.
 */
export function WebhooksPanel({ access }: { access: OpsAccess }) {
  const list = useVendorWebhooks(access.allowed);
  const [openKey, setOpenKey] = useState<string | null>(null);
  if (!access.allowed) return null;
  const rows = list.data?.webhooks ?? [];
  const broken = rows.filter((row) => row.state === "refusing" || row.state === "silent").length;
  return (
    <ToolFold
      id="webhooks"
      title="Webhooks"
      description="Where vendors report to us, and when each last did."
      read={list.error ? "failed" : list.data ? "read" : "reading"}
      owed={broken > 0}
      state={
        !list.data ? null : broken > 0 ? (
          <StatusPill tone="stop">{broken} to fix</StatusPill>
        ) : (
          <StatusPill tone="ok">
            {rows.filter((row) => row.state !== "not_set_up").length} of {rows.length} set up
          </StatusPill>
        )
      }
    >
      {list.error ? (
        <ProblemNotice error={list.error} onRetry={() => void list.refetch()} />
      ) : !list.data ? (
        <Skeleton rows={4} />
      ) : (
        <ul className="divide-y divide-line" aria-label="Webhooks">
          {rows.map((row) => {
            const open = openKey === row.key;
            return (
              <li key={row.key} className="py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                  <div className="min-w-0 basis-full sm:flex-1 sm:basis-56">
                    <p className="text-body font-medium text-ink">{row.name}</p>
                    <p className="text-meta text-ink-muted">{heard(row)}</p>
                  </div>
                  {/* On a phone the state and the button share the line under the name, on every row. */}
                  <span className="mr-auto sm:mr-0">
                    <StatusPill tone={STATES[row.state].tone}>{STATES[row.state].text}</StatusPill>
                  </span>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_SM}
                    aria-expanded={open}
                    aria-label={`${open ? "Close" : "Open"} ${row.name}`}
                    onClick={() => setOpenKey(open ? null : row.key)}
                  >
                    {open ? "Close" : "Open"}
                  </button>
                </div>
                {open && <Webhook row={row} />}
              </li>
            );
          })}
        </ul>
      )}
    </ToolFold>
  );
}

function heard(row: VendorWebhook): string {
  if (!row.heard_known) return "The record could not be read.";
  if (row.last_received_at) return `Last heard ${formatIST(row.last_received_at)}`;
  return row.state === "not_set_up" ? row.purpose : "Never heard from.";
}

function Webhook({ row }: { row: VendorWebhook }) {
  // The API host is this deployment's own unless the platform was told its public address.
  const address = `${row.base ?? API_BASE}${row.path}`;
  return (
    <div className="mt-3 space-y-4 border-l-2 border-line pl-3">
      {row.missing.length > 0 && (
        <div>
          <p className="text-body text-ink">
            Still to save:{" "}
            <span className="font-mono text-meta [overflow-wrap:anywhere]">{row.missing.join(", ")}</span>
          </p>
          <Link href="/admin/ops/config" className={TEXT_ACTION}>
            Open Platform configuration
          </Link>
        </div>
      )}
      {row.last_refused_at && (
        <p className="text-body text-ink">
          Last refused {formatIST(row.last_refused_at)}.{" "}
          <span className="text-ink-muted">{row.last_refused_why}</span>
        </p>
      )}
      {row.quiet_since && (
        <p className="text-body text-ink">
          Nothing since {formatIST(row.quiet_since)}, though it owes us a report. Check that the webhook is on
          at the vendor.
        </p>
      )}
      {row.set_by === "press" && <ConnectResend again={row.missing.length === 0} />}
      <div>
        <p className={FIELD_LABEL}>Address</p>
        <div className="flex items-start gap-2">
          <span className="min-w-0 flex-1 font-mono text-meta [overflow-wrap:anywhere]">{address}</span>
          {row.set_by !== "automatic" && row.key !== "lead_sources" && row.key !== "plivo_ucc" && (
            <CopyButton value={address} label={`Copy the address for ${row.name}`} />
          )}
        </div>
        <p className="mt-1 text-meta text-ink-muted">{row.where}</p>
        {row.key === "plivo_ucc" && (
          <Link href="/admin/call-complaints" className={TEXT_ACTION}>
            Open Call complaints
          </Link>
        )}
      </div>
      {row.events.length > 0 && (
        <Why label={`${row.events.length} events to tick`}>
          <ul className="font-mono">
            {row.events.map((event) => (
              <li key={event} className="[overflow-wrap:anywhere]">
                {event}
              </li>
            ))}
          </ul>
        </Why>
      )}
      <Why>
        <p>{row.purpose}</p>
        {row.secret_key && (
          <p>
            Each report is checked with <span className="font-mono">{row.secret_key}</span>. It is never shown
            here.
          </p>
        )}
      </Why>
      {row.testable && <SelfTest row={row} />}
    </div>
  );
}

function SelfTest({ row }: { row: VendorWebhook }) {
  const test = useTestWebhook();
  const feedback = useActionFeedback(test, { errorDisplay: "inline" });
  return (
    <div className="space-y-2">
      <ActionButton
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Testing"
        successLabel="Tested"
        onClick={() => feedback.run(row.key)}
      >
        Test the address
      </ActionButton>
      <p role="status" className="text-meta text-ink">
        {test.data?.detail}
      </p>
      {test.data?.outcome === "ok" && (
        <p className="text-meta text-ink-muted">
          This tests our side. Send the vendor&apos;s own test to check theirs.
        </p>
      )}
      {test.error != null && <ProblemNotice error={test.error} />}
    </div>
  );
}

/** Resend is the one vendor whose webhook can be made for us. */
function ConnectResend({ again }: { again: boolean }) {
  const [fullAccessKey, setFullAccessKey] = useState("");
  const connect = useConnectResend();
  const feedback = useActionFeedback(connect, { errorDisplay: "inline" });
  return (
    <form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        feedback.run(fullAccessKey.trim() || null);
        // The key has done its work once it is sent.
        setFullAccessKey("");
      }}
    >
      <label className="block space-y-1">
        <span className={FIELD_LABEL}>Resend key with Full access</span>
        <input
          type="password"
          autoComplete="off"
          className={FIELD}
          value={fullAccessKey}
          onChange={(event) => setFullAccessKey(event.target.value)}
        />
        <span className="block text-meta text-ink-muted">
          Used once and not kept. Delete it in Resend afterwards.
        </span>
      </label>
      {connect.error != null && <ProblemNotice error={connect.error} />}
      {connect.data && (
        <p role="status" className="text-meta text-ink">
          {connect.data.result === "created" ? "Made in Resend" : "Put right in Resend"}, and its secret is
          saved here.
        </p>
      )}
      <ActionButton
        type="submit"
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Connecting"
        successLabel="Connected"
      >
        {again ? "Connect again" : "Connect Resend"}
      </ActionButton>
    </form>
  );
}
