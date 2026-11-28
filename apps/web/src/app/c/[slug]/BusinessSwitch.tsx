"use client";

/**
 * SWITCH BUSINESS WITHOUT SIGNING OUT (W12.6). The account name in the sidebar's footer
 * opens the businesses this login can open (`GET /v1/auth/client/accounts`, the same read
 * `/c` chooses from) when there is more than one; with one, it stays the plain name.
 *
 * Choosing one LOADS THE PAGE AFRESH at `/c/<slug>` rather than routing inside the app, so
 * nothing read for this business stays in the query cache while the next one is shown; the
 * realm's session is the same login, so nobody signs in again (D-177's client realm only).
 * An operator viewing an account is in no business's login and gets no switcher.
 */

import { useQuery } from "@tanstack/react-query";
import { ChevronsUpDown } from "lucide-react";
import type { ReactNode } from "react";

import { Menu, type MenuItem } from "@/components/arc/menu";
import { MY_ACCOUNTS_KEY, listMyAccounts, type MyAccount } from "@/lib/authn/myAccounts";
import { lookup } from "@/lib/lookup";

export const SWITCH_LABEL = "Switch business";

const ROLE_WORD: Readonly<Record<string, string>> = { owner: "Owner", staff: "Team" };

export function businessItems(accounts: readonly MyAccount[], current: string, open: (slug: string) => void): MenuItem[] {
  return accounts.map((account) => ({
    id: account.slug,
    label: account.name,
    hint: account.slug === current ? "Open now" : (lookup(ROLE_WORD, account.role) ?? undefined),
    disabled: account.slug === current,
    onSelect: () => open(account.slug),
  }));
}

export function BusinessSwitch({
  slug,
  name,
  viewing,
  className,
  children,
}: {
  slug: string;
  /** This business's name, for the button's accessible name. */
  name: string | null;
  /** An operator's view-as session: no login of the business, so nothing to switch to. */
  viewing: boolean;
  className: string;
  /** The identity row's contents: the avatar, the name and the seat. */
  children: ReactNode;
}) {
  const accounts = useQuery({ queryKey: MY_ACCOUNTS_KEY, queryFn: listMyAccounts, retry: false, enabled: !viewing });
  // Still reading, or the read failed: the plain name, as for a login in one business. The
  // switcher is a shortcut; the `/c` picker still lists them all.
  if (viewing || accounts.isPending || accounts.isError || accounts.data.accounts.length < 2) {
    return <div className={className}>{children}</div>;
  }
  const list = accounts.data.accounts;
  return (
    <Menu
      label="Your businesses"
      align="start"
      side="top"
      items={businessItems(list, slug, (next) => window.location.assign(`/c/${next}`))}
      trigger={
        <button
          type="button"
          aria-label={name ? `${SWITCH_LABEL}. Open now: ${name}` : SWITCH_LABEL}
          title={SWITCH_LABEL}
          className={`${className} press w-full text-left hover:bg-ink/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand`}
        >
          {children}
          <ChevronsUpDown aria-hidden className="ml-auto h-4 w-4 shrink-0 text-ink-faint" />
        </button>
      }
    />
  );
}
