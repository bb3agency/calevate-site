"use client";

import { useState } from "react";

import { Drawer } from "@/components/console/drawer";
import { useActionFeedback } from "@/components/arc/feedback";
import { PageTop } from "@/components/console/pageTop";
import { InOrder, PageColumns, PageStack } from "@/components/console/panel";
import { PRIMARY_BUTTON, RestrictionNote, SECONDARY_BUTTON } from "@/components/ui";
import { useDeletionRequests } from "@/lib/api/dataRights";
import { useLogRightsRequest, useRightsDesk } from "@/lib/api/compliancePack";
import { useActAccess, useWriteAccess } from "@/lib/api/hooks";
import { Term } from "@/lib/glossary";
import { useClientSession } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { useSubjectExportAccess } from "./access";
import { Erasure } from "./Erasure";
import { Register } from "./Register";
import { RememberedCallers } from "./RememberedCallers";
import { LogForm, RightsDesk } from "./RightsDesk";
import { SubjectExport } from "./SubjectExport";
import { WhyTip } from "../agreements/_ui/WhyTip";
import { DATA_RIGHTS_COPY as COPY } from "./copy";
import { DESK_COPY } from "./deskCopy";

/**
 * Data rights (DPDP §11, SEC-COMP §4): the two requests a data principal can make of a
 * client, and the certificate that answers the second. The register is the page; exporting
 * and erasing are tasks that open in a drawer, each with its consequences stated above
 * its control (`SubjectExport.tsx`, `Erasure.tsx`, `Register.tsx`).
 */
export default function DataRightsPage() {
  const session = useClientSession();
  // The same read `Register` makes, served from cache; read here so the one copilot
  // declaration (below) covers every state, including loading and failed.
  const requests = useDeletionRequests(session);
  const desk = useRightsDesk(session);
  const [task, setTask] = useState<"export" | "erase" | null>(null);
  const [logging, setLogging] = useState(false);
  // Held here, not in the form: the drawer closes on success and unmounts the form, and
  // "Logged" is said after it has gone.
  const log = useLogRightsRequest(session);
  useActionFeedback(log, { errorDisplay: "inline", successToast: "Logged" });
  const exportAccess = useSubjectExportAccess(session);
  // The same act check the erasure form makes (D-587): `org:manage` alone would arm the
  // button for a view-as operator and let the typed ERASE end in a 403.
  const eraseAccess = useActAccess(session, "org:manage", "compliance.erasure_request", "file an erasure request");
  const deskAccess = useWriteAccess(session, "org:manage", "log a customer's request");

  // Neither phone box is declared: both act on a named person, with a statutory clock and
  // no undo. The register is declared as counts only, and "could not read the register"
  // is carried into the fact rather than flattened into "nobody asked" (§52).
  useCopilotSurface({
    route: "/c/{slug}/data-rights",
    title: "Data rights",
    realm: "client",
    fields: [],
    facts: [
      {
        key: "desk",
        label: "Customer data requests (the 90-day desk)",
        value: desk.data
          ? `${desk.data.open} open, ${desk.data.due_soon} due soon, ${desk.data.overdue} overdue`
          : desk.error
            ? "the desk failed to load — this is NOT evidence that nobody has asked"
            : "still loading",
      },
      {
        key: "state",
        label: "What is on screen",
        value: requests.data
          ? "the erasure register below has loaded"
          : requests.error
            ? "the register failed to load — this is NOT evidence that nobody has asked to be erased"
            : "still loading",
      },
      ...(requests.data
        ? [
            { key: "requests_total", label: "Erasure requests on the register", value: String(requests.data.length) },
            {
              key: "requests_pending",
              label: "Of those, still running",
              value: String(requests.data.filter((request) => request.status === "pending").length),
            },
            {
              key: "requests_completed",
              label: "Of those, completed",
              value: String(requests.data.filter((request) => request.status === "completed").length),
            },
            {
              key: "requests_with_certificate",
              label: "Requests with an erasure certificate on file",
              value: String(requests.data.filter((request) => request.has_certificate).length),
            },
          ]
        : []),
    ],
    apply: noFill,
  });

  return (
    <PageStack>
      <PageTop
        summaryPending={desk.isLoading}
        summary={
          <span className="inline-flex flex-wrap items-center gap-x-1">
            {COPY.description}
            {/* Only counts the server sent: "0 overdue" over a failed read is a legal claim. */}
            {desk.data && desk.data.items.length > 0 ? (
              <b>{DESK_COPY.counts(desk.data.open, desk.data.due_soon, desk.data.overdue)}</b>
            ) : null}
            <WhyTip about="data rights" label="Why?" className="-my-2.5">
              <p>{COPY.roleWhy}</p>
              <p>
                You are the <Term id="dataFiduciary" />.
              </p>
            </WhyTip>
          </span>
        }
        actions={
          <>
            <button
              type="button"
              onClick={() => setTask("export")}
              disabled={!exportAccess.allowed}
              title={exportAccess.reason ?? undefined}
              className={SECONDARY_BUTTON}
            >
              {COPY.exportButton}
            </button>
            {/* Never styled like the primary beside it: this one cannot be undone. */}
            <button
              type="button"
              onClick={() => setTask("erase")}
              disabled={!eraseAccess.allowed}
              title={eraseAccess.reason ?? undefined}
              className={`${SECONDARY_BUTTON} enabled:text-danger`}
            >
              {COPY.eraseButton}
            </button>
            <button
              type="button"
              className={PRIMARY_BUTTON}
              onClick={() => {
                if (!log.isPending) log.reset();
                setLogging(true);
              }}
              disabled={!deskAccess.allowed}
              title={deskAccess.reason ?? undefined}
            >
              {DESK_COPY.log}
            </button>
          </>
        }
      />

      <RestrictionNote reason={exportAccess.reason} />
      {eraseAccess.reason !== exportAccess.reason && <RestrictionNote reason={eraseAccess.reason} />}

      <PageColumns
        mixed
        side={
          <InOrder place={2}>
            <RememberedCallers session={session} />
          </InOrder>
        }
      >
        <InOrder place={1}>
          <RightsDesk
            session={session}
            canWrite={deskAccess.allowed}
            writeReason={deskAccess.reason}
            onExport={() => setTask("export")}
            onErase={() => setTask("erase")}
          />
        </InOrder>
        <InOrder place={3}>
          <Register session={session} />
        </InOrder>
      </PageColumns>

      <Drawer open={logging} onClose={() => setLogging(false)} title={DESK_COPY.log} width="md">
        <LogForm log={log} onDone={() => setLogging(false)} />
      </Drawer>
      <Drawer open={task === "export"} onClose={() => setTask(null)} title={COPY.exportButton} width="md">
        <SubjectExport session={session} />
      </Drawer>
      <Drawer
        open={task === "erase"}
        onClose={() => setTask(null)}
        title={COPY.eraseButton}
        width="md"
      >
        {/* Filing does not answer a desk row: the server answers it when the erasure
            completes, so the 90-day clock keeps running while the data is still held. */}
        <Erasure session={session} onFiled={() => setTask(null)} />
      </Drawer>
    </PageStack>
  );
}
