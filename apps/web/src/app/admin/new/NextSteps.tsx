"use client";

import Link from "next/link";

import { Section } from "@/components/console/section";
import { Why } from "@/components/why";
import { viewAsHref } from "@/lib/api/session";
import { Term } from "@/lib/glossary";

/** What the operator does next for a client just created and invited. */
export function NextSteps({ created }: { created: { id: string; slug: string } }) {
  return (
      <Section panel title="What happens next">
        {/* The account this wizard just created is immediately HELD on gates that each
            have a working screen — KYC and commercial terms — and this card used to name
            neither, so the account dropped silently into /admin/holds to be discovered
            later from a queue instead of continued now from the flow that created it
            (ux-audit F-7). The links, in the order the holds bite; then the
            genuinely-manual items. */}
        <ol className="divide-y divide-line text-body text-ink-muted [&>li]:py-3 [&>li:first-child]:pt-0 [&>li:last-child]:pb-0">
          <li className="flex gap-3">
            <Place n={1} />
            <span>
              Free trial started.{" "}
              <Link
                href={`/admin/tenants/${created.id}/credits`}
                className="rounded-sm font-medium text-brand-strong hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2"
              >
                Set different trial terms
              </Link>{" "}
              <Why inline>
                The trial started on the new-account terms, and the owner makes their first
                agent themselves. Terms you set here replace the ones it started with.
              </Why>
            </span>
          </li>
          <li className="flex gap-3">
            <Place n={2} />
            <span>
              Owner fills in their business.{" "}
              <a
                href={viewAsHref(created.slug, "/settings/business")}
                className="rounded-sm font-medium text-brand-strong hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2"
              >
                Help as client
              </a>
            </span>
          </li>
          <li className="flex gap-3">
            <Place n={3} />
            <span>
              <Link
                href={`/admin/tenants/${created.id}/kyc`}
                className="rounded-sm font-medium text-brand-strong hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2"
              >
                Record their identity check
              </Link>{" "}
              <Why inline>Numbers and calls out stay held until it is on file.</Why>
            </span>
          </li>
          <li className="flex gap-3">
            <Place n={4} />
            <span>
              <Link
                href={`/admin/tenants/${created.id}/commercials`}
                className="rounded-sm font-medium text-brand-strong hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2"
              >
                Set their commercial terms
              </Link>{" "}
              <Why inline>Nothing can be billed until the agreement is recorded.</Why>
            </span>
          </li>
          <li className="flex gap-3">
            <Place n={5} />
            {/* D-692: outbound needs verified KYC and the owner's no-cold-calls pledge, and no
                DLT registration; D-693: the owner buys the number in their business's name. */}
            <span>
              Owner gets a number from Go live.{" "}
              <Why inline>
                Once their business is verified, and they accept the no-cold-calls pledge before
                calling out. No <Term id="dlt" /> registration is needed.
              </Why>
            </span>
          </li>
          <li className="flex gap-3">
            <Place n={6} />
            <span>Sign off a test call before going live (by hand)</span>
          </li>
        </ol>
      </Section>
  );
}

/** The step's place. The screen reader hears it from the list itself. */
function Place({ n }: { n: number }) {
  return (
    <span
      aria-hidden
      className="flex size-6 shrink-0 items-center justify-center rounded-full bg-surface-muted text-meta font-semibold tabular-nums text-ink-muted"
    >
      {n}
    </span>
  );
}
