"use client";

/**
 * The connected WhatsApp account's message templates: WHYB Voice's four standard ones in
 * Telugu, Hindi and English, and the owner's own (D-784).
 *
 * Every in-call WhatsApp is a template, and Meta reviews each one before it can be sent, in
 * "up to 24 hours". The list says each template's state in words; the form checks Meta's
 * rules a person can fix before Meta sees them (blanks numbered in order, none at the very
 * start or end, an example for each) and shows the message as the customer will read it.
 */

import { useId, useMemo, useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { RadioGroup } from "@/components/arc/radio-group";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { FieldMessage } from "@/components/formValidation";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
} from "@/components/ui";
import { Why } from "@/components/why";
import { useAgentLanguages } from "@/lib/api/agentLanguages";
import type { Session } from "@/lib/api/client";
import { lookup } from "@/lib/lookup";
import { useVerticalExamples } from "@/lib/useVerticalExamples";
import {
  PURPOSE_LABELS,
  TEMPLATE_REVIEW_HOURS,
  fillTemplate,
  rejectionReason,
  templateBlanks,
  templateLanguageLabel,
  templateLanguages,
  templateNameFrom,
  templateState,
  useCreateTemplate,
  useFinishWhatsApp,
  useWhatsAppTemplates,
  type WhatsAppAccount,
  type WhatsAppTemplate,
} from "@/lib/api/whatsapp";

function titleOf(t: WhatsAppTemplate): string {
  return lookup(PURPOSE_LABELS, t.purpose) ?? t.name.replaceAll("_", " ");
}

/** "Edge" in Meta's sense: a blank as the very first or very last thing in the message. */
export function blankAtEdge(body: string): boolean {
  const text = body.trim();
  return /^\{\{\s*\d+\s*\}\}/.test(text) || /\{\{\s*\d+\s*\}\}[\s.!?।]*$/.test(text);
}

/** A numbered blank missing a bracket — `{1}`, `{{1}`, `{1}}` — which is not a blank at all
 * (`whatsapp/templates._HALF_BLANK_RE`, the server's mirror of this). */
export function halfBlank(body: string): boolean {
  const rest = body.replace(/\{\{\s*\d+\s*\}\}/g, "");
  return /\{\s*\d+\s*\}|\{\{\s*\d+|\d+\s*\}\}/.test(rest);
}

/** Blanks must run 1, 2, 3… with none skipped. */
export function blanksInOrder(body: string): boolean {
  return templateBlanks(body).every((n, i) => n === i + 1);
}

export function Templates({
  session,
  account,
  canWrite,
}: {
  session: Session;
  account: WhatsAppAccount;
  canWrite: boolean;
}) {
  const templates = useWhatsAppTemplates(session);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const finish = useFinishWhatsApp(session);
  const finishFeedback = useActionFeedback(finish, { errorDisplay: "inline" });
  // Standard templates that never reached Meta are re-submitted together by the account's
  // set-up, which does it only until every one has gone once (`accounts.finish_setup`). Any
  // other unsent template is sent again from its own row.
  const sentBySetup = (t: WhatsAppTemplate) => t.origin === "whyb" && !account.templates_submitted;
  const unsent = (templates.data ?? []).some(
    (t) => t.account_id === account.id && t.status === "submit_failed" && sentBySetup(t),
  );

  return (
    <Section
      headingLevel={3}
      title="Message templates"
      description="Chats must start with an approved template."
      info={<p>{`Meta reviews each one in up to ${TEMPLATE_REVIEW_HOURS} hours.`}</p>}
      action={
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          disabled={!canWrite || account.status !== "connected"}
          onClick={() => setAdding((v) => !v)}
          aria-expanded={adding}
        >
          Add a template
        </button>
      }
    >
      {adding && <TemplateForm session={session} account={account} onDone={() => setAdding(false)} />}
      {unsent && (
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <p className="text-body text-ink">Some standard messages did not reach Meta.</p>
          <ActionButton
            variant="secondary-sm"
            status={finishFeedback.status}
            disabled={!canWrite}
            onClick={() => finishFeedback.run(account.id)}
            pendingLabel="Sending…"
            successLabel="Sent"
          >
            Send them again
          </ActionButton>
          {finishFeedback.error != null && (
            <div className="w-full">
              <ProblemNotice error={finishFeedback.error} />
            </div>
          )}
        </div>
      )}
      {templates.isPending ? (
        <Skeleton rows={4} />
      ) : templates.error || !templates.data ? (
        <ProblemNotice
          error={templates.error ?? new Error("We could not load your message templates.")}
          onRetry={() => void templates.refetch()}
        />
      ) : templates.data.filter((t) => t.account_id === account.id).length === 0 ? (
        <p className="text-body text-ink-muted">
          {account.templates_submitted
            ? "No templates yet."
            : "WHYB Voice's standard templates are on their way to Meta."}
        </p>
      ) : (
        <ul className="divide-y divide-line border-y border-line">
          {templates.data
            .filter((t) => t.account_id === account.id)
            .map((t) => {
            const state = templateState(t.status);
            const expanded = open === t.id;
            return (
              <li key={t.id} className="py-3">
                <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                  <div className="min-w-0">
                    <p className="text-body font-medium text-ink [overflow-wrap:anywhere]">{titleOf(t)}</p>
                    <p className="text-meta text-ink-muted">
                      {templateLanguageLabel(t.language)} ·{" "}
                      {t.category === "UTILITY" ? "About something they asked for" : "Marketing"}
                      {t.origin === "whyb" ? " · Written by WHYB Voice" : ""}
                    </p>
                  </div>
                  <span className="flex items-center gap-4">
                    <StatusPill tone={state.tone}>{state.text}</StatusPill>
                    <button
                      type="button"
                      className={TEXT_ACTION}
                      aria-expanded={expanded}
                      onClick={() => setOpen(expanded ? null : t.id)}
                    >
                      {expanded ? "Hide" : "Read"}
                    </button>
                  </span>
                </div>
                {(t.status === "rejected" || t.status === "paused" || t.status === "disabled") && (
                  <p className={`mt-1 text-meta ${t.status === "paused" ? "text-ink" : "text-danger"}`}>
                    {rejectionReason(t.rejection_code)}
                  </p>
                )}
                {t.category_changed_to && (
                  <p className="mt-1 text-meta text-ink-muted">
                    Meta now counts this as {t.category_changed_to.toLowerCase()}.{" "}
                    <Why inline>
                      Meta decides each template&rsquo;s type from its words and charges by type.
                      You can ask Meta to look again in WhatsApp Manager.
                    </Why>
                  </p>
                )}
                {t.status === "submit_failed" && !sentBySetup(t) && (
                  <SendAgain session={session} template={t} canWrite={canWrite && account.status === "connected"} />
                )}
                {expanded && (
                  <div className="mt-2 space-y-1">
                    <p className="max-w-prose whitespace-pre-wrap rounded-md bg-ink/[0.04] px-3 py-2 text-body text-ink">
                      {fillTemplate(
                        t.body,
                        t.variables.map((v) => v.example),
                      )}
                    </p>
                    {t.variables.length > 0 && (
                      <p className="text-meta text-ink-muted">
                        Blanks: {t.variables.map((v, i) => `${i + 1} ${v.label}`).join(" · ")}
                      </p>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}

/**
 * Sends a template Meta never received again, as it was written. Meta being unreachable is
 * not a refusal of the words, so nothing has to be typed again; the server takes the same
 * name back only while the stored copy is unsent (`templates.insert_template`).
 */
function SendAgain({
  session,
  template,
  canWrite,
}: {
  session: Session;
  template: WhatsAppTemplate;
  canWrite: boolean;
}) {
  const create = useCreateTemplate(session);
  const feedback = useActionFeedback(create, { errorDisplay: "inline" });
  const stillUnsent = create.data?.status === "submit_failed";
  return (
    <div className="mt-2 space-y-2">
      <ActionButton
        variant="secondary-sm"
        status={stillUnsent ? "idle" : feedback.status}
        disabled={!canWrite}
        aria-label={`Send ${titleOf(template)} to Meta again`}
        onClick={() =>
          feedback.run({
            account_id: template.account_id,
            name: template.name,
            language: template.language,
            category: template.category === "MARKETING" ? "MARKETING" : "UTILITY",
            body: template.body,
            variables: template.variables.map((v) => ({ label: v.label, example: v.example })),
          })
        }
        pendingLabel="Sending…"
        successLabel="Sent"
      >
        Send again
      </ActionButton>
      {stillUnsent && (
        <p role="status" className="text-meta text-warn">
          Meta did not take it. Try again in a few minutes.
        </p>
      )}
      {feedback.error != null && <ProblemNotice error={feedback.error} />}
    </div>
  );
}

function TemplateForm({
  session,
  account,
  onDone,
}: {
  session: Session;
  account: WhatsAppAccount;
  onDone: () => void;
}) {
  const create = useCreateTemplate(session);
  // On success the form closes and the refreshed list shows the new template with its review
  // state, so success needs no toast.
  const createFeedback = useActionFeedback(create, { errorDisplay: "inline" });
  const eg = useVerticalExamples();
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState<"UTILITY" | "MARKETING">("UTILITY");
  // English, which every account is offered, until the owner picks another of its languages.
  const [language, setLanguage] = useState<string>("en");
  const languages = templateLanguages(useAgentLanguages(session).tags);
  const [body, setBody] = useState("");
  const [labels, setLabels] = useState<string[]>([]);
  const [examples, setExamples] = useState<string[]>([]);
  const bodyId = useId();
  const blanks = useMemo(() => templateBlanks(body), [body]);
  const name = templateNameFrom(title);

  const problem = !body.trim()
    ? null
    : halfBlank(body)
      ? "Write each blank like {{1}}."
      : !blanksInOrder(body)
      ? "Number the blanks in order: {{1}}, then {{2}}, and so on."
      : blankAtEdge(body)
        ? "Put a word before the first blank and after the last."
        : null;
  const missingExample = blanks.some((_, i) => !(examples[i] ?? "").trim() || !(labels[i] ?? "").trim());
  const ready = name.length > 0 && body.trim().length > 0 && !problem && !missingExample;

  const insertBlank = () => {
    const next = (blanks.at(-1) ?? 0) + 1;
    setBody((b) => `${b}${b && !b.endsWith(" ") ? " " : ""}{{${next}}}`);
  };

  return (
    <form
      className="mb-6 max-w-xl space-y-4"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        if (!ready) return;
        create.mutate(
          {
            account_id: account.id,
            name,
            language,
            category,
            body: body.trim(),
            variables: blanks.map((_, i) => ({ label: labels[i].trim(), example: examples[i].trim() })),
          },
          { onSuccess: onDone },
        );
      }}
    >
      <label className="block">
        <span className={FIELD_LABEL}>What is this message for?</span>
        <input
          className={FIELD}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder={eg.messageTitle}
          maxLength={60}
        />
        {/* Meta's names are a-z, 0-9 and _ only, so a title in Telugu or Hindi leaves none. */}
        <span className={FIELD_HINT}>
          {name
            ? `Meta will know it as ${name}.`
            : title.trim()
              ? "Use English letters. The message can be in any language."
              : "A few words you will recognise."}
        </span>
      </label>

      <RadioGroup
        label="Kind of message"
        name="category"
        options={[
          {
            value: "UTILITY",
            label: "About an order, booking or payment.",
            hint: "Meta calls this Utility. Use this for your agent.",
          },
          {
            value: "MARKETING",
            label: "An offer or promotion.",
            hint: "Meta calls this Marketing and charges more for it.",
          },
        ]}
        value={category}
        onChange={(value) => setCategory(value === "MARKETING" ? "MARKETING" : "UTILITY")}
      />

      <label className="block">
        <span className={FIELD_LABEL}>Language</span>
        <select className={FIELD} value={language} onChange={(e) => setLanguage(e.target.value)}>
          {languages.map((l) => (
            <option key={l} value={l}>
              {templateLanguageLabel(l)}
            </option>
          ))}
        </select>
      </label>

      <div>
        <label htmlFor={bodyId} className={FIELD_LABEL}>
          The message
        </label>
        <textarea
          id={bodyId}
          className={`${FIELD} min-h-28`}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          maxLength={1024}
          placeholder={eg.messageBody}
          aria-describedby={problem ? `${bodyId}-hint ${bodyId}-problem` : `${bodyId}-hint`}
        />
        <span id={`${bodyId}-hint`} className={FIELD_HINT}>
          A blank like {"{{1}}"} is filled on each message, e.g. a name. {body.length}/1024
        </span>
        <button type="button" className={`${TEXT_ACTION} mt-1`} onClick={insertBlank}>
          Insert a blank
        </button>
        {problem && <FieldMessage id={`${bodyId}-problem`}>{problem}</FieldMessage>}
      </div>

      {blanks.length > 0 && (
        <fieldset className="space-y-2">
          <legend className={FIELD_LABEL}>What goes in each blank</legend>
          {blanks.map((n, i) => (
            <div key={n} className="flex flex-wrap gap-2">
              <label className="min-w-0 flex-1">
                <span className="text-meta text-ink-muted">{`{{${n}}}`} is</span>
                <input
                  className={FIELD}
                  value={labels[i] ?? ""}
                  placeholder="Customer's name"
                  maxLength={60}
                  onChange={(e) => setLabels((all) => Object.assign([...all], { [i]: e.target.value }))}
                />
              </label>
              <label className="min-w-0 flex-1">
                <span className="text-meta text-ink-muted">Example for Meta</span>
                <input
                  className={FIELD}
                  value={examples[i] ?? ""}
                  placeholder="Ravi"
                  maxLength={200}
                  onChange={(e) => setExamples((all) => Object.assign([...all], { [i]: e.target.value }))}
                />
              </label>
            </div>
          ))}
        </fieldset>
      )}

      {body.trim() && (
        <div>
          <p className={FIELD_LABEL}>Your customer will read</p>
          <p className="mt-1 max-w-prose whitespace-pre-wrap rounded-md bg-ink/[0.04] px-3 py-2 text-body text-ink">
            {fillTemplate(body, examples)}
          </p>
        </div>
      )}

      {create.isError && <ProblemNotice error={create.error} />}
      <div className="flex flex-wrap gap-2">
        <ActionButton
          type="submit"
          variant="primary-sm"
          status={createFeedback.status}
          disabled={!ready}
          pendingLabel="Sending…"
          successLabel="Sent"
        >
          Send to Meta for review
        </ActionButton>
        <button type="button" className={SECONDARY_BUTTON_SM} onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  );
}
