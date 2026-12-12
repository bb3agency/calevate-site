"use client";

import Link from "next/link";
import { use, useState } from "react";
import { ChevronRight, Compass, MessageCircle, Phone } from "lucide-react";

import { PageHeader } from "@/components/console/pageHeader";
import { SECONDARY_BUTTON_SM } from "@/components/ui";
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
    <div className="max-w-2xl space-y-6 pb-12">
      <PageHeader description="Short answers. Pip answers anything else." />
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={() => setStep(0)} className={`${SECONDARY_BUTTON_SM} inline-flex items-center gap-1.5`}>
          <Compass aria-hidden className="h-4 w-4" />
          Show me around
        </button>
        {phone ? (
          <>
            <a
              href={whatsAppHref(phone)}
              target="_blank"
              rel="noopener noreferrer"
              className={`${SECONDARY_BUTTON_SM} inline-flex items-center gap-1.5`}
            >
              <MessageCircle aria-hidden className="h-4 w-4" />
              Talk to us on WhatsApp
            </a>
            <a href={`tel:${phone}`} className={`${SECONDARY_BUTTON_SM} inline-flex items-center gap-1.5`}>
              <Phone aria-hidden className="h-4 w-4" />
              Call us
            </a>
          </>
        ) : null}
      </div>
      {phone && contact?.hours ? <p className="text-meta text-ink-muted">We answer {contact.hours}.</p> : null}
      <ul className="divide-y divide-line border-y border-line">
        {HELP_PAGES.map((page) => (
          <li key={page.id}>
            <Link
              href={href(`/c/${slug}/help/${page.id}`)}
              className="press flex items-center gap-3 px-1 py-3 hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:min-h-11"
            >
              <span className="min-w-0 flex-1">
                <span className="block font-medium text-ink">{page.title}</span>
                <span className="block text-meta text-ink-muted">{page.line}</span>
              </span>
              <ChevronRight aria-hidden className="h-4 w-4 shrink-0 text-ink-faint" />
            </Link>
          </li>
        ))}
      </ul>
      {step !== null && <TourLayer steps={ACCOUNT_TOUR_STEPS} step={step} onStep={setStep} onClose={() => setStep(null)} />}
    </div>
  );
}
