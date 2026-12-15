"use client";

import Link from "next/link";
import { useState } from "react";
import { Building2, CheckCircle2 } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { CHOICE_CARD, CHOICE_OFF, CHOICE_ON } from "@/components/console/choiceCard";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { FieldMessage, useFormValidation } from "@/components/formValidation";
import { sentenceCase } from "@/components/admin/kit";
import { Section } from "@/components/console/section";
import { FIELD, FIELD_HINT, FIELD_LABEL, MonoValue, NoticeBox, PRIMARY_BUTTON, ProblemNotice, Skeleton } from "@/components/ui";
import { useCreateTenant, type CreateOrgIn } from "@/lib/api/admin";
import { ApiProblem } from "@/lib/api/client";
import { previewSlug, slugIsDerivable } from "@/lib/api/signup";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";
import { businessTypeOption, useBusinessTypes } from "@/lib/businessTypes";
import { examplesFor } from "@/lib/verticalExamples";

import { NextSteps } from "./NextSteps";
import { refusalReason, type OwnerDetails } from "./shared";

const SLUG_REFUSAL_ID = "new-client-slug-refusal";

/**
 * New client: the operator enters the minimum (D-695) — the business's name and web
 * address, its type, and who the owner is — then sends the owner their invite. The owner
 * fills in the business itself (hours, address, services, people) in their own guided
 * setup after they join; an operator can help through view-as.
 *
 * Primary job: create the account and get the owner in.
 */
export function NewClientScreen() {
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [vertical, setVertical] = useState<CreateOrgIn["vertical_template"] | null>(null);
  const businessTypes = useBusinessTypes();
  const typeChoices = businessTypes.data?.choices;
  const examples = examplesFor(businessTypeOption(businessTypes.data, vertical));
  const [owner, setOwner] = useState<OwnerDetails>({ name: "", email: "", phone: "" });
  const [created, setCreated] = useState<{ id: string; slug: string; status: string; email: string } | null>(null);

  const [typeMissing, setTypeMissing] = useState(false);
  const createTenant = useCreateTenant();
  const createTenantFeedback = useActionFeedback(createTenant, { errorDisplay: "inline" });
  const refusal = refusalReason(createTenant.error);
  const valid = useFormValidation();
  const derivedSlug = slug || previewSlug(name);
  // A name with no ASCII cannot become a web address: ask for one before the POST.
  const mustChooseSlug = name.trim().length > 0 && !slugIsDerivable(derivedSlug);
  // The server's refusal of the web address (taken, reserved), drawn at the field while the
  // address it refused is still the one on screen. Ours first: it is about the current text.
  const slugRefusal =
    createTenant.error instanceof ApiProblem && createTenant.variables?.slug === (derivedSlug || null)
      ? createTenant.error.fields?.find((f) => f.field === "slug")?.message
      : undefined;
  const slugRefusalShown = slugRefusal !== undefined && !valid.message("slug");
  const ownerField = (key: keyof OwnerDetails) => (value: string) =>
    setOwner((was) => ({ ...was, [key]: value }));

  useCopilotSurface(
    created !== null
      ? null
      : {
          route: "/admin/new",
          title: "New client",
          realm: "admin",
          fields: [
            { id: "new-client-name", label: "Business name", type: "text", value: name },
            { id: "new-client-slug", label: "Web address", type: "text", value: slug },
            {
              id: "new-client-vertical",
              label: "Business type",
              type: "select",
              value: vertical ?? "",
              options: typeChoices?.map((option) => ({ value: option.value, label: option.label })) ?? null,
            },
            { id: "new-client-owner-name", label: "Owner's name", type: "text", value: owner.name, personal: "name" },
            { id: "new-client-email", label: "Owner's email", type: "text", value: owner.email, personal: "email" },
            { id: "new-client-owner-phone", label: "Owner's mobile", type: "text", value: owner.phone, personal: "phone" },
          ],
          apply: (items) => {
            for (const item of items) {
              const value = asText(item.value);
              if (item.field_id === "new-client-name") setName(value);
              else if (item.field_id === "new-client-slug") setSlug(value);
              else if (item.field_id === "new-client-owner-name") ownerField("name")(value);
              else if (item.field_id === "new-client-email") ownerField("email")(value);
              else if (item.field_id === "new-client-owner-phone") ownerField("phone")(value);
              else if (item.field_id === "new-client-vertical") {
                const option = typeChoices?.find((row) => row.value === item.value);
                if (option) {
                  setVertical(option.value);
                  setTypeMissing(false);
                }
              }
            }
          },
        },
  );

  // Ends the form, so the button that sends the invitation stands under who it goes to.
  const ownerPanel = (
            <Section panel title="The owner">
            <p className="-mt-2 mb-4 text-body text-ink-muted">Their invitation is sent when you create the account.</p>
            <fieldset className="space-y-5">
              <legend className="sr-only">The owner — their invitation is sent when you create the account</legend>
              <label className="block min-w-0">
                <span className={FIELD_LABEL}>Name</span>
                <input
                  id="new-client-owner-name"
                  value={owner.name}
                  maxLength={200}
                  onChange={(e) => ownerField("name")(e.target.value)}
                  autoComplete="off"
                  className={FIELD}
                />
              </label>
              <label className="block min-w-0">
                <span className={FIELD_LABEL}>Email</span>
                <input
                  {...valid.field("email", "Enter the owner's email address.")}
                  id="new-client-email"
                  type="email"
                  required
                  value={owner.email}
                  onChange={(e) => ownerField("email")(e.target.value)}
                  placeholder="owner@business.com"
                  autoComplete="off"
                  className={FIELD}
                />
                {valid.error("email")}
              </label>
              <label className="block min-w-0">
                <span className={FIELD_LABEL}>Mobile</span>
                <input
                  id="new-client-owner-phone"
                  value={owner.phone}
                  inputMode="tel"
                  placeholder="+919876543210"
                  autoComplete="off"
                  onChange={(e) => ownerField("phone")(e.target.value)}
                  className={`${FIELD} font-mono`}
                />
              </label>
            </fieldset>
            <div className="mt-5 space-y-3 border-t border-line pt-4">
            {createTenant.error && (
              <ProblemNotice error={createTenant.error} shownAtField={slugRefusalShown ? ["slug"] : []} />
            )}
            <div className="space-y-2">
            <ActionButton
              type="submit"
              title={refusal ?? undefined}
              status={createTenantFeedback.status}
              disabled={Boolean(refusal)}
            >
              <Building2 aria-hidden className="h-4 w-4" />
              Create and invite
            </ActionButton>
            {refusal && <p className="text-meta text-ink-muted">{refusal}</p>}
            </div>
            </div>
            </Section>
  );

  return (
    <PageStack>
      <PageTop
        summary="Creates the account and invites its owner, together. The owner fills in their business after they join."
        back={created ? { href: "/admin", label: "Back to clients" } : undefined}
        actions={
          created ? (
            <Link href={`/admin/tenants/${created.id}`} className={PRIMARY_BUTTON}>
              Open client
            </Link>
          ) : undefined
        }
      />

      {created ? (
        <>
          <Panel>
          <NoticeBox
            tone="ok"
            title="Account created and owner invited"
          >
            <p className="mt-1">
              Live at <MonoValue className="font-semibold">/c/{created.slug}</MonoValue>, status{" "}
              <span className="font-semibold">{sentenceCase(created.status)}</span>. The invitation is on its
              way to <MonoValue>{created.email}</MonoValue>; the link is never shown here.
            </p>
          </NoticeBox>
          </Panel>
          <NextSteps created={created} />
        </>
      ) : (
          <form
            noValidate
            onSubmit={valid.onSubmit(() => {
              if (vertical === null) {
                setTypeMissing(true);
                return;
              }
              createTenant.mutate(
                {
                  name,
                  slug: derivedSlug || null,
                  vertical_template: vertical,
                  owner: {
                    email: owner.email.trim(),
                    name: owner.name.trim() || null,
                    phone_e164: owner.phone.trim() || null,
                  },
                },
                {
                  onSuccess: (account) =>
                    setCreated({
                      id: account.id,
                      slug: account.slug,
                      status: account.status,
                      email: owner.email.trim(),
                    }),
                },
              );
            })}
          >
            <PageColumns
              side={ownerPanel}
            >
            <Section panel title="The business">
            <div className="space-y-5">
            <div className="grid grid-cols-1 gap-x-4 gap-y-5 sm:grid-cols-2">
            <label className="block min-w-0">
              <span className={FIELD_LABEL}>Business name</span>
              <input
                {...valid.field("name", "Give this client its business name.")}
                id="new-client-name"
                required
                minLength={2}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={examples.orgName}
                className={FIELD}
              />
              {valid.error("name")}
            </label>

            <label className="block min-w-0">
              <span className={FIELD_LABEL}>Web address</span>
              <input
                {...valid.field(
                  "slug",
                  "Choose the web address for this client.",
                  slugRefusalShown ? SLUG_REFUSAL_ID : undefined,
                )}
                {...(slugRefusalShown ? { "aria-invalid": true as const } : {})}
                id="new-client-slug"
                required={mustChooseSlug}
                minLength={mustChooseSlug ? 3 : undefined}
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                placeholder={previewSlug(name) || examples.orgSlug}
                autoComplete="off"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                className={`${FIELD} font-mono`}
              />
              {valid.error("slug") ??
                (slugRefusalShown && <FieldMessage id={SLUG_REFUSAL_ID}>{slugRefusal}</FieldMessage>)}
              <span className={FIELD_HINT}>
                In every link the client uses; it cannot be changed later.{" "}
                {mustChooseSlug ? (
                  <span className="text-ink">
                    We cannot build a web address out of that business name, so choose one:
                    3–40 characters of a–z, 0–9 and -.
                  </span>
                ) : (
                  <>
                    Left blank: <MonoValue>{derivedSlug || "—"}</MonoValue>.
                  </>
                )}
              </span>
            </label>
            </div>

            <fieldset>
              <legend className={`${FIELD_LABEL} flex items-center gap-1`}>
                Business type
                <InfoTip label="business type" align="start">
                  Sets up the lead fields the agent collects, which become this client&apos;s
                  lead columns.
                </InfoTip>
              </legend>
              {businessTypes.error || !typeChoices ? (
                businessTypes.error ? (
                  <ProblemNotice error={businessTypes.error} onRetry={() => void businessTypes.refetch()} />
                ) : (
                  <Skeleton rows={2} label="Loading the business types" />
                )
              ) : (
              <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {typeChoices.map((option) => (
                  <label
                    key={option.value}
                    className={`${CHOICE_CARD} ${vertical === option.value ? CHOICE_ON : CHOICE_OFF}`}
                  >
                    <input
                      type="radio"
                      name="vertical"
                      aria-describedby={typeMissing ? "new-client-vertical-error" : undefined}
                      className="sr-only"
                      checked={vertical === option.value}
                      onChange={() => {
                        setVertical(option.value);
                        setTypeMissing(false);
                      }}
                    />
                    {vertical === option.value && (
                      <CheckCircle2 aria-hidden className="absolute right-2 top-2 h-4 w-4 text-brand" />
                    )}
                    <span className="block pr-6 text-body font-semibold text-ink">{option.label}</span>
                    <span className="mt-0.5 block text-meta text-ink-muted">{option.hint}</span>
                  </label>
                ))}
              </div>
              )}
              {typeMissing && (
                <FieldMessage id="new-client-vertical-error">Choose the business type.</FieldMessage>
              )}
            </fieldset>

            </div>
            </Section>

            </PageColumns>
          </form>
      )}
    </PageStack>
  );
}
