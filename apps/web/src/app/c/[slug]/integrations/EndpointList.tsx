"use client";

import { Webhook } from "lucide-react";

import { ActionButton } from "@/components/arc/feedback";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { IconTile } from "@/components/console/iconTile";
import { ProblemNotice, SECONDARY_BUTTON_SM, Skeleton, formatIST } from "@/components/ui";
import type { WriteAccess } from "@/lib/api/hooks";
import {
  LEADSQUARED_KIND,
  SHEET_KIND,
  eventLabel,
  useEndpoints,
  type Endpoint,
} from "@/lib/api/integrations";
import { StatusPill } from "@/components/console/statusPill";

/**
 * Every destination this account has registered, and the one thing you can do to each.
 *
 * "Stop sending events" stays a visible row button rather than a menu item: it ends a
 * client's lead feed immediately and cannot be undone here, and a high-consequence
 * control is never tucked away (UX-DOCTRINE §3). Its confirmation carries the cost.
 *
 * §52: a failed read AND a paused one (offline: not loading, no error, no data) are both
 * refused here, never shown as "No endpoints yet".
 */
export function EndpointList({
  endpoints,
  write,
  busy,
  onStop,
  onRotate,
  onEdit,
  onAdd,
  onRetry,
}: {
  endpoints: ReturnType<typeof useEndpoints>;
  write: WriteAccess;
  busy: boolean;
  onStop: (endpoint: Endpoint) => void;
  /** Offer a new signing secret for an active webhook (not a sheet, which has none). */
  onRotate: (endpoint: Endpoint) => void;
  /** Change the events and extras of an active destination. */
  onEdit: (endpoint: Endpoint) => void;
  /** The empty list's button; absent when this viewer cannot add one. */
  onAdd?: () => void;
  /** The failed read's retry; defaults to asking for the destinations again. */
  onRetry?: () => void;
}) {
  const columns: DataColumn<Endpoint>[] = [
    {
      id: "url",
      header: "Destination",
      cell: (endpoint) => (
        <div className="flex min-w-0 items-start gap-3">
          <IconTile service={endpoint.kind === SHEET_KIND ? "google_sheets" : null} icon={Webhook} />
          <div className="min-w-0 space-y-1">
            <p className="font-mono text-meta text-ink [overflow-wrap:anywhere]">{endpoint.url}</p>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-normal empty:hidden">
              {endpoint.kind === SHEET_KIND && <span className="text-meta text-ink-muted">Google Sheet</span>}
              {endpoint.kind === LEADSQUARED_KIND && (
                <span className="text-meta text-ink-muted">LeadSquared</span>
              )}
              {!endpoint.active && <StatusPill>Off</StatusPill>}
              {/* A sheet with no Google credential fails every delivery. The Key column says so
                  in faint text and is hidden on a phone, so the failure is marked here too. */}
              {endpoint.active && endpoint.kind === SHEET_KIND && !endpoint.secret_fingerprint && (
                <StatusPill tone="stop">Not connected</StatusPill>
              )}
              {endpoint.active && endpoint.paused_at ? <StatusPill tone="warn">Paused</StatusPill> : null}
            </div>
          </div>
        </div>
      ),
    },
    {
      id: "events",
      header: "Sends",
      hideBelow: "md",
      cell: (endpoint) => (
        <span className="text-meta text-ink-muted">
          {endpoint.events.map((name) => eventLabel(name) ?? name).join(", ")}
          {endpoint.include_raw_phone && <span className="block">with full phone numbers</span>}
        </span>
      ),
    },
    {
      id: "key",
      header: "Key",
      hideBelow: "sm",
      // The fingerprint answers a different question per kind: WHICH signing secret for a
      // webhook, and only "is a Google credential attached yet" for a sheet.
      cell: (endpoint) => (
        <span className="text-meta text-ink-muted">
          {endpoint.kind === LEADSQUARED_KIND
            ? "LeadSquared keys saved"
            : endpoint.kind === SHEET_KIND
            ? endpoint.secret_fingerprint
              ? "Google connection ready"
              : "Not connected to Google. Sends fail."
            : `key ···${endpoint.secret_fingerprint ?? "—"}`}
          {endpoint.previous_secret_expires_at && (
            <span className="block">
              old key also signs until {formatIST(endpoint.previous_secret_expires_at)}
            </span>
          )}
        </span>
      ),
    },
    {
      id: "action",
      header: "Action",
      align: "right",
      card: "block",
      cell: (endpoint) =>
        endpoint.active ? (
          // These open a dialog; while a stop or a new secret is being sent, the dialog's own
          // button spins and these hold (native `disabled`, the held-secondary case).
          <div className="flex flex-wrap justify-end gap-2">
            <ActionButton
              variant="secondary-sm"
              disabled={!write.allowed || busy}
              onClick={() => onEdit(endpoint)}
              aria-label={`Change what is sent to ${endpoint.url}`}
            >
              Change
            </ActionButton>
            {endpoint.kind === "webhook" && (
              <ActionButton
                variant="secondary-sm"
                disabled={!write.allowed || busy}
                onClick={() => onRotate(endpoint)}
                aria-label={`New signing secret for ${endpoint.url}`}
              >
                New signing secret
              </ActionButton>
            )}
            <ActionButton
              variant="secondary-sm"
              disabled={!write.allowed || busy}
              onClick={() => onStop(endpoint)}
              aria-label={`Stop sending events to ${endpoint.url}`}
            >
              Stop sending events
            </ActionButton>
          </div>
        ) : (
          // There is no re-activate route, so a stopped row says how to resume.
          <span className="text-meta text-ink-muted">Stopped. Add it again to restart.</span>
        ),
    },
  ];

  return (
    <div>
      {endpoints.isLoading ? (
        <Skeleton rows={2} />
      ) : endpoints.error || !endpoints.data ? (
        <ProblemNotice
          error={endpoints.error ?? new Error("Your destinations could not be loaded.")}
          onRetry={onRetry ?? (() => void endpoints.refetch())}
        />
      ) : endpoints.data.length ? (
        <DataTable label="Your destinations" rows={endpoints.data} columns={columns} getRowId={(e) => e.id} />
      ) : (
        <EmptyState
          illustration={<EmptySketch kind="deliveries" />}
          message="No destinations yet."
          action={
            onAdd ? (
              <button type="button" className={SECONDARY_BUTTON_SM} onClick={onAdd}>
                Add your first destination
              </button>
            ) : undefined
          }
        />
      )}
    </div>
  );
}
