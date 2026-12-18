"use client";

import { useState } from "react";

import { lookup } from "@/lib/lookup";

import { HAIRLINE_LIST } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Panel } from "@/components/console/panel";
import { Section, TEXT_ACTION, TEXT_DANGER_LOOK } from "@/components/console/section";
import {
  FIELD,
  FIELD_LABEL,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
} from "@/components/ui";
import { EmptyState } from "@/components/console/emptyState";
import { useAdminAccess } from "@/app/admin/access";
import {
  useKbDecision,
  useKbPreview,
  useTenantKbQueue,
  type KbSource,
} from "@/lib/api/admin";


/**
 * The knowledge an operator decides on for this client, and what is on its way live.
 *
 * Approved means live (D-951): approving queues the publish, so there is no Publish
 * button. What was approved and is not live yet is shown as "Going live" — its publish is
 * queued, retrying, or picked up by the knowledge sweep — so an operator is not left
 * wondering where an approved document went.
 */

/**
 * Approved and NOT live, read once so the screen and the assistant cannot disagree about
 * its size. Publishing leaves `status` at 'approved' and flips `is_active`, so the live
 * ones stay in the same list and are filtered out here.
 */
export function unpublishedSources(sources: readonly KbSource[]): KbSource[] {
  return sources.filter((source) => !source.is_active);
}

/** `kb_sources.kind` as an operator reads it; an unknown kind is shown as itself. */
const SOURCE_KIND: Readonly<Record<string, string>> = {
  file: "File",
  url: "Link",
  text: "Typed",
  call_corpus: "From calls",
};

export function KnowledgeQueue({ tenantId, slug }: { tenantId: string; slug: string }) {
  const queue = useTenantKbQueue(slug);
  const approvedQueue = useTenantKbQueue(slug, "approved");
  const goingLive = unpublishedSources(approvedQueue.data ?? []);
  const [selected, setSelected] = useState<string | null>(null);
  // Two-stage reject (ux-audit F-4): the quiet Reject reveals a confirmation bound to
  // ONE source, carrying a reason the OPERATOR writes — the old one-click reject sent a
  // hardcoded "Not suitable for the agent" the operator never saw, into the permanent
  // `rejection_reason` on the client's document.
  const [rejecting, setRejecting] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const preview = useKbPreview(slug, selected);
  const decide = useKbDecision(tenantId);
  const decideFeedback = useActionFeedback(decide, { errorDisplay: "inline" });
  const kbWrite = useAdminAccess("admin:tenants", "decide on this client's knowledge");
  // One mutation serves every row, so its state belongs only on the button that sent it.
  const statusFor = (sourceId: string, decision: string) =>
    decide.variables?.sourceId === sourceId && decide.variables.decision === decision
      ? decideFeedback.status
      : "idle";
  // Every other decision waits while one is in flight, the same row's other verdict too.
  const waitingFor = (sourceId: string, decision: string) =>
    decide.isPending && statusFor(sourceId, decision) !== "pending"
      ? "Waiting for the other decision to save."
      : null;

  return (
    <div className="flex flex-col gap-(--panel-gap,1.25rem)">
        {decide.error && (
          <Panel>
            <ProblemNotice error={decide.error} />
          </Panel>
        )}

        <Section
          panel
          headingLevel={3}
          title="Knowledge awaiting approval"
          info="This is the client's knowledge, shared by all its agents. Only knowledge an operator added, or a page an operator linked, waits here: what the client's own people add goes live on its own. Approving makes a source live for every agent."
        >
          <RestrictionNote reason={kbWrite.reason} />
          {queue.error ? (
            /* Never an empty queue on a failed read: "nothing is waiting" is a claim about
               this client's work, and an expired token is not evidence for it. */
            <ProblemNotice error={queue.error} onRetry={() => queue.refetch()} />
          ) : queue.isLoading ? (
            <Skeleton rows={3} />
          ) : !queue.data ? (
            /* A paused query (offline) is neither loading nor failed and leaves `data`
               undefined, so `queue.data?.length` would fall through to "Nothing awaiting
               approval" — a claim about this client's work made from a read that never
               arrived. Refuse instead, the way the preview branch below already does. */
            <ProblemNotice
              error={new Error("The knowledge queue did not load.")}
              onRetry={() => queue.refetch()}
            />
          ) : queue.data.length ? (
            <ul className={HAIRLINE_LIST}>
              {queue.data.map((source) => (
                <li key={source.id} className="py-3 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <p className="text-body font-semibold text-ink">
                        {source.name} <span className="text-meta font-normal text-ink-muted">v{source.version}</span>
                      </p>
                      <p className="text-meta text-ink-muted">
                        {source.chunks} chunks · {lookup(SOURCE_KIND, source.kind) ?? source.kind}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                      {/* Preview is a READ and stays available to anyone who reached this
                          screen — refusing to show what is queued would make an operator
                          without the decision permission unable to even brief the one who
                          has it. */}
                      <button
                        type="button"
                        className={TEXT_ACTION}
                        onClick={() => setSelected(selected === source.id ? null : source.id)}
                      >
                        {selected === source.id ? "Hide" : "Preview"}
                      </button>
      {/* Reject is a two-stage act (the ops/dnc pattern): this quiet text
                          action only OPENS the confirmation below — nothing is sent until
                          the operator has written why and pressed the rose submit there. */}
                      <ActionButton
                        variant="text"
                        className={TEXT_DANGER_LOOK}
                        disabled={decide.isPending || !kbWrite.allowed}
                        onClick={() => {
                          setRejecting(rejecting === source.id ? null : source.id);
                          setRejectReason("");
                        }}
                      >
                        {rejecting === source.id ? "Cancel reject" : "Reject…"}
                      </ActionButton>
                      <ActionButton
                        variant="secondary-sm"
                        status={statusFor(source.id, "approve")}
                        successLabel="Approved"
                        disabled={!kbWrite.allowed}
                        waitingFor={waitingFor(source.id, "approve")}
                        onClick={() => decideFeedback.run({ sourceId: source.id, decision: "approve" })}
                      >
                        Approve
                      </ActionButton>
                    </div>
                  </div>
                  {rejecting === source.id && (
                    <form
                      className="mt-3 max-w-xl space-y-3 border-l-2 border-danger pl-4"
                      noValidate
                      onSubmit={(event) => {
                        event.preventDefault();
                        decide.mutate(
                          { sourceId: source.id, decision: "reject", reason: rejectReason.trim() },
                          {
                            onSuccess: () => {
                              setRejecting(null);
                              setRejectReason("");
                            },
                          },
                        );
                      }}
                    >
                      <p className="text-body text-danger">
                        Rejecting <span className="font-semibold">{source.name}</span> v
                        {source.version}. It stays out of the agents&apos; answers, and the
                        reason below is recorded on the document permanently — a repeat
                        rejection does not rewrite it.
                      </p>
                      <label className="block">
                        <span className={FIELD_LABEL}>Why it can&apos;t be used</span>
                        <textarea
                          rows={2}
                          maxLength={500}
                          value={rejectReason}
                          disabled={!kbWrite.allowed}
                          onChange={(event) => setRejectReason(event.target.value)}
                          className={FIELD}
                          /* The example must name an action the client can actually take. It used to say
                             "upload the current rate card", and there is no upload: knowledge is
                             submitted as TEXT (`POST /v1/kb/sources` refuses `kind="file"` and
                             `kind="url"`, `apps/api/kb/routes.py:44`) and the console has no file
                             input at all. An operator copying the example would send a client
                             looking for a control that does not exist. */
                          placeholder="e.g. These prices are last year's — send us the current ones and we will put them in"
                        />
                      </label>
                      <div className="flex flex-wrap items-center gap-2">
                        <ActionButton
                          type="submit"
                          variant="danger"
                          status={statusFor(source.id, "reject")}
                          pendingLabel="Rejecting…"
                          successLabel="Rejected"
                          disabled={!kbWrite.allowed || rejectReason.trim().length < 3}
                          waitingFor={waitingFor(source.id, "reject")}
                        >
                          Reject this document
                        </ActionButton>
                        {rejectReason.trim().length < 3 && (
                          <span className="text-meta text-danger">
                            Write the reason in your own words first — it goes on the record.
                          </span>
                        )}
                      </div>
                    </form>
                  )}
                  {selected === source.id && (
                    <div className="mt-3 space-y-2">
                      {preview.error ? (
                        <ProblemNotice error={preview.error} onRetry={() => preview.refetch()} />
                      ) : preview.isLoading ? (
                        <Skeleton rows={2} />
                      ) : !preview.data ? (
                        /* A paused query (offline) is neither loading nor failed, and
                           `?? []` below would have shown an operator an EMPTY source and
                           invited them to approve it on that evidence. */
                        <ProblemNotice
                          error={new Error("The preview did not load.")}
                          onRetry={() => preview.refetch()}
                        />
                      ) : (
                        /* Chunk-by-chunk is how it is reviewed because chunk-by-chunk is
                           how it will be retrieved and read aloud. */
                        preview.data.map((chunk) => (
                          <div key={chunk.idx} className="border-l border-line pl-3 text-meta text-ink-muted">
                            <span className="mr-2 text-ink-faint">#{chunk.idx}</span>
                            {chunk.content}
                            <span className="ml-2 text-ink-faint">({chunk.chars} chars)</span>
                          </div>
                        ))
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState message="Nothing awaiting approval" />
          )}
        </Section>

        {/* What was approved and is not live yet. No button: approving queued the publish
            and the knowledge sweep retries one that did not take (D-951).
            §52: while the approved list is in flight, failed, or paused offline,
            `goingLive` is `[]` — the `?? []` above cannot tell "not answered yet" from "the
            server says none" — so each of those states is drawn rather than left as an
            empty panel. Once the server has said there are none, there is nothing to show. */}
        {approvedQueue.isLoading ? (
          <Section panel headingLevel={3} title="Going live">
            <Skeleton rows={2} />
          </Section>
        ) : approvedQueue.error || !approvedQueue.data ? (
          <Section panel headingLevel={3} title="Going live">
            <ProblemNotice
              error={approvedQueue.error ?? new Error("The approved knowledge did not load.")}
              onRetry={() => approvedQueue.refetch()}
            />
          </Section>
        ) : goingLive.length > 0 ? (
          <Section panel headingLevel={3} title="Going live">
            <p className="text-meta text-ink-muted">
              Approved. These reach every agent of this client on their own. Nothing to
              press.
            </p>
            <ul className={`mt-3 ${HAIRLINE_LIST}`}>
              {goingLive.map((source) => (
                <li key={source.id} className="flex flex-wrap items-center gap-2 py-2.5 text-body">
                  <span className="font-medium text-ink">{source.name}</span>
                  <span className="text-meta text-ink-muted">
                    v{source.version} · {source.chunks} chunks
                  </span>
                </li>
              ))}
            </ul>
          </Section>
        ) : null}
    </div>
  );
}
