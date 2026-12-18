"use client";

/**
 * SETTING UP OR CHANGING ONE ACTION — the guided form for every job except booking.
 *
 * What a client needs is up front: which service (when a job offers more than one), the
 * job's own settings (`KindFields.tsx`) and the account it uses. The machine half — the
 * action's `name`, what the agent is told, the values it collects and what
 * it says while it works — is derived (`jobs.ts`) and sits under Advanced, closed, with
 * the fact in its subtitle. A custom API opens Advanced, because there the values ARE the
 * job (REDESIGN-2). The wire body is unchanged.
 */

import { useCallback, useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { ServiceLogo } from "@/components/console/serviceLogo";
import { SettingRows } from "@/components/console/settingRow";
import { useFormValidation } from "@/components/formValidation";
import { Why } from "@/components/why";
import { Disclosure, FIELD, FIELD_HINT, FIELD_LABEL, ProblemNotice } from "@/components/ui";
import {
  useCreateAction,
  useUpdateAction,
  type ActionTool,
  type ActionToolInput,
} from "@/lib/api/actions";
import { useAgent } from "@/lib/api/agents";
import type { Session } from "@/lib/api/client";

import { AccountRow } from "./AccountRow";
import { DEFAULT_INSTRUCTIONS, NAME_BASE, defaultParams, uniqueName } from "./jobs";
import { KindFields, buildConfig, initialDraft, type KindDraft } from "./KindFields";
import { ParamEditor } from "./ParamEditor";
import { credentialKindFor, fromParam, toParam, type DraftParam, type Kind, type Provider } from "./params";

const DEFAULT_PROVIDER: Partial<Record<Kind, Provider>> = {
  whatsapp: "aisensy",
  calendar: "google",
  payment_link: "razorpay",
  crm: "zoho",
  caller_lookup: "zoho",
};

/** Which providers a kind offers, in the order shown. */
const PROVIDER_CHOICES: Partial<Record<Kind, { value: Provider; label: string }[]>> = {
  whatsapp: [
    { value: "aisensy", label: "AiSensy" },
    { value: "meta_cloud", label: "WhatsApp Cloud API" },
    { value: "interakt", label: "Interakt" },
  ],
  crm: [
    { value: "zoho", label: "Zoho CRM" },
    { value: "hubspot", label: "HubSpot" },
  ],
  caller_lookup: [
    { value: "zoho", label: "Zoho CRM" },
    { value: "hubspot", label: "HubSpot" },
    { value: "sheet", label: "A Google Sheet" },
    { value: "api", label: "Your own API" },
  ],
};

const NAME_PATTERN = "[a-zA-Z][a-zA-Z0-9_]{2,39}";

export function ActionForm({
  kind,
  agentId,
  session,
  onDone,
  onSaved,
  existing,
  takenNames = [],
}: {
  kind: Kind;
  agentId: string;
  session: Session;
  onDone: () => void;
  /** After a successful save, before `onDone` (the orchestrator switches actions on). */
  onSaved?: () => void;
  /** The stored action this form edits; absent, it creates a new one. */
  existing?: ActionTool;
  /** Names other actions on this agent already use, so a derived name never collides. */
  takenNames?: readonly string[];
}) {
  const create = useCreateAction(session, agentId);
  const update = useUpdateAction(session, agentId);
  const createFeedback = useActionFeedback(create, { errorDisplay: "inline" });
  const updateFeedback = useActionFeedback(update, { errorDisplay: "inline" });
  const save = existing ? update : create;
  const saveStatus = existing ? updateFeedback.status : createFeedback.status;
  const valid = useFormValidation();
  const choices = PROVIDER_CHOICES[kind];
  const [provider, setProvider] = useState<Provider>(
    choices?.find((c) => c.value === existing?.provider)?.value ?? DEFAULT_PROVIDER[kind] ?? "custom",
  );
  const base = kind === "calendar" ? "calendar_step" : NAME_BASE[kind];
  const [name, setName] = useState(existing?.name ?? uniqueName(base, takenNames));
  const [description, setDescription] = useState(
    existing?.description ?? (kind === "calendar" ? "" : DEFAULT_INSTRUCTIONS[kind]),
  );
  // Not a choice: a new action runs during the call (after-call work is a Follow-up), and
  // an older after-call one keeps its trigger until its owner moves it.
  const trigger = existing?.trigger === "after_call" ? "after_call" : "during_call";
  const [preCall, setPreCall] = useState(existing?.pre_call_message ?? "");
  const [credentialId, setCredentialId] = useState(existing?.credential_id ?? "");
  const [params, setParams] = useState<DraftParam[]>(() =>
    existing ? existing.params.map(fromParam) : defaultParams(kind, provider),
  );
  const [draft, setDraft] = useState<KindDraft>(() => initialDraft(kind, existing));
  const pickCredential = useCallback((id: string) => setCredentialId(id), []);
  // The details this agent captures, which "From the lead" can read by label.
  const capturedFields = useAgent(session, agentId).data?.extraction_fields ?? null;

  const credentialKind = credentialKindFor(kind, provider);
  const fills = params.map((p) => p.name).filter(Boolean);
  const advancedFact = [
    `Named ${name || "—"}`,
    fills.length ? `fills ${fills.join(", ")}` : null,
    trigger === "after_call" ? "runs after the call" : "runs during the call",
  ]
    .filter(Boolean)
    .join(" · ");

  // The server refuses a save with no account where one is required
  // (`action_credential_required`), so the button waits for one instead of failing.
  const accountOptional = kind === "custom_api" || provider === "api";
  const accountMissing =
    credentialKind !== null &&
    !accountOptional &&
    !(credentialKind === "google_sheets" ? draft.sheet_credential : credentialId);
  const whatsappMissing = kind === "payment_link" && !draft.msg_credential_id;
  const waitingFor =
    accountMissing || whatsappMissing ? (
      <>
        {whatsappMissing && !accountMissing ? "Choose a WhatsApp account first." : "Choose an account first."}{" "}
        <Why inline>
          Your agent uses this account to do the job. Connect one on Integrations if none is listed.
        </Why>
      </>
    ) : null;

  function buildBody(): ActionToolInput {
    const needsProvider = kind !== "custom_api" && kind !== "sheets";
    return {
      kind,
      provider: needsProvider ? provider : null,
      name,
      description,
      trigger,
      pre_call_message: preCall || null,
      // A sheet's Google account is chosen with the spreadsheet itself.
      credential_id: (credentialKind === "google_sheets" ? draft.sheet_credential : credentialId) || null,
      params: params.map(toParam),
      config: buildConfig(kind, provider, draft, params),
    };
  }

  return (
    <form
      className="min-w-0"
      noValidate
      onSubmit={valid.onSubmit(() => {
        const body = buildBody();
        const done = () => {
          onSaved?.();
          onDone();
        };
        if (existing) update.mutate({ toolId: existing.id, body }, { onSuccess: done });
        else create.mutate(body, { onSuccess: done });
      })}
    >
      <Section
        headingLevel={3}
        title={existing ? "Change the settings" : "Set it up"}
      >
        <div className="space-y-4">
          {choices ? (
            <label className="block">
              <span className={FIELD_LABEL}>{kind === "caller_lookup" ? "Look the caller up in" : "Using"}</span>
              {/* The logo sits inside the field, so this select spans the form like the fields under it. */}
              <span className="relative mt-1 block">
              <ServiceLogo
                service={provider}
                className="pointer-events-none absolute top-1/2 left-2.5 h-5 w-5 -translate-y-1/2"
              />
              <select
                className={`${FIELD} mt-0 pl-9`}
                value={provider}
                onChange={(e) => {
                  const next = e.target.value as Provider;
                  // Values still at the old service's defaults follow the new service.
                  if (!existing && JSON.stringify(params) === JSON.stringify(defaultParams(kind, provider))) {
                    setParams(defaultParams(kind, next));
                  }
                  setProvider(next);
                  setCredentialId("");
                }}
              >
                {choices.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
              </span>
            </label>
          ) : null}

          <KindFields kind={kind} provider={provider} draft={draft} onChange={setDraft} session={session} valid={valid} />

          {credentialKind && credentialKind !== "google_sheets" ? (
            <SettingRows className="border-y border-line">
              <AccountRow
                label="Account"
                kind={credentialKind}
                value={credentialId}
                onChange={pickCredential}
                session={session}
                optional={accountOptional}
              />
            </SettingRows>
          ) : null}
        </div>

        <Disclosure
          variant="inline"
          headingLevel={4}
          title="Advanced"
          defaultOpen={kind === "custom_api" && !existing}
          className="mt-3"
        >
          <p className="mb-3 text-meta text-ink-muted">{advancedFact}</p>
          <div className="space-y-3">
            <div>
              <label className="block">
                <span className={FIELD_LABEL}>What your agent is told</span>
                <textarea
                  {...valid.field("description", "Say when your agent should do this.")}
                  className={FIELD}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  rows={2}
                  minLength={10}
                  required
                />
              </label>
              {valid.error("description")}
              <span className={FIELD_HINT}>Your agent decides when to do this from these words alone.</span>
            </div>
            {kind !== "caller_lookup" ? (
              <ParamEditor params={params} onChange={setParams} fields={capturedFields} />
            ) : null}
            <div className="flex flex-wrap gap-3">
              <label className="block flex-1 sm:min-w-[12rem]">
                <span className={FIELD_LABEL}>What your agent says while it works</span>
                <input
                  className={FIELD}
                  value={preCall}
                  maxLength={200}
                  onChange={(e) => setPreCall(e.target.value)}
                  placeholder="One moment, let me check."
                />
              </label>
            </div>
            <div>
              <label className="block max-w-sm">
                <span className={FIELD_LABEL}>Name (for your developer)</span>
                <input
                  {...valid.field("name", "Give this action a name.")}
                  className={FIELD}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  pattern={NAME_PATTERN}
                  required
                />
              </label>
              {valid.error("name")}
            </div>
          </div>
        </Disclosure>

        {save.isError ? (
          <div className="mt-4">
            <ProblemNotice error={save.error} />
          </div>
        ) : null}
        {/* The button's waiting reason (its sibling <p>) takes a line of its own under the pair. */}
        <div className="mt-6 flex flex-wrap items-center justify-end gap-x-5 gap-y-2 [&>p]:basis-full [&>p]:text-right">
          <button type="button" className={TEXT_ACTION} onClick={onDone}>
            Cancel
          </button>
          <ActionButton
            type="submit"
            status={saveStatus}
            successLabel={existing ? "Saved" : "Turned on"}
            waitingFor={waitingFor}
          >
            {existing ? "Save changes" : "Turn it on"}
          </ActionButton>
        </div>
      </Section>
    </form>
  );
}
