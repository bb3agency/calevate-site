"use client";

import { useRouter } from "next/navigation";
import { languageLabel } from "@/lib/languageNames";
import { useState, type ReactNode } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { FIELD, FIELD_HINT, FIELD_LABEL, ProblemNotice, RestrictionNote } from "@/components/ui";
import { StepFlow } from "@/components/console/stepFlow";
import { DIRECTION_COPY, LANGUAGE_NAMES } from "@/lib/agentState";
import { useAgentLanguageChoices } from "@/lib/api/agentLanguages";
import {
  useCreateAgent,
  type Agent,
  type AgentDirection,
  type AgentLanguage,
} from "@/lib/api/agents";
import { useWriteAccess } from "@/lib/api/hooks";
import { useLanes } from "@/lib/api/publishing";
import { useClientRealm, useClientSession } from "@/lib/api/session";
import { useBusinessLanguage } from "@/lib/businessCapabilities";
import { hasKey, lookup } from "@/lib/lookup";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText, noFill } from "@/lib/copilot/types";

import { DIRECTIONS, DirectionPicker } from "../DirectionChoice";
import { CallCapField, ComplianceFloor, callCapProblem } from "./BuildAgentForm";
import { CreatedPanel } from "./CreatedPanel";
import { NameStep, type CreatedAgent } from "./NameStep";
import { NewAgentSteps } from "./NewAgentSteps";
import { NewAgentRail } from "./setupStep";
import { NEW_AGENT } from "../../_ui/copy";
import { AGENT_NAME_MAX_CHARS } from "@/lib/textLimits";

/**
 * NEW AGENT: NAME, VOICE, DONE (founder, 16 Nov 2026). An agent is staff with no script of its
 * own, so no step writes one: step 1 (`NameStep`) creates it, the voice step edits that draft
 * and can be skipped, and the finish gives it a job, an Inbound line or a campaign
 * (`NewAgentSteps`). Choosing which way it calls, or a call limit up front, is one quiet link
 * away and is the flow below.
 */
export function BuildAgent({ slug }: { slug: string }) {
  const [blank, setBlank] = useState(false);
  const [created, setCreated] = useState<CreatedAgent | null>(null);
  if (blank) return <BlankAgentFlow slug={slug} onBack={() => setBlank(false)} />;
  if (created) return <NewAgentSteps slug={slug} agent={created} />;
  return (
    <div className="space-y-6">
      <NewAgentRail current={0} />
      <NameStep slug={slug} onMore={() => setBlank(true)} onCreated={setCreated} />
    </div>
  );
}

/**
 * Build an agent from nothing (D-440) — a short step flow: what it does, what it is called,
 * then check and build.
 *
 * ## What it asks, and what it deliberately does not
 *
 * The four things `lifecycle.create_agent` takes: which way its calls go, a name, the
 * language, and how long one call may run (closed by default, with the standard limit in
 * its closed state). Absent ON PURPOSE:
 *
 * - **No disclosure wording.** `create_agent` writes both sentences from the language
 *   templates with both toggles OFF (D-669), and nothing here can produce an agent with no AI
 *   disclosure on file. The review step states what the agent will be born saying.
 * - **No script.** An agent has none of its own (founder, 16 Nov 2026); what it says is
 *   written on the Inbound line or campaign it is given, which is why "Give it a job" is the
 *   next step once it exists.
 *
 * Direction gets a step of its own because it is the one choice that changes what the agent
 * is; name and language share a step because the language default is right for most
 * owners. A refusal is the API's own problem, on the review step, with the inputs kept.
 */
export function BlankAgentFlow({ slug, onBack }: { slug: string; onBack?: () => void }) {
  const session = useClientSession();
  const languageChoices = useAgentLanguageChoices(session);
  const { href } = useClientRealm();
  const router = useRouter();
  const lanes = useLanes(session);
  const create = useCreateAgent(session);
  // StepFlow's submit button shows the pending state and the refusal sits on its review step;
  // success replaces the flow with the created agent's panel.
  const createFeedback = useActionFeedback(create, { errorDisplay: "inline" });
  /* `org:manage`, the OWNER's permission that the route requires — `agents:write` is
     admin-only and would close this for the person it was built for. */
  const write = useWriteAccess(session, "org:manage", "create an agent");

  const [typedName, setName] = useState<string | null>(null);
  const [direction, setDirectionRaw] = useState<AgentDirection>("inbound");
  // A ready name for the job until the owner types their own (REDESIGN-2: no blank fields).
  const name = typedName ?? DEFAULT_NAME[direction];
  const setDirection = (next: AgentDirection) => setDirectionRaw(next);
  // The business's own main language until the owner picks another.
  const startLanguage = useBusinessLanguage();
  const [picked, setLanguage] = useState<AgentLanguage | null>(null);
  const language = picked ?? startLanguage;
  const [capMinutes, setCapMinutes] = useState("");
  const [created, setCreated] = useState<Agent | null>(null);

  /*
   * THE BUILD-AN-AGENT FORM, DECLARED TO THE SCREEN ASSISTANT.
   *
   * Four loose `useState` scalars, so `apply` is four typed setter calls — the same path
   * every control on this form already takes, and nothing here goes near the DOM (the
   * direction picker is `sr-only` radios inside cards, which is precisely the shape
   * `lib/copilot/dom.ts` exists to warn about).
   *
   * Both enums are narrowed by a LOOKUP rather than a cast, for the reason the language
   * `onChange` beside them already states: `hasKey` is this repo's one way of turning a
   * string into a closed union, so a model naming a language this build does not ship
   * changes nothing instead of putting an unsubmittable value in the control.
   *
   * ## ONCE THE AGENT EXISTS THIS DECLARES THE SUCCESS PANEL, NOT `null`
   *
   * "A launcher over a screen with nothing to fill in is the failure the dock refuses to
   * ship" is right about a screen the assistant cannot SEE, and wrong here: the success
   * panel is exactly where a first-time owner asks "so what happens now" — the gap between
   * "created" and "able to take calls" that this component exists to explain — and the
   * copilot answers it from its read tools plus the facts below. A button that vanishes at
   * the moment of a person's first question teaches the same "it is broken" lesson from the
   * other end.
   *
   * The FIELDS still go away with the form, which is the half that was actually load
   * bearing: nothing is offered to fill, because there is nothing on screen to fill.
   */
  useCopilotSurface(
    created !== null
      ? {
          route: `/c/${slug}/agents/new`,
          title: "Agent created",
          realm: "client",
          fields: [],
          facts: [
            { key: "just_created", label: "An agent was just created on this screen", value: "yes" },
            { key: "agent_id", label: "Its id", value: created.id },
            { key: "agent_name", label: "Its name", value: created.name },
            { key: "agent_direction", label: "What it does", value: created.direction },
            { key: "agent_language", label: "What it speaks", value: created.language_primary },
            { key: "agent_status", label: "Its status", value: created.status },
            {
              key: "agent_published",
              label: "Is it on the calling system yet?",
              value: created.published ? "yes" : "no — it has not been published",
            },
          ],
          apply: noFill,
          // Nothing on the success panel is unsaved — the agent EXISTS. Said explicitly so
          // the assistant can open another screen from here without asking a question that
          // has no subject (D-524, `lib/copilot/unsaved.ts`).
          unsaved: false,
        }
      : {
          route: `/c/${slug}/agents/new`,
          title: "Build an agent",
          realm: "client",
          fields: [
            {
              id: "new-agent-name",
              label: "What do you want to call it?",
              type: "text",
              value: name,
              help: "2-80 characters. Only the client sees it — callers never hear it.",
            },
            {
              id: "new-agent-direction",
              label: "What should it do?",
              type: "select",
              value: direction,
              options: DIRECTIONS.map((option) => ({
                value: option.value,
                label: `${option.label} — ${option.hint}`,
              })),
            },
            {
              id: "new-agent-language",
              label: "What language does it speak?",
              type: "select",
              value: language ?? "",
              options: languageChoices.map(({ value, label }) => ({ value, label })),
            },
            {
              id: "new-agent-cap",
              label: "Longest a single call may run (minutes)",
              type: "number",
              value: capMinutes,
              help: "Blank means the standard limit. It is a safety limit, not a target.",
            },
          ],
          apply: (items) => {
            for (const item of items) {
              const text = asText(item.value);
              if (item.field_id === "new-agent-name") setName(text);
              else if (item.field_id === "new-agent-cap") setCapMinutes(text);
              else if (item.field_id === "new-agent-language" && hasKey(LANGUAGE_NAMES, text)) {
                setLanguage(text);
              } else if (item.field_id === "new-agent-direction") {
                const option = DIRECTIONS.find((row) => row.value === item.value);
                if (option) setDirection(option.value);
              }
            }
          },
          /*
           * IS THERE WORK HERE THAT LEAVING WOULD THROW AWAY? D-524.
           *
           * The assistant can now open another screen, and this is the form D-523 named as
           * the hazard: a half-composed agent, discarded by a move nobody warned about. The
           * SERVER cannot answer it — it is told these four fields exist, never that anybody
           * has touched one — so the screen answers, and the browser asks before it moves.
           *
           * DIRTY IS "DIFFERENT FROM WHAT IT MOUNTED WITH", compared against the same
           * initialisers the `useState` calls above use rather than a second copy of the
           * defaults: a person who opened this screen and typed nothing has nothing to lose,
           * and asking them anyway would train them to click through the question that
           * matters. Declaring it also turns OFF the conservative fallback, which would
           * otherwise ask on this screen every time because it has writable fields.
           */
          unsaved:
            typedName !== null || capMinutes !== "" || direction !== "inbound" || language !== startLanguage,
        },
  );


  if (created) return <CreatedPanel agent={created} slug={slug} />;

  const trimmed = name.trim();
  return (
    <div className="space-y-4">
      <RestrictionNote reason={write.reason} />
      {lanes.error && <ProblemNotice error={lanes.error} onRetry={() => void lanes.refetch()} />}
      <StepFlow
        label="New agent"
        onCancel={() => (onBack ? onBack() : router.push(href(`/c/${slug}/agents`)))}
        cancelLabel={onBack ? "Back" : "Cancel and go back to your agents"}
        submitLabel="Build this agent"
        status={createFeedback.status}
        error={create.error ? <ProblemNotice error={create.error} /> : undefined}
        onSubmit={() => {
          if (!write.allowed || language === null) return;
          create.mutate(
            {
              name: trimmed,
              direction,
              language_primary: language,
              max_call_duration_s: capMinutes.trim() === "" ? null : Number(capMinutes) * 60,
            },
            { onSuccess: (agent) => setCreated(agent) },
          );
        }}
        steps={[
          {
            id: "direction",
            title: "What should it do?",
            hint: NEW_AGENT.directionHint,
            content: <DirectionPicker name="direction" value={direction} onChange={setDirection} />,
          },
          {
            id: "details",
            title: "What is it called, and what does it speak?",
            validate: () =>
              trimmed.length < 2
                ? "Give this agent a name of at least two characters."
                : language === null
                  ? "Its languages are still loading."
                  : callCapProblem(lanes, capMinutes),
            content: (
              <div className="space-y-5">
                <label className="block max-w-sm">
                  <span className={FIELD_LABEL}>Name</span>
                  <input
                    id="new-agent-name"
                    required
                    minLength={2}
                    maxLength={AGENT_NAME_MAX_CHARS}
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    className={FIELD}
                  />
                  <span className={FIELD_HINT}>{NEW_AGENT.nameHint}</span>
                </label>
                <label className="block max-w-sm">
                  <span className={FIELD_LABEL}>Language</span>
                  <select
                    id="new-agent-language"
                    value={language ?? ""}
                    // Narrowed by `hasKey`, never cast: the value is a string and the field
                    // is a closed union.
                    onChange={(event) => {
                      if (hasKey(LANGUAGE_NAMES, event.target.value)) setLanguage(event.target.value);
                    }}
                    className={FIELD}
                  >
                    {languageChoices.map((choice) => (
                      <option key={choice.value} value={choice.value}>
                        {choice.label}
                      </option>
                    ))}
                  </select>
                  <span className={FIELD_HINT}>{NEW_AGENT.languageHint}</span>
                </label>
                <CallCapField lanes={lanes} value={capMinutes} onChange={setCapMinutes} />
              </div>
            ),
          },
        ]}
        review={{
          title: "Check and build",
          content: (
            <div className="space-y-4">
              <dl className="divide-y divide-line border-y border-line text-sm">
                <ReviewRow label="Does">{lookup(DIRECTION_COPY, direction)?.label ?? direction}</ReviewRow>
                <ReviewRow label="Name">{trimmed}</ReviewRow>
                <ReviewRow label="Speaks">{language ? languageLabel(language) : ""}</ReviewRow>
              </dl>
              <ComplianceFloor />
              <p className="text-xs text-ink-muted">{NEW_AGENT.createdOff}</p>
            </div>
          ),
        }}
      />
    </div>
  );
}

/** The name an agent starts with for each job; the owner can change it in the next step. */
const DEFAULT_NAME: Record<AgentDirection, string> = {
  inbound: "Reception",
  outbound: "Outreach",
  both: "Front desk",
};

function ReviewRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-2.5">
      <dt className="text-ink-muted">{label}</dt>
      <dd className="text-right font-medium text-ink">{children}</dd>
    </div>
  );
}
