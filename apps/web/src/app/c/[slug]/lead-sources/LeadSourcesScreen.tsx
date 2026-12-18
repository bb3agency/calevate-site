"use client";

import { useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { PRIMARY_BUTTON, ProblemNotice, RestrictionNote } from "@/components/ui";
import { useMe, useWriteAccess } from "@/lib/api/hooks";
import { latestFailure } from "@/lib/api/latestOutcome";
import {
  useCreateLeadSource,
  useIngestActivity,
  useLeadSources,
  useMetaRedrive,
  useMetaSetup,
  useRotateLeadSourceSecret,
  useSetLeadSourceActive,
  useTestWebhook,
  type LeadSource,
  type LeadSourceDryRun,
} from "@/lib/api/leadSources";
import {
  useDropHeldLead,
  useHeldLeads,
  useLeadCalling,
  useReleaseHeldLead,
  useSaveLeadCalling,
} from "@/lib/api/leadCalling";
import { useClientSession } from "@/lib/api/session";

import { AddSourceDrawer } from "./AddSourceDrawer";
import { FieldsDrawer } from "./FieldsDrawer";
import { CallingPlan } from "./CallingPlan";
import { DeliveryLog } from "./DeliveryLog";
import { HeldLeads } from "./HeldLeads";
import { MetaDrawer } from "./MetaDrawer";
import { RotateDrawer } from "./RotateDrawer";
import { SpeedSentence, SpeedToLead } from "./SpeedToLead";
import { SourcesList } from "./SourcesList";
import { TestLeadDrawer } from "./TestLeadDrawer";
import { useLeadSourcesCopilot } from "./copilot";
import { sampleText } from "./testSample";

/**
 * Leads & hours: how new leads are called (one plan for the business, D-716), the leads held
 * for release, where leads come from, and proof that they are arriving.
 *
 * PRIMARY JOB: connect a website form or Meta ads, and see that leads land. The sources
 * are rows; adding one, testing one and Meta's setup each open a drawer over the list, so
 * the list stays the screen. Every test, setup and provisioning route is `org:manage`, and
 * the screen says so once at the top rather than on each control.
 *
 * No `<h1>`: the shell prints "Leads & hours".
 */
export function LeadSourcesScreen() {
  const session = useClientSession();
  const sources = useLeadSources(session);
  const activity = useIngestActivity(session);
  const create = useCreateLeadSource(session);
  const rotate = useRotateLeadSourceSecret(session);
  const setActive = useSetLeadSourceActive(session);
  const test = useTestWebhook(session);
  const metaSetup = useMetaSetup(session);
  const redrive = useMetaRedrive(session);
  const write = useWriteAccess(
    session,
    "org:manage",
    "change how leads are called or set up a lead source",
  );
  const plan = useLeadCalling(session);
  const savePlan = useSaveLeadCalling(session);
  const held = useHeldLeads(session);
  const release = useReleaseHeldLead(session);
  const drop = useDropHeldLead(session);
  // The timing reads calls, so it shows only to a member who may read them.
  const me = useMe(session);
  const readsCalls = me.data?.permissions.includes("calls:read") === true;

  /*
   * Each action's state is drawn on its own button. Every one of them also has a place on
   * the screen for its refusal (a drawer's notice, the plan's notice, the held-leads card,
   * the notice above the sources), so failures stay inline rather than toasted twice. The
   * two whose result lands where the person is not looking get a toast: a held lead leaves
   * the list, and a source switched off or on can be switched back from the toast.
   */
  const createFeedback = useActionFeedback(create, { errorDisplay: "inline" });
  const rotateFeedback = useActionFeedback(rotate, { errorDisplay: "inline" });
  const setActiveFeedback = useActionFeedback(setActive, {
    errorDisplay: "inline",
    successToast: (_out, vars) => (vars.active ? "Lead source switched on" : "Lead source switched off"),
    successDescription: (_out, vars) =>
      vars.active ? "New leads from it are taken in again." : "New leads from it are turned away for now.",
    undo: (_out, vars) => setActive.mutate({ webhookId: vars.webhookId, active: !vars.active }),
  });
  const testFeedback = useActionFeedback(test, { errorDisplay: "inline" });
  // The setup is read when the drawer opens; the drawer's skeleton and notice show its state.
  useActionFeedback(metaSetup, { errorDisplay: "inline" });
  const redriveFeedback = useActionFeedback(redrive, { errorDisplay: "inline" });
  const savePlanFeedback = useActionFeedback(savePlan, { errorDisplay: "inline" });
  const releaseFeedback = useActionFeedback(release, {
    errorDisplay: "inline",
    successToast: "Call booked",
    successDescription: "Calling now, or when you next open.",
  });
  const dropFeedback = useActionFeedback(drop, {
    errorDisplay: "inline",
    successToast: "Not calling this lead",
    successDescription: "It is off the waiting list and stays in Leads.",
  });

  const [adding, setAdding] = useState(false);
  const [rotating, setRotating] = useState<LeadSource | null>(null);
  const [editingFields, setEditingFields] = useState<LeadSource | null>(null);
  const [testSourceId, setTestSourceId] = useState("");
  const [metaSourceId, setMetaSourceId] = useState("");
  const [payloadText, setPayloadText] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [result, setResult] = useState<LeadSourceDryRun | null>(null);

  const items = sources.data?.items ?? [];
  const testSource = items.find((item) => item.id === testSourceId) ?? null;
  const metaSource = items.find((item) => item.id === metaSourceId) ?? null;

  /** Runs the dry run on `text`; a sample that is not a JSON object never leaves the page. */
  const runTest = (sourceId: string, text: string) => {
    setJsonError(null);
    setResult(null);
    let payload: unknown;
    try {
      payload = JSON.parse(text);
    } catch {
      setJsonError("That isn't valid JSON. Check quotes, commas and braces.");
      return;
    }
    if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
      setJsonError("Use a JSON object, like the example.");
      return;
    }
    test.mutate({ webhookId: sourceId, payload }, { onSuccess: setResult });
  };

  /** Opening a source's test sends its own sample at once: a test is one press. */
  const openTest = (source: LeadSource) => {
    const text = sampleText(source);
    test.reset();
    setTestSourceId(source.id);
    setPayloadText(text);
    runTest(source.id, text);
  };

  const closeTest = () => {
    setTestSourceId("");
    setResult(null);
    setJsonError(null);
    test.reset();
  };

  /** Opening Meta's setup reads it; both results reset so nothing carries across sources. */
  const openMeta = (sourceId: string) => {
    metaSetup.reset();
    redrive.reset();
    setMetaSourceId(sourceId);
    if (sourceId && write.allowed) metaSetup.mutate(sourceId);
  };

  useLeadSourcesCopilot({
    sources,
    activity,
    testSourceId,
    setTestSourceId: (id) => {
      const source = items.find((item) => item.id === id);
      if (source) openTest(source);
    },
    metaSourceId,
    setMetaSourceId: openMeta,
    payloadText,
    jsonError,
    result,
    write,
  });

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            How leads from your forms and ads get called.
            {readsCalls ? <SpeedSentence session={session} /> : null}
          </>
        }
        actions={
          <button
            type="button"
            onClick={() => setAdding(true)}
            disabled={!write.allowed}
            title={write.reason ?? undefined}
            className={PRIMARY_BUTTON}
          >
            Add source
          </button>
        }
      />
      <Panel className="empty:hidden">
        <RestrictionNote reason={write.reason} />
      </Panel>

      {/* The proof that leads are called at once, then what needs a decision, then the
          sources, then the settings folded into rows: the five-part plan used to fill a
          phone screen before any source showed. */}
      {readsCalls ? <SpeedToLead session={session} /> : null}

      <HeldLeads
        held={held}
        holding={plan.data?.after_hours === "hold"}
        canWrite={write.allowed}
        statusOf={(id, action) => {
          const [mutation, feedback] = action === "release" ? [release, releaseFeedback] : [drop, dropFeedback];
          return mutation.variables === id ? feedback.status : "idle";
        }}
        actionError={latestFailure(release, drop)}
        onRelease={releaseFeedback.run}
        onDrop={dropFeedback.run}
      />

      <Section panel title="Where leads come from">
        <div className="space-y-3">
          {setActive.error != null && <ProblemNotice error={setActive.error} />}
          <SourcesList
            sources={sources}
            activity={activity.data}
            canWrite={write.allowed}
            busy={setActiveFeedback.status === "pending"}
            onToggle={(item) => setActiveFeedback.run({ webhookId: item.id, active: !item.active })}
            onTest={openTest}
            onRotate={setRotating}
            onFields={setEditingFields}
            onMeta={(item) => openMeta(item.id)}
            onAdd={write.allowed ? () => setAdding(true) : undefined}
          />
        </div>
      </Section>

      <CallingPlan
        plan={plan}
        canWrite={write.allowed}
        refusal={write.reason}
        saveStatus={savePlanFeedback.status}
        saveError={savePlan.error}
        savedAgents={savePlan.data?.agents_updated ?? null}
        onSave={(next) => savePlanFeedback.run(next)}
      />

      <DeliveryLog activity={activity} />

      <AddSourceDrawer
        open={adding}
        onClose={() => setAdding(false)}
        create={create}
        createStatus={createFeedback.status}
        canWrite={write.allowed}
      />
      {editingFields && (
        <FieldsDrawer source={editingFields} session={session} onClose={() => setEditingFields(null)} />
      )}
      <RotateDrawer
        source={rotating}
        onClose={() => setRotating(null)}
        rotate={rotate}
        rotateStatus={rotateFeedback.status}
      />
      <TestLeadDrawer
        source={testSource}
        onClose={closeTest}
        test={test}
        testStatus={testFeedback.status}
        payloadText={payloadText}
        onPayloadText={(next) => {
          // An edit retracts the verdict: it was about the sample as it was.
          setPayloadText(next);
          setResult(null);
          setJsonError(null);
          test.reset();
        }}
        jsonError={jsonError}
        result={result}
        onRun={() => testSource && runTest(testSource.id, payloadText)}
      />
      <MetaDrawer
        source={metaSource}
        onClose={() => openMeta("")}
        metaSetup={metaSetup}
        redrive={redrive}
        redriveStatus={redriveFeedback.status}
        activity={activity}
        canWrite={write.allowed}
        refusal={write.reason}
      />
    </PageStack>
  );
}
