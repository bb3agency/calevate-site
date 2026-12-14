"use client";

import { useState } from "react";
import Link from "next/link";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Field } from "@/components/arc/field";
import { useFormValidation } from "@/components/formValidation";
import { ModalDialog } from "@/components/modalDialog";
import {
  FIELD,
  NoticeBox,
  ProblemNotice,
  type NoticeTone,
  RestrictionNote,
  SECONDARY_BUTTON,
  SECONDARY_BUTTON_SM,
  formatIST,
} from "@/components/ui";
import { Panel } from "@/components/console/panel";
import { Section, TEXT_ACTION } from "@/components/console/section";
import {
  useLeadCallPermission,
  useRecordCallConsent,
  type LeadCallPermission as Permission,
  type RecordCallConsent,
} from "@/lib/api/callConsent";
import { useWriteAccess } from "@/lib/api/hooks";
import type { Session } from "@/lib/api/client";

/** A call with this person, to say which one they agreed on. */
export type LeadCall = { id: string; at: string };

type Source = RecordCallConsent["source"];
type Proof = { key: string; label: string; placeholder: string };

/** How a person can say yes, and the proof the record keeps for each. Staff cannot say it for them. */
const WAYS: { source: Source; label: string; proof: Proof[] }[] = [
  {
    source: "inbound_call_verbal",
    label: "On a call",
    proof: [{ key: "transcript_span", label: "When in the call", placeholder: "02:14" }],
  },
  {
    source: "web_form_optin",
    label: "On your website form",
    proof: [
      { key: "form_reference", label: "Which form", placeholder: "Enquiry form" },
      { key: "notice_version", label: "Wording they agreed to", placeholder: "Version or date" },
    ],
  },
  {
    source: "offline_form_optin",
    label: "On a signed paper form",
    proof: [{ key: "document_reference", label: "Form number", placeholder: "REG-2026-0481" }],
  },
  {
    source: "whatsapp_inbound_message",
    label: "In a WhatsApp message",
    proof: [{ key: "message_id", label: "Message ID", placeholder: "wamid…" }],
  },
];

/** What stands now, in one line, and whether a recorded yes would change it. */
export function permissionWords(
  held: Permission,
  now: number = Date.now(),
): { text: string; mayRecord: boolean } | null {
  if (held.do_not_call) return { text: "On your do-not-call list. Never called.", mayRecord: false };
  const ended = held.expires_at !== null && Date.parse(held.expires_at) <= now;
  if (held.status === "granted" && held.expires_at !== null && ended)
    return { text: `Their permission ended ${formatIST(held.expires_at)}.`, mayRecord: true };
  if (held.status === "granted")
    return { text: `Agreed to calls${held.captured_at ? `, ${formatIST(held.captured_at)}` : ""}`, mayRecord: false };
  if (held.status === "declined" || held.status === "withdrawn")
    return { text: "Said no to calls. Not called.", mayRecord: true };
  if (held.permission_needed)
    return { text: "No permission yet. You call only people who agreed.", mayRecord: true };
  return null;
}

/** Green: they may be called. Red: they may not. Amber: nobody has their yes today. */
function permissionTone(held: Permission, mayRecord: boolean): NoticeTone {
  if (held.do_not_call || held.status === "declined" || held.status === "withdrawn") return "stop";
  return mayRecord ? "warn" : "ok";
}

/**
 * Whether this person agreed to be called, and the place to record that they did. Shown when
 * it decides something: a person nobody asked, on an account that calls anyone, has no line.
 */
export function LeadCallPermission({
  session,
  leadId,
  phone,
  calls,
  doNotCallHref,
}: {
  session: Session;
  leadId: string;
  phone: string;
  calls: LeadCall[];
  doNotCallHref: string;
}) {
  const held = useLeadCallPermission(session, leadId);
  const write = useWriteAccess(session, "leads:dispatch", "record that someone agreed to calls");
  const [open, setOpen] = useState(false);

  if (held.error)
    return (
      <Panel>
        <ProblemNotice
          what="Their permission to be called did not load."
          error={held.error}
          onRetry={() => void held.refetch()}
        />
      </Panel>
    );
  const words = held.data ? permissionWords(held.data) : null;
  if (!words || !held.data) return null;

  return (
    <Section panel title="Permission to call">
      <div className="space-y-3">
        <NoticeBox
          tone={permissionTone(held.data, words.mayRecord)}
          title={words.text}
          action={
            words.mayRecord ? (
              <button type="button" className={SECONDARY_BUTTON_SM} disabled={!write.allowed} onClick={() => setOpen(true)}>
                They agreed
              </button>
            ) : held.data.do_not_call ? (
              <Link href={doNotCallHref} className={TEXT_ACTION}>
                Do-not-call list
              </Link>
            ) : undefined
          }
        />
        {words.mayRecord ? <RestrictionNote reason={write.reason} /> : null}
      </div>
      {open ? (
        <RecordDialog
          session={session}
          leadId={leadId}
          phone={phone}
          calls={calls}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </Section>
  );
}

function RecordDialog({
  session,
  leadId,
  phone,
  calls,
  onClose,
}: {
  session: Session;
  leadId: string;
  phone: string;
  calls: LeadCall[];
  onClose: () => void;
}) {
  const record = useRecordCallConsent(session, leadId);
  const feedback = useActionFeedback(record, {
    errorDisplay: "inline",
    successToast: "Saved. You can call them.",
  });
  // A spoken yes is proved by its call, so with no call there is nothing to name.
  const ways = calls.length > 0 ? WAYS : WAYS.filter((way) => way.source !== "inbound_call_verbal");
  const [source, setSource] = useState<Source>(ways[0].source);
  const [callId, setCallId] = useState(calls[0]?.id ?? "");
  const [proof, setProof] = useState<Record<string, string>>({});
  const valid = useFormValidation();
  const way = ways.find((each) => each.source === source) ?? ways[0];
  const spoken = way.source === "inbound_call_verbal";

  const submit = () =>
    record.mutate(
      {
        phone,
        status: "granted",
        source: way.source,
        call_id: spoken ? callId : null,
        evidence: Object.fromEntries(way.proof.map(({ key }) => [key, (proof[key] ?? "").trim()])),
      },
      { onSuccess: onClose },
    );

  return (
    <ModalDialog
      title="They agreed to calls"
      description={<p>What they said, and where. Keep it as your proof.</p>}
      onClose={onClose}
      actions={
        <>
          <button type="button" className={SECONDARY_BUTTON} onClick={onClose}>
            Cancel
          </button>
          <ActionButton type="submit" form="call-permission" status={feedback.status} successLabel="Saved">
            Save
          </ActionButton>
        </>
      }
    >
      <form id="call-permission" className="mt-4 space-y-4" noValidate onSubmit={valid.onSubmit(submit)}>
        <Field label="How did they agree?">
          {(control) => (
            <select
              {...control}
              className={FIELD}
              value={way.source}
              onChange={(event) => {
                setSource(event.target.value as Source);
                setProof({});
              }}
            >
              {ways.map((each) => (
                <option key={each.source} value={each.source}>
                  {each.label}
                </option>
              ))}
            </select>
          )}
        </Field>
        {spoken ? (
          <Field label="Which call?">
            {(control) => (
              <select {...control} className={FIELD} value={callId} onChange={(event) => setCallId(event.target.value)}>
                {calls.map((call) => (
                  <option key={call.id} value={call.id}>
                    {formatIST(call.at)}
                  </option>
                ))}
              </select>
            )}
          </Field>
        ) : null}
        {way.proof.map((field) => (
          <Field key={field.key} label={field.label} error={valid.message(field.key)}>
            {(control) => (
              <input
                {...valid.field(field.key, "Fill this in. It is the proof.")}
                {...control}
                className={FIELD}
                value={proof[field.key] ?? ""}
                placeholder={field.placeholder}
                maxLength={200}
                autoComplete="off"
                required
                onChange={(event) => setProof((prev) => ({ ...prev, [field.key]: event.target.value }))}
              />
            )}
          </Field>
        ))}
        {record.error ? <ProblemNotice error={record.error} /> : null}
      </form>
    </ModalDialog>
  );
}
