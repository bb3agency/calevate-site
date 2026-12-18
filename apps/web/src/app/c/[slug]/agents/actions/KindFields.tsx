"use client";

/**
 * The kind-specific half of an action — what this kind needs that the others do not — and
 * the `config` it becomes on the wire.
 *
 * One flat draft of strings for every kind rather than seven state shapes: the form keeps
 * one object, each block below edits the keys it owns, and `buildConfig` is the one place a
 * draft turns into the server's shape (validated again there, which is the real rule).
 */

import { CalendarClock } from "lucide-react";
import { useState } from "react";

import { ServiceLogo } from "@/components/console/serviceLogo";
import type { FormValidation } from "@/components/formValidation";
import { TEXT_ACTION } from "@/components/console/section";
import { FIELD, FIELD_HINT, FIELD_LABEL, ProblemNotice, Skeleton } from "@/components/ui";
import { SheetChooser } from "@/components/sheetChooser";
import { Why } from "@/components/why";
import { useCredentials, type ActionTool } from "@/lib/api/actions";
import type { Session } from "@/lib/api/client";
import { PURPOSE_LABELS, templateLanguageLabel, useWhatsApp, useWhatsAppTemplates } from "@/lib/api/whatsapp";
import { lookup } from "@/lib/lookup";
import { plainWords } from "@/lib/plainWords";
import { useVerticalExamples } from "@/lib/useVerticalExamples";

import { spreadsheetId, type DraftParam, type Kind, type Provider } from "./params";

export type KindDraft = Record<string, string>;

function text(existing: ActionTool | undefined, key: string, fallback = ""): string {
  const value = existing?.config[key];
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  return fallback;
}

function list(existing: ActionTool | undefined, key: string): string {
  const value = existing?.config[key];
  return Array.isArray(value) ? value.filter((v) => typeof v === "string").join(", ") : "";
}

function message(existing: ActionTool | undefined, key: string, fallback = ""): string {
  const msg = existing?.config.message;
  if (msg && typeof msg === "object" && !Array.isArray(msg)) {
    const value = (msg as Record<string, unknown>)[key];
    if (typeof value === "string") return value;
    if (Array.isArray(value)) return value.join(", ");
  }
  return fallback;
}

/** The draft a form starts from: a stored action's config, or each kind's defaults. */
export function initialDraft(kind: Kind, existing?: ActionTool): KindDraft {
  return {
    method: text(existing, "method", "POST"),
    url: text(existing, "url"),
    template: text(existing, "template"),
    language: text(existing, "language", "en"),
    phone_number_id: text(existing, "phone_number_id"),
    operation: text(existing, "operation", kind === "sheets" ? "record" : "check"),
    calendar_id: text(existing, "calendar_id", "primary"),
    duration_min: text(existing, "duration_min", "30"),
    spreadsheet: text(existing, "spreadsheet_id"),
    spreadsheet_name: text(existing, "spreadsheet_name"),
    sheet_credential: existing?.credential_id ?? "",
    worksheet: text(existing, "worksheet", "Sheet1"),
    match_header: text(existing, "match_header", "Phone"),
    return_headers: list(existing, "return_headers"),
    module: text(existing, "module", "Leads"),
    amount_mode: existing?.config.fixed_amount_inr ? "fixed" : "asked",
    fixed_amount_inr: text(existing, "fixed_amount_inr"),
    min_amount_inr: text(existing, "min_amount_inr", "1"),
    max_amount_inr: text(existing, "max_amount_inr"),
    pay_description: text(existing, "description"),
    expire_minutes: text(existing, "expire_minutes", "1440"),
    msg_provider: message(existing, "provider", "aisensy"),
    msg_credential_id: message(existing, "credential_id"),
    msg_template: message(existing, "template"),
    msg_language: message(existing, "language", "en"),
    msg_phone_number_id: message(existing, "phone_number_id"),
    msg_body_values: message(existing, "body_values", "link"),
  };
}

const splitList = (raw: string): string[] =>
  raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

/** Draft → the server's `config` for this kind. */
export function buildConfig(
  kind: Kind,
  provider: Provider,
  d: KindDraft,
  params: DraftParam[],
): Record<string, unknown> {
  const named = params.map((p) => p.name).filter(Boolean);
  if (kind === "custom_api") {
    const fields = named.map((n) => ({ key: n, param: n }));
    return {
      method: d.method === "GET" ? "GET" : "POST",
      url: d.url,
      body: d.method === "GET" ? [] : fields,
      query: d.method === "GET" ? fields : [],
    };
  }
  if (kind === "whatsapp") {
    const recipient = params.find((p) => p.source === "lead_var")?.name ?? named[0] ?? "recipient";
    return {
      recipient_param: recipient,
      template: d.template,
      language: provider === "aisensy" ? null : d.language || "en",
      phone_number_id: provider === "meta_cloud" ? d.phone_number_id : null,
      body_params: named.filter((n) => n !== recipient),
    };
  }
  if (kind === "calendar") {
    const start = named.find((n) => n.includes("start")) ?? named[0];
    const end = named.find((n) => n.includes("end")) ?? null;
    return {
      operation: d.operation === "book" ? "book" : "check",
      calendar_id: d.calendar_id || "primary",
      start_param: start,
      end_param: end,
      duration_min: Number(d.duration_min) || 30,
      summary_param: named.find((n) => n.includes("summary") || n.includes("reason")) ?? null,
    };
  }
  if (kind === "sheets") {
    const base = {
      spreadsheet_id: spreadsheetId(d.spreadsheet),
      spreadsheet_name: d.spreadsheet_name || null,
      worksheet: d.worksheet,
    };
    return d.operation === "lookup"
      ? {
          ...base,
          operation: "lookup",
          match_header: d.match_header,
          return_headers: splitList(d.return_headers),
        }
      : { ...base, operation: "record", columns: named.map((n) => ({ header: n, param: n })) };
  }
  if (kind === "payment_link") {
    const amount = params.find((p) => p.source === "ai" && p.name.includes("amount"))?.name;
    return {
      ...(d.amount_mode === "fixed"
        ? { fixed_amount_inr: d.fixed_amount_inr }
        : { amount_param: amount ?? "amount" }),
      min_amount_inr: d.min_amount_inr || "1",
      max_amount_inr: d.max_amount_inr,
      description: d.pay_description,
      expire_minutes: Number(d.expire_minutes) || 1440,
      message: {
        provider: d.msg_provider,
        credential_id: d.msg_credential_id,
        template: d.msg_template,
        language: d.msg_provider === "aisensy" ? null : d.msg_language || "en",
        phone_number_id: d.msg_provider === "meta_cloud" ? d.msg_phone_number_id : null,
        body_values: splitList(d.msg_body_values),
      },
    };
  }
  if (kind === "crm") {
    return {
      module: provider === "hubspot" ? "contacts" : d.module === "Contacts" ? "Contacts" : "Leads",
      fields: params
        .filter((p) => p.source === "ai" && p.name)
        .map((p) => ({ crm_field: p.name, param: p.name })),
    };
  }
  // caller_lookup
  if (provider === "sheet") {
    return {
      spreadsheet_id: spreadsheetId(d.spreadsheet),
      spreadsheet_name: d.spreadsheet_name || null,
      worksheet: d.worksheet,
      match_header: d.match_header,
      return_headers: splitList(d.return_headers),
    };
  }
  if (provider === "api") return { url: d.url };
  return { module: d.module === "Contacts" ? "Contacts" : "Leads" };
}

function Field({
  label,
  value,
  onChange,
  hint,
  placeholder,
  inputMode,
}: {
  label: string;
  value: string;
  onChange: (next: string) => void;
  hint?: string;
  placeholder?: string;
  inputMode?: "decimal" | "numeric" | "url";
}) {
  return (
    <div className="flex-1 sm:min-w-[10rem]">
      <label className="block">
        <span className={FIELD_LABEL}>{label}</span>
        <input
          className={FIELD}
          value={value}
          inputMode={inputMode}
          placeholder={placeholder}
          onChange={(e) => onChange(e.target.value)}
        />
      </label>
      {hint ? <span className={FIELD_HINT}>{hint}</span> : null}
    </div>
  );
}

export function KindFields({
  kind,
  provider,
  draft,
  onChange,
  session,
  valid,
}: {
  kind: Kind;
  provider: Provider;
  draft: KindDraft;
  onChange: (next: KindDraft) => void;
  session: Session;
  valid: FormValidation;
}) {
  const creds = useCredentials(session);
  // A column this business would keep: its own name for what callers want.
  const sheetColumnExample = useVerticalExamples().extractionLabel;
  const set = (key: string) => (value: string) => onChange({ ...draft, [key]: value });

  const sheetFields = (
    <>
      <SheetChooser
        session={session}
        value={
          draft.spreadsheet && draft.sheet_credential
            ? {
                credentialId: draft.sheet_credential,
                spreadsheetId: draft.spreadsheet,
                name: draft.spreadsheet_name || "Chosen spreadsheet",
              }
            : null
        }
        onChange={(chosen) =>
          onChange({
            ...draft,
            spreadsheet: chosen.spreadsheetId,
            spreadsheet_name: chosen.name,
            sheet_credential: chosen.credentialId,
          })
        }
      />
      <Field label="Tab name" value={draft.worksheet} onChange={set("worksheet")} />
    </>
  );

  if (kind === "custom_api" || (kind === "caller_lookup" && provider === "api")) {
    return (
      <div className="flex flex-wrap gap-2">
        {kind === "custom_api" ? (
          <div className="w-28">
            <label className="block">
              <span className={FIELD_LABEL}>Method</span>
              <select className={FIELD} value={draft.method} onChange={(e) => set("method")(e.target.value)}>
                <option value="GET">GET</option>
                <option value="POST">POST</option>
              </select>
            </label>
          </div>
        ) : null}
        <div className="flex-1 sm:min-w-[12rem]">
          <label className="block">
            <span className={FIELD_LABEL}>Secure address (https)</span>
            <input
              {...valid.field("url", "Enter the https:// address to call.")}
              className={FIELD}
              value={draft.url}
              inputMode="url"
              onChange={(e) => set("url")(e.target.value)}
              placeholder="https://api.yourbusiness.in/lookup"
              required
            />
          </label>
          {valid.error("url")}
          {kind === "caller_lookup" ? (
            <span className={FIELD_HINT}>
              <span className="block">
                We send the caller&rsquo;s number as <code>?phone=</code>.
              </span>
              <span className="block">Return only what the agent needs.</span>
            </span>
          ) : (
            <span className={FIELD_HINT}>
              Must answer in a few seconds.{" "}
              <Why inline label="What it sees">
                Phone numbers, emails and card numbers are hidden from it.
              </Why>
            </span>
          )}
        </div>
      </div>
    );
  }

  if (kind === "whatsapp" && provider === "meta_cloud") {
    return <MetaTemplateFields session={session} draft={draft} onChange={onChange} />;
  }

  if (kind === "whatsapp") {
    return (
      <div className="flex flex-wrap gap-2">
        <Field
          label={provider === "aisensy" ? "Campaign name" : "Template name"}
          value={draft.template}
          onChange={set("template")}
          hint="Must be an approved template."
        />
        {provider !== "aisensy" ? (
          <Field label="Template language" value={draft.language} onChange={set("language")} />
        ) : null}
        {provider === "meta_cloud" ? (
          <Field
            label="Phone number ID"
            value={draft.phone_number_id}
            onChange={set("phone_number_id")}
            hint="From WhatsApp Manager → API Setup."
          />
        ) : null}
      </div>
    );
  }

  if (kind === "calendar") {
    return (
      <div className="flex flex-wrap gap-2">
        <div className="flex-1 sm:min-w-[10rem]">
          <label className="block">
            <span className={FIELD_LABEL}>
              <CalendarClock className="mr-1 inline h-3.5 w-3.5" />
              What it does
            </span>
            <select className={FIELD} value={draft.operation} onChange={(e) => set("operation")(e.target.value)}>
              <option value="check">Find free times</option>
              <option value="book">Book a time</option>
            </select>
          </label>
        </div>
        <Field
          label="Booking length (minutes)"
          value={draft.duration_min}
          onChange={set("duration_min")}
          inputMode="numeric"
        />
        <Field
          label="Calendar"
          value={draft.calendar_id}
          onChange={set("calendar_id")}
          hint="“primary” is your main calendar. Times are in India time."
        />
      </div>
    );
  }

  if (kind === "sheets") {
    return (
      <div className="space-y-2">
        <label className="block">
          <span className={FIELD_LABEL}>What it does</span>
          <select className={FIELD} value={draft.operation} onChange={(e) => set("operation")(e.target.value)}>
            <option value="record">Write the caller&rsquo;s answers into a row</option>
            <option value="lookup">Look the caller up by phone number</option>
          </select>
        </label>
        {sheetFields}
        {draft.operation === "lookup" ? (
          <div className="flex flex-wrap gap-2">
            <Field label="Phone number column" value={draft.match_header} onChange={set("match_header")} />
            <Field
              label="Columns the agent may read"
              value={draft.return_headers}
              onChange={set("return_headers")}
              hint="Column headings, separated by commas."
            />
          </div>
        ) : (
          <p className={FIELD_HINT}>
            Each value below is a column. One row per call.{" "}
            <Why inline>Later answers on the same call update that row.</Why>
          </p>
        )}
      </div>
    );
  }

  if (kind === "payment_link") {
    if (creds.error || !creds.data) {
      return (
        <ProblemNotice
          error={creds.error ?? new Error("Your connected accounts could not be loaded.")}
          onRetry={() => void creds.refetch()}
        />
      );
    }
    const whatsappCreds = creds.data.filter((c) => c.kind === draft.msg_provider);
    return (
      <div className="space-y-2">
        <label className="block">
          <span className={FIELD_LABEL}>Amount</span>
          <select className={FIELD} value={draft.amount_mode} onChange={(e) => set("amount_mode")(e.target.value)}>
            <option value="asked">The agent says how much (add a value called amount)</option>
            <option value="fixed">Always the same amount</option>
          </select>
        </label>
        <div className="flex flex-wrap gap-2">
          {draft.amount_mode === "fixed" ? (
            <Field label="Amount (₹)" value={draft.fixed_amount_inr} onChange={set("fixed_amount_inr")} inputMode="decimal" />
          ) : null}
          <Field label="Smallest (₹)" value={draft.min_amount_inr} onChange={set("min_amount_inr")} inputMode="decimal" />
          <Field label="Largest (₹)" value={draft.max_amount_inr} onChange={set("max_amount_inr")} inputMode="decimal" />
          <Field
            label="Link expires after (minutes)"
            value={draft.expire_minutes}
            onChange={set("expire_minutes")}
            inputMode="numeric"
          />
        </div>
        <Field
          label="What the payment is for"
          value={draft.pay_description}
          onChange={set("pay_description")}
          hint="Shown to the caller on the payment page."
        />
        <p className="pt-1 text-xs font-medium text-ink">The WhatsApp message that carries the link</p>
        <div className="flex flex-wrap gap-2">
          <div className="flex-1 sm:min-w-[10rem]">
            <label className="block">
              <span className={FIELD_LABEL}>Sent with</span>
              <span className="mt-1 flex items-center gap-2">
                <ServiceLogo service={draft.msg_provider} className="h-5 w-5" />
                <select
                  className={`${FIELD} mt-0`}
                  value={draft.msg_provider}
                  onChange={(e) => onChange({ ...draft, msg_provider: e.target.value, msg_credential_id: "" })}
                >
                  <option value="aisensy">AiSensy</option>
                  <option value="meta_cloud">WhatsApp Cloud API</option>
                  <option value="interakt">Interakt</option>
                </select>
              </span>
            </label>
          </div>
          <div className="flex-1 sm:min-w-[10rem]">
            <label className="block">
              <span className={FIELD_LABEL}>WhatsApp account</span>
              <select
                className={FIELD}
                value={draft.msg_credential_id}
                onChange={(e) => set("msg_credential_id")(e.target.value)}
              >
                <option value="">— choose —</option>
                {whatsappCreds.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label} (····{c.last_four})
                  </option>
                ))}
              </select>
            </label>
          </div>
          {draft.msg_provider === "meta_cloud" ? (
            <PaymentTemplatePicker session={session} draft={draft} onChange={onChange} />
          ) : (
            <Field label="Template" value={draft.msg_template} onChange={set("msg_template")} />
          )}
        </div>
        <Field
          label="Template blanks, in order"
          value={draft.msg_body_values}
          onChange={set("msg_body_values")}
          hint="Any of: link, amount, description. E.g. amount, link"
        />
        <p className={FIELD_HINT}>
          <span className="block">Paid into your own Razorpay account.</span>
          <span className="block">Not available on a free trial.</span>
        </p>
      </div>
    );
  }

  if (kind === "crm") {
    return (
      <div className="space-y-2">
        {provider === "zoho" ? (
          <label className="block">
            <span className={FIELD_LABEL}>Save as</span>
            <select className={FIELD} value={draft.module} onChange={(e) => set("module")(e.target.value)}>
              <option value="Leads">A lead</option>
              <option value="Contacts">A contact</option>
            </select>
          </label>
        ) : null}
        <p className={FIELD_HINT}>
          <span className="block">The caller&rsquo;s number finds their record.</span>
          <span className="block">
            Name each value after its field, e.g. {provider === "zoho" ? "Last_Name" : "firstname"}.{" "}
            <Why inline>
              Found with or without +91 or a 0 in front. A record we find is updated, so no
              duplicates. After the call, its summary is added as a note. Saved in the
              background, so the call carries on.
            </Why>
          </span>
        </p>
      </div>
    );
  }

  // caller_lookup: zoho, hubspot or sheet
  if (provider === "sheet") {
    return (
      <div className="space-y-2">
        {sheetFields}
        <div className="flex flex-wrap gap-2">
          <Field label="Phone number column" value={draft.match_header} onChange={set("match_header")} />
          <Field
            label="Columns the agent may read"
            value={draft.return_headers}
            onChange={set("return_headers")}
            hint={`Column headings, comma-separated. E.g. Name, ${sheetColumnExample}`}
          />
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {provider === "zoho" ? (
        <label className="block">
          <span className={FIELD_LABEL}>Look in</span>
          <select className={FIELD} value={draft.module} onChange={(e) => set("module")(e.target.value)}>
            <option value="Leads">Leads</option>
            <option value="Contacts">Contacts</option>
          </select>
        </label>
      ) : null}
      <p className={FIELD_HINT}>
        Found by their number, so the agent can greet them.{" "}
        <Why inline>
          It never reads anyone else&rsquo;s record. Looked up before the phone rings on outgoing
          calls, and just after the greeting on incoming ones. If several records share the
          number under different names, the agent greets no one by name.
        </Why>
      </p>
    </div>
  );
}

/**
 * A Meta WhatsApp action's message: picked from the account's APPROVED templates when the
 * WhatsApp is connected through Meta (D-784), so the owner never types a template name or a
 * phone number id. A key pasted from Meta (no connected account) keeps the typed fields.
 */
function MetaTemplateFields({
  session,
  draft,
  onChange,
}: {
  session: Session;
  draft: KindDraft;
  onChange: (next: KindDraft) => void;
}) {
  const set = (key: string) => (value: string) => onChange({ ...draft, [key]: value });
  const whatsapp = useWhatsApp(session);
  const connected = whatsapp.data?.accounts.some((a) => a.status === "connected") === true;
  const templates = useWhatsAppTemplates(session, connected);
  const [typing, setTyping] = useState(false);

  if (whatsapp.isPending) return <Skeleton rows={1} />;
  if (whatsapp.error || !whatsapp.data) {
    return (
      <ProblemNotice
        error={whatsapp.error ?? new Error("We could not check your WhatsApp connection.")}
        onRetry={() => void whatsapp.refetch()}
      />
    );
  }

  if (!connected || typing) {
    return (
      <div className="space-y-2">
        <div className="flex flex-wrap gap-2">
          <Field
            label="Template name"
            value={draft.template}
            onChange={set("template")}
            hint="Must be an approved template."
          />
          <Field label="Template language" value={draft.language} onChange={set("language")} />
          {!connected ? (
            <Field
              label="Phone number ID"
              value={draft.phone_number_id}
              onChange={set("phone_number_id")}
              hint="From WhatsApp Manager → API Setup."
            />
          ) : null}
        </div>
        {connected ? (
          <button type="button" className={TEXT_ACTION} onClick={() => setTyping(false)}>
            Choose from your approved messages
          </button>
        ) : null}
      </div>
    );
  }

  if (templates.isPending) return <Skeleton rows={1} />;
  if (templates.error || !templates.data) {
    return (
      <ProblemNotice
        error={templates.error ?? new Error("We could not load your approved messages.")}
        onRetry={() => void templates.refetch()}
      />
    );
  }
  const approved = templates.data.filter((t) => t.status === "approved");
  const chosen = approved.find((t) => t.name === draft.template && t.language === draft.language);

  return (
    <div className="space-y-1">
      <label className="block">
        <span className={FIELD_LABEL}>Message</span>
        <select
          className={FIELD}
          value={chosen ? `${chosen.name}|${chosen.language}` : ""}
          onChange={(e) => {
            const [name, language] = e.target.value.split("|");
            onChange({ ...draft, template: name ?? "", language: language ?? "en", phone_number_id: "" });
          }}
        >
          <option value="">{approved.length ? "Choose an approved message" : "No approved messages yet"}</option>
          {approved.map((t) => (
            <option key={t.id} value={`${t.name}|${t.language}`}>
              {lookup(PURPOSE_LABELS, t.purpose) ?? plainWords(t.name)} ·{" "}
              {templateLanguageLabel(t.language)}
            </option>
          ))}
        </select>
      </label>
      {chosen && chosen.variables.length > 0 ? (
        <p className={FIELD_HINT}>
          Fill its blanks in this order below: {chosen.variables.map((v, i) => `${i + 1} ${v.label}`).join(" · ")}.
        </p>
      ) : (
        <p className={FIELD_HINT}>Only approved messages are listed. Add more on Integrations.</p>
      )}
      <button type="button" className={TEXT_ACTION} onClick={() => setTyping(true)}>
        Type a template name instead
      </button>
    </div>
  );
}

/**
 * The blanks of WHYB Voice's own payment-link template, in its order (`whatsapp/templates.
 * STANDARD`, purpose `payment_link`: what it is for, the amount, the link), as the action's
 * `body_values` name them.
 */
const PAYMENT_TEMPLATE_BLANKS = "description, amount, link";

/**
 * The payment link's WhatsApp message, picked from the account's APPROVED templates when the
 * WhatsApp is connected through Meta (D-784). Picking WHYB Voice's payment-link template also
 * fills its blanks; the owner's own template keeps the blanks they type. A key pasted from
 * Meta (no connected account) keeps the typed name and phone number id.
 */
function PaymentTemplatePicker({
  session,
  draft,
  onChange,
}: {
  session: Session;
  draft: KindDraft;
  onChange: (next: KindDraft) => void;
}) {
  const set = (key: string) => (value: string) => onChange({ ...draft, [key]: value });
  const whatsapp = useWhatsApp(session);
  const connected = whatsapp.data?.accounts.some((a) => a.status === "connected") === true;
  const templates = useWhatsAppTemplates(session, connected);
  const [typing, setTyping] = useState(false);

  if (whatsapp.isPending || (connected && templates.isPending)) return <Skeleton rows={1} />;
  if (!connected || typing || templates.error || !templates.data) {
    return (
      <>
        <Field label="Template" value={draft.msg_template} onChange={set("msg_template")} />
        <Field label="Template language" value={draft.msg_language} onChange={set("msg_language")} />
        {!connected ? (
          <Field label="Phone number ID" value={draft.msg_phone_number_id} onChange={set("msg_phone_number_id")} />
        ) : (
          <button type="button" className={TEXT_ACTION} onClick={() => setTyping(false)}>
            Choose from your approved messages
          </button>
        )}
      </>
    );
  }
  const approved = templates.data.filter((t) => t.status === "approved");
  // WHYB Voice's payment-link template first: it is the one written for this.
  approved.sort((a, b) => Number(b.purpose === "payment_link") - Number(a.purpose === "payment_link"));
  const chosen = approved.find((t) => t.name === draft.msg_template && t.language === draft.msg_language);
  return (
    <div className="flex-1 space-y-1 sm:min-w-[12rem]">
      <label className="block">
        <span className={FIELD_LABEL}>Message</span>
        <select
          className={FIELD}
          value={chosen ? `${chosen.name}|${chosen.language}` : ""}
          onChange={(e) => {
            const picked = approved.find((t) => `${t.name}|${t.language}` === e.target.value);
            onChange({
              ...draft,
              msg_template: picked?.name ?? "",
              msg_language: picked?.language ?? "en",
              msg_phone_number_id: "",
              msg_body_values:
                picked?.purpose === "payment_link" ? PAYMENT_TEMPLATE_BLANKS : draft.msg_body_values,
            });
          }}
        >
          <option value="">{approved.length ? "Choose an approved message" : "No approved messages yet"}</option>
          {approved.map((t) => (
            <option key={t.id} value={`${t.name}|${t.language}`}>
              {lookup(PURPOSE_LABELS, t.purpose) ?? plainWords(t.name)} · {templateLanguageLabel(t.language)}
            </option>
          ))}
        </select>
      </label>
      <button type="button" className={TEXT_ACTION} onClick={() => setTyping(true)}>
        Type a template name instead
      </button>
    </div>
  );
}
