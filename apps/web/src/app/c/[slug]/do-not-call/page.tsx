"use client";

import { useState } from "react";

import { PageTop } from "@/components/console/pageTop";
import { InOrder, PageColumns, PageStack } from "@/components/console/panel";
import { RestrictionNote, formatCount } from "@/components/ui";
import { DNC_LIST_LIMIT, parsePastedNumbers, useDncList, type DncSource } from "@/lib/api/dnc";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientSession } from "@/lib/api/session";

import { Complaints } from "./Complaints";
import { ConsentPosture } from "./ConsentPosture";
import { useDncCopilot } from "./copilot";
import { NumberField } from "./NumberField";
import { SuppressedList } from "./SuppressedList";
import { DNC_COPY as COPY, DNC_KEPT as KEPT, entriesLabel } from "./copy";

/**
 * Do not call (SEC-COMP §3, hard rule 5): the suppression list the dispatch gate reads on
 * every call, made visible and writable by the client.
 *
 * Checking a number needs only `leads:read`, so every viewer can ask the question people
 * arrive with. Adding and removing need `leads:dispatch`, the authority that causes a call,
 * because suppressing is that decision in the other direction; it is writable in a view-as
 * session, so support can suppress a number with the client on the phone. "May this session
 * write" goes through `useWriteAccess`, so "we could not find out" is said rather than
 * rendered as a missing form.
 */
export default function DoNotCallPage() {
  const session = useClientSession();
  const write = useWriteAccess(session, "leads:dispatch", "add or remove numbers on this list");
  const [paste, setPaste] = useState("");
  const [source, setSource] = useState<DncSource>("manual");
  const parsed = parsePastedNumbers(paste);
  // The list's own read, from the cache. At its ceiling the rows are not a total, so no number is said.
  const listed = useDncList(session).data?.length;
  useDncCopilot({ session, paste, parsed, source, setSource, write });

  return (
    <PageStack>
      {/* The live-check line is the compliance notice (it binds a running campaign too),
          so it stays on screen in its own words under the one-line job. */}
      <PageTop
        summary={
          <>
            <span className="block">
              {COPY.description}
              {listed && listed < DNC_LIST_LIMIT ? (
                <>
                  {" "}
                  <b>{entriesLabel(listed, formatCount(listed))}</b> {COPY.onListNow}
                </>
              ) : null}
            </span>
            <span className="block">{KEPT.liveCheck}</span>
          </>
        }
      />

      <RestrictionNote reason={write.reason} />

      <PageColumns
        mixed
        side={
          <>
            {/* A complaint has a deadline, so it comes before everything else; it shows only
                when one exists. */}
            <InOrder place={1}>
              <Complaints session={session} />
            </InOrder>
            {/* The list names people we must not ring; this says whether anyone with no record
                at all may be rung. */}
            <InOrder place={3}>
              <ConsentPosture session={session} />
            </InOrder>
          </>
        }
      >
        {/* Checking comes first: "did we stop calling this person?" is the question people
            arrive with, and the one thing everyone with access may do. */}
        <InOrder place={2}>
          <NumberField
            session={session}
            value={paste}
            onChange={setPaste}
            parsed={parsed}
            source={source}
            onSourceChange={setSource}
            canAdd={write.allowed}
          />
        </InOrder>
        <InOrder place={4}>
          <SuppressedList session={session} canSuppress={write.allowed} />
        </InOrder>
      </PageColumns>
    </PageStack>
  );
}
