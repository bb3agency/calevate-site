import Link from "next/link";

import { HAIRLINE_LIST } from "@/components/admin/kit";
import { formatPhone } from "@/components/ui";
import type { EngineName, SwitchNumber } from "@/lib/api/engineSwitch";
import { engineInSentence } from "@/lib/engineLabel";

/** Numbers one engine holds and another has to replace, each with the press that replaces it. */
export function NumbersLeft({
  numbers,
  total,
  to,
}: {
  numbers: readonly SwitchNumber[];
  total: number;
  /** The engine whose account the new number is got on. */
  to: EngineName;
}) {
  return (
    <>
      <ul className={HAIRLINE_LIST}>
        {numbers.map((number) => (
          <li
            key={number.number_id}
            className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3"
          >
            <div className="min-w-0">
              <p className="text-body tabular-nums text-ink">{formatPhone(number.e164)}</p>
              <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">
                {number.client}
                {number.answered_by ? `, answered by ${number.answered_by}` : ""}
                {number.calls_for ? `, calls for ${number.calls_for}` : ""}. Held by{" "}
                {engineInSentence(number.held_by)}.
              </p>
            </div>
            <Link
              href={`/admin/tenants/${number.tenant_id}/numbers?add=${to}`}
              className="text-body font-medium text-ink underline underline-offset-4"
              aria-label={`Open ${number.client} to add a number`}
            >
              Add a number
            </Link>
          </li>
        ))}
      </ul>
      {numbers.length < total && (
        <p className="text-meta text-ink-muted">The first {numbers.length} are listed.</p>
      )}
    </>
  );
}
