"use client";

/**
 * THE HEADER'S HELP MENU (W12.3, W12.4): Ask Pip, the "How WHYB Voice works" pages, the
 * account tour, and a person to talk to.
 *
 * "Talk to us" is offered only once the console holds a support number AND the hours it is
 * answered (`GET /v1/help/contact`): until the founder names who answers, the menu offers
 * Pip and the pages and no dead line. A WhatsApp chat opens in a new tab so the console
 * stays where it was.
 *
 * The tour is the agent tour's layer (`TourLayer`) with the account's four steps; it opens
 * only from here, and closing it gives focus back to this button.
 */

import { CircleHelp, Compass, MessageCircle, Phone } from "lucide-react";
import { useRef, useState } from "react";

import { Menu, type MenuItem } from "@/components/arc/menu";
import { PipIcon } from "@/components/illustration/pip";
import { useSupportContact, whatsAppHref } from "@/lib/api/helpContact";
import { useClientRealm } from "@/lib/api/session";
import { ACCOUNT_TOUR_STEPS } from "@/lib/accountTour";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { openAssistant } from "@/lib/copilot/launcher";

import { TourLayer } from "./agents/[agentId]/tour/AgentTour";

export const HELP_LABEL = "Help";

export function HelpMenu({ slug }: { slug: string }) {
  const { session, href } = useClientRealm();
  const contact = useSupportContact(session).data;
  const trigger = useRef<HTMLButtonElement>(null);
  const [step, setStep] = useState<number | null>(null);

  const items: MenuItem[] = [
    {
      id: "pip",
      label: `Ask ${ASSISTANT_NAME}`,
      icon: <PipIcon className="h-4 w-4" />,
      onSelect: () => openAssistant(),
    },
    { id: "pages", label: "How WHYB Voice works", icon: <CircleHelp className="h-4 w-4" />, href: href(`/c/${slug}/help`) },
    { id: "tour", label: "Show me around", icon: <Compass className="h-4 w-4" />, onSelect: () => setStep(0) },
  ];
  if (contact?.available && contact.phone) {
    const phone = contact.phone;
    items.push(
      {
        id: "whatsapp",
        label: "Talk to us on WhatsApp",
        icon: <MessageCircle className="h-4 w-4" />,
        hint: contact.hours ?? undefined,
        separated: true,
        onSelect: () => window.open(whatsAppHref(phone), "_blank", "noopener,noreferrer"),
      },
      {
        id: "call",
        label: "Call us",
        icon: <Phone className="h-4 w-4" />,
        hint: contact.hours ?? undefined,
        onSelect: () => {
          window.location.href = `tel:${phone}`;
        },
      },
    );
  }

  const close = () => {
    setStep(null);
    requestAnimationFrame(() => trigger.current?.focus());
  };

  return (
    <>
      <Menu
        label={HELP_LABEL}
        items={items}
        trigger={
          <button
            ref={trigger}
            type="button"
            aria-label={HELP_LABEL}
            title={HELP_LABEL}
            className="press relative flex h-9 w-9 items-center justify-center rounded-md border border-line bg-surface text-ink-muted hover:bg-ink/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 data-[state=open]:bg-ink/[0.04] data-[state=open]:text-ink touch:h-11 touch:w-11"
          >
            <CircleHelp aria-hidden className="h-4 w-4" />
          </button>
        }
      />
      {step !== null && <TourLayer steps={ACCOUNT_TOUR_STEPS} step={step} onStep={setStep} onClose={close} />}
    </>
  );
}
