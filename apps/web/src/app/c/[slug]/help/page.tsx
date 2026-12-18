"use client";

import Link from "next/link";
import { use, useState } from "react";
import { ChevronRight, Compass, MessageCircle, Phone } from "lucide-react";

import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "@/components/ui";
import { ACCOUNT_TOUR_STEPS } from "@/lib/accountTour";
import { useSupportContact, whatsAppHref } from "@/lib/api/helpContact";
import { useClientRealm } from "@/lib/api/session";
import { HELP_PAGES } from "@/lib/helpPages";

import { TourLayer } from "../agents/[agentId]/tour/AgentTour";

/**
 * `/c/{slug}/help`: the eight "How WHYB Voice works" pages (W12.3), opened from Help. It also
 * holds the tour and the way to a person, so a phone, whose header has no Help menu, has
 * all of Help here.
 */
export default function HelpIndexPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = use(params);
  const { session, href } = useClientRealm();
  const contact = useSupportContact(session).data;
  const [step, setStep] = useState<number | null>(null);
  const phone = contact?.available ? contact.phone : null;
  return (
    <>
      <PageTop
        summary={
          <>
            Short answers. Pip answers anything else.
            {phone && contact?.hours ? <> We answer {contact.hours}.</> : null}
          </>
        }
        actions={
          <>
            <button type="button" onClick={() => setStep(0)} className={SECONDARY_BUTTON}>
              <Compass aria-hidden className="h-4 w-4" />
              Show me around
            </button>
            {phone ? (
              <>
                <a href={`tel:${phone}`} className={SECONDARY_BUTTON}>
                  <Phone aria-hidden className="h-4 w-4" />
                  Call us
                </a>
                <a href={whatsAppHref(phone)} target="_blank" rel="noopener noreferrer" className={PRIMARY_BUTTON}>
                  <MessageCircle aria-hidden className="h-4 w-4" />
                  Talk to us on WhatsApp
                </a>
              </>
            ) : null}
          </>
        }
      />
      <PageStack>
        <Panel>
          {/* Each row draws the line above it, except the first of each column. */}
          <ul className="-my-3 grid grid-cols-1 gap-x-10 lg:grid-cols-2">
            {HELP_PAGES.map((page) => (
              <li key={page.id} className="border-t border-line first:border-transparent lg:nth-2:border-transparent">
                <Link
                  href={href(`/c/${slug}/help/${page.id}`)}
                  className="press group relative isolate flex h-full items-center gap-3 rounded-md py-3 before:pointer-events-none before:absolute before:-inset-x-3 before:inset-y-0 before:z-below before:rounded-md hover:before:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:min-h-11"
                >
                  <span className="min-w-0 flex-1">
                    <span className="block text-body font-semibold text-ink">{page.title}</span>
                    <span className="block text-meta text-ink-muted">{page.line}</span>
                  </span>
                  <ChevronRight aria-hidden className="h-4 w-4 shrink-0 text-ink-faint group-hover:text-ink" />
                </Link>
              </li>
            ))}
          </ul>
        </Panel>
      </PageStack>
      {step !== null && <TourLayer steps={ACCOUNT_TOUR_STEPS} step={step} onStep={setStep} onClose={() => setStep(null)} />}
    </>
  );
}
