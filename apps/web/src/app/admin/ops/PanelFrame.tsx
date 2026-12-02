import type { ReactNode } from "react";

import { Section } from "@/components/console/section";

/** An operations panel under its own heading, or bare inside a step that already names it. */
export function PanelFrame({
  title,
  description,
  info,
  children,
}: {
  title: string | null;
  description?: ReactNode;
  info?: ReactNode;
  children: ReactNode;
}) {
  const body = <div className="space-y-4">{children}</div>;
  if (title === null) return body;
  return (
    <Section title={title} description={description} info={info}>
      {body}
    </Section>
  );
}
