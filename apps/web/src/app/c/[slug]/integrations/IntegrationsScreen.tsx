"use client";

import Link from "next/link";
import { useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { Drawer } from "@/components/console/drawer";
import { PageTop } from "@/components/console/pageTop";
import { PageStack } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import {
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  formatCount,
  formatCountOf,
  formatIST,
} from "@/components/ui";
import { useActAccess, useWriteAccess } from "@/lib/api/hooks";
import {
  LEADSQUARED_KIND,
  useDeactivateEndpoint,
  useDeliveries,
  useDeliveryPayload,
  useEndpointOptions,
  useEndpoints,
  useResendDelivery,
  useRotateEndpointSecret,
  type Endpoint,
  type SecretRotation,
} from "@/lib/api/integrations";
import { useCredentials } from "@/lib/api/actions";
import { useClientRealm } from "@/lib/api/session";

import { CopyRow } from "../lead-sources/IssuedSecretNotice";
import { AddDestinationDrawer } from "./AddDestinationDrawer";
import { ConnectedAccounts } from "./ConnectedAccounts";
import { DeliveryLog } from "./DeliveryLog";
import { EditEndpointDrawer } from "./EditEndpointDrawer";
import { EndpointList } from "./EndpointList";
import { useIntegrationsCopilot } from "./copilot";

/**
 * The account's connections (D-700: the accounts agents act in during calls) and outbound
 * sync (D-23) with its delivery log (SURFACES §2b).
 *
 * PRIMARY JOB: send leads and call results to the client's own system, and see that they
 * arrive. The destinations are rows; adding one opens a drawer, so the list stays the
 * screen. What stays here is the state the panels share: which endpoint is being
 * stopped, which delivered body is open.
 *
 * **The signing secret appears once**, in the drawer's success step, and is never
 * re-fetchable: a settings page that re-displays a shared secret turns every screenshot
 * into a key disclosure. The list shows a fingerprint so two endpoints can be told apart.
 *
 * The order is: accounts agents use with the keys beside them, where results go, WhatsApp, and
 * what was sent. Destinations stand full width: their columns and three buttons do not fit a
 * side column.
 *
 * No `<h1>`: the shell prints "Integrations".
 */
export function IntegrationsScreen() {
  const { session, href } = useClientRealm();
  const endpoints = useEndpoints(session);
  const deliveries = useDeliveries(session);
  const deactivate = useDeactivateEndpoint(session);
  // The dialog shows the refusal while open, the notice above the list after it closes.
  const deactivateFeedback = useActionFeedback(deactivate, { errorDisplay: "inline" });
  const options = useEndpointOptions(session);
  const write = useWriteAccess(session, "org:manage", "change where events are sent");
  // Accounts and keys are the owner's to connect (`integrations.connect`), even when a
  // view-as operator may manage where events go.
  const connect = useActAccess(session, "org:manage", "integrations.connect", "connect or remove an account");
  const [adding, setAdding] = useState(false);
  const [stopping, setStopping] = useState<Endpoint | null>(null);
  const [editing, setEditing] = useState<Endpoint | null>(null);
  // A new signing secret: which endpoint is being asked about, then the secret, shown once.
  const rotate = useRotateEndpointSecret(session);
  const rotateFeedback = useActionFeedback(rotate, { errorDisplay: "inline" });
  const [rotating, setRotating] = useState<Endpoint | null>(null);
  const [issued, setIssued] = useState<SecretRotation | null>(null);
  // "Send again" on a delivery that finally failed; the refusal shows above the log.
  const resend = useResendDelivery(session);
  useActionFeedback(resend, { errorDisplay: "inline", successToast: "Sending it again" });

  /**
   * Opening a delivered body is gated on reading RAW call data, not on managing the
   * integration: the body can carry the unredacted transcript, so the column exists only
   * for a reader the server would serve.
   */
  const payloadAccess = useWriteAccess(session, "calls:read_raw", "open a delivered payload");
  const mayReadPayload = payloadAccess.allowed;
  const [openPayload, setOpenPayload] = useState<string | null>(null);
  const payload = useDeliveryPayload(session);
  // The body's own panel shows a refusal in place of the body, so nothing toasts.
  const payloadFeedback = useActionFeedback(payload, { errorDisplay: "inline" });

  useIntegrationsCopilot({ endpoints, deliveries, options, write, mayReadPayload });

  /** Each open asks again, so every look at a raw body is audited server-side. */
  const togglePayload = (deliveryId: string) => {
    payload.reset();
    if (openPayload === deliveryId) {
      setOpenPayload(null);
      return;
    }
    setOpenPayload(deliveryId);
    payload.mutate(deliveryId);
  };

  // The list's own read, from the cache; each half of the sentence is said once it lands.
  const accounts = useCredentials(session).data?.length;
  const live = endpoints.data?.filter((endpoint) => endpoint.active);
  const paused = live?.filter((endpoint) => endpoint.paused_at).length ?? 0;

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            Accounts your agents use, and where leads go.
            {accounts !== undefined ? (
              <>
                {" "}
                <b>{accounts === 0 ? "No account" : formatCountOf(accounts, "account")}</b> connected.
              </>
            ) : null}
            {live ? (
              live.length === 0 ? (
                " Results go nowhere yet."
              ) : (
                <>
                  {" "}
                  Results go to <b>{formatCountOf(live.length, "place")}</b>
                  {paused > 0 ? (
                    <>
                      , <b>{formatCount(paused)}</b> paused
                    </>
                  ) : null}
                  .
                </>
              )
            ) : null}
          </>
        }
        actions={
          <button
            type="button"
            onClick={() => setAdding(true)}
            // Both forms are built from the options read: no answer, no forms.
            disabled={!write.allowed || !options.data}
            title={write.reason ?? undefined}
            className={PRIMARY_BUTTON}
          >
            Add destination
          </button>
        }
      />
      <RestrictionNote reason={write.reason} />

      {connect.reason !== write.reason && <RestrictionNote reason={connect.reason} />}
      <ConnectedAccounts session={session} canWrite={write.allowed} canConnect={connect.allowed}>
        <Section
          panel
          title="Send results to"
          description="Leads and call results, to a sheet or your CRM."
          info={<p>Each destination gets them as they happen, signed so your system knows they came from us.</p>}
        >
          {/* §52: the forms are withheld until the options read answers, and a failed (or
              paused) read is a refusal here rather than four plausible checkboxes. */}
          {/* When the destinations failed too, their one notice speaks for both reads and
              its retry asks again for both: two identical refusals read as two faults. */}
          {!options.isLoading && (options.error || !options.data) && !endpoints.error && (
            <ProblemNotice
              error={options.error ?? new Error("We could not load the list of events you can subscribe to.")}
              onRetry={() => void options.refetch()}
            />
          )}
          {deactivate.error && !stopping && <ProblemNotice error={deactivate.error} />}
          <EndpointList
            endpoints={endpoints}
            write={write}
            busy={deactivate.isPending || rotate.isPending}
            onStop={setStopping}
            onRotate={setRotating}
            onEdit={setEditing}
            onAdd={write.allowed && options.data ? () => setAdding(true) : undefined}
            onRetry={() => {
              void endpoints.refetch();
              if (options.error) void options.refetch();
            }}
          />
          <div className="mt-4 flex flex-wrap gap-x-6 gap-y-1 border-t border-line pt-3 text-meta text-ink-muted">
            <p>Another CRM? Use Zapier, Make or Pabbly.</p>
            <p>
              Your own system?{" "}
              <Link href={href(`/c/${session.orgSlug}/integrations/developers`)} className="underline">
                API keys
              </Link>
            </p>
          </div>
        </Section>
      </ConnectedAccounts>

      <DeliveryLog
        deliveries={deliveries}
        payloadAccess={payloadAccess}
        mayReadPayload={mayReadPayload}
        openPayload={openPayload}
        onTogglePayload={togglePayload}
        payload={payload}
        payloadStatus={payloadFeedback.status}
        canResend={write.allowed}
        resend={resend}
      />

      {rotating && (
        <ConfirmDialog
          title="Issue a new signing secret?"
          confirmLabel="Issue a new secret"
          pendingLabel="Issuing…"
          cancelLabel="Keep the current one"
          status={rotateFeedback.status}
          error={rotate.error}
          onCancel={() => {
            rotate.reset();
            setRotating(null);
          }}
          onConfirm={() =>
            rotate.mutate(
              { endpointId: rotating.id },
              {
                onSuccess: (result) => {
                  setRotating(null);
                  setIssued(result);
                },
              },
            )
          }
        >
          <p>
            Your system at <span className="break-all font-mono text-ink">{rotating.url}</span>{" "}
            gets a new secret to check our signature with.
          </p>
          <p>Both secrets work for 24 hours. Then only the new one.</p>
        </ConfirmDialog>
      )}

      <Drawer
        open={issued !== null}
        onClose={() => setIssued(null)}
        title="Your new signing secret"
        width="lg"
        footer={
          <button type="button" onClick={() => setIssued(null)} className={PRIMARY_BUTTON}>
            I&apos;ve saved it
          </button>
        }
      >
        {issued && (
          <div className="space-y-3 text-body">
            <p className="font-medium text-ink">Copy this now — we will not show it again.</p>
            <CopyRow label="Signing secret" value={issued.secret} copyLabel="Copy signing secret" />
            <p className="text-meta text-ink-muted">
              {issued.previous_secret_expires_at
                ? `Old secret works until ${formatIST(issued.previous_secret_expires_at)}. Switch before then.`
                : "The old secret has stopped. Use the new one now."}
            </p>
          </div>
        )}
      </Drawer>

      {editing && options.data && (
        <EditEndpointDrawer
          endpoint={editing}
          catalogue={options.data.events}
          session={session}
          write={write}
          onClose={() => setEditing(null)}
        />
      )}

      {options.data && (
        <AddDestinationDrawer
          open={adding}
          onClose={() => setAdding(false)}
          session={session}
          options={options.data}
          write={write}
        />
      )}

      {/* WHICH endpoint, that the feed stops at once, and what coming back costs. The
          refusal renders inside the dialog, and it closes only on success: a failed
          DELETE leaves the endpoint live. */}
      {stopping && (
        <ConfirmDialog
          title="Stop sending to this destination?"
          confirmLabel="Stop sending events"
          pendingLabel="Stopping…"
          successLabel="Stopped"
          cancelLabel="Keep sending"
          status={deactivateFeedback.status}
          error={deactivate.error}
          onCancel={() => {
            deactivate.reset();
            setStopping(null);
          }}
          onConfirm={() => deactivate.mutate(stopping.id, { onSuccess: () => setStopping(null) })}
        >
          <p>
            <span className="break-all font-mono text-ink">{stopping.url}</span> will stop
            receiving leads and call results immediately.
          </p>
          <p>
            <strong className="font-semibold text-ink">This cannot be undone here.</strong>
            {/* Only a webhook has a signing secret; a sheet has none to renew, and a
                LeadSquared connection's keys are deleted with it. */}
            {stopping.kind === "webhook"
              ? " Adding it again gives your CRM a new secret."
              : stopping.kind === LEADSQUARED_KIND
                ? " Its LeadSquared keys are deleted too."
                : " You can add it again."}
          </p>
        </ConfirmDialog>
      )}
    </PageStack>
  );
}
