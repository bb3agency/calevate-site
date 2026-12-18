import type { ReactNode } from "react";

import { Panel } from "@/components/console/panel";
import { Disclosure } from "@/components/ui";

/**
 * One panel of a client's page that starts folded, for what an operator looks up now and then.
 * `subtitle` carries the fact a closed panel would otherwise hide, so most visits need no press;
 * whatever has gone wrong inside passes `defaultOpen` and shows itself.
 *
 * `Disclosure` and not `FoldPanel`: these pages' blocks are `h3` under the client's `h1` and the
 * page's `h2`, and native `<details>` keeps the folded words findable with the browser's own search.
 */
export function FoldedPanel({
  title,
  subtitle,
  status,
  defaultOpen = false,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  status?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <Panel>
      <Disclosure
        variant="row"
        headingLevel={3}
        title={title}
        subtitle={subtitle}
        status={status}
        defaultOpen={defaultOpen}
      >
        {children}
      </Disclosure>
    </Panel>
  );
}
