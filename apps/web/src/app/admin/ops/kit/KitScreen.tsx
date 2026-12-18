"use client";

import { PageTop } from "@/components/console/pageTop";
import { PageStack } from "@/components/console/panel";
import { SECONDARY_BUTTON_SM } from "@/components/ui";

import { CallFlowSection } from "./sections/callFlow";
import { ChartsSection } from "./sections/charts";
import { ContentSection } from "./sections/content";
import { FeedbackSection } from "./sections/feedback";
import { InputsSection } from "./sections/inputs";
import { OverlaysSection } from "./sections/overlays";
import { PipLiveSection } from "./sections/pipLive";
import { StructureSection } from "./sections/structure";

const CONTENTS = [
  { id: "feedback", label: "Feedback" },
  { id: "overlays", label: "Overlays" },
  { id: "inputs", label: "Inputs" },
  { id: "charts", label: "Charts" },
  { id: "structure", label: "Structure" },
  { id: "content", label: "Content" },
  { id: "pip-live", label: "Pip at work" },
  { id: "call-flow", label: "Call flow" },
] as const;

/**
 * The living kit (docs/design/KIT.md): every shared component in every state it has, with
 * real props. Admin realm only — it is the reference the screen lanes build from and the
 * page the browser checks run against, never something a client reaches.
 */
export function KitScreen() {
  return (
    <PageStack>
      <PageTop
        title="Interface kit"
        summary="Every shared component in every state. Screens are built from these and nothing else."
      />
      <nav aria-label="Kit sections" className="flex flex-wrap gap-2">
        {CONTENTS.map((section) => (
          <a
            key={section.id}
            href={`#${section.id}`}
            className={SECONDARY_BUTTON_SM}
          >
            {section.label}
          </a>
        ))}
      </nav>
      <FeedbackSection />
      <OverlaysSection />
      <InputsSection />
      <ChartsSection />
      <StructureSection />
      <ContentSection />
      <PipLiveSection />
      <CallFlowSection />
    </PageStack>
  );
}
