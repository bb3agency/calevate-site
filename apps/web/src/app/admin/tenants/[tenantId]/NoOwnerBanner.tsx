"use client";

import Link from "next/link";

import { Panel } from "@/components/console/panel";
import { NoticeBox } from "@/components/ui";
import { useOwnerStatus } from "@/lib/api/onboarding";

import { OwnerInvitePanel } from "./OwnerInvitePanel";

/**
 * "No owner invited yet": an account nobody can sign in to and nobody has been invited
 * into, with the invite right here (D-695). Such accounts were left when creating an
 * account and inviting its owner were separate steps. While an invitation is out and
 * unused, a quieter line says so instead.
 *
 * Renders nothing while loading or on a failed read: the tenant page carries on without it.
 */
export function NoOwnerBanner({ tenantId, slug }: { tenantId: string; slug: string }) {
  const status = useOwnerStatus(tenantId);
  if (status.isPending) return null;
  if (status.isError) {
    return (
      <Panel>
      <p className="text-body text-ink-muted">
        We could not check whether anybody can sign in to this account.
      </p>
      </Panel>
    );
  }
  if (status.data.owner_present) return null;
  if (status.data.invite_pending) {
    return (
      <Panel>
      <p className="text-body text-ink-muted">
        The owner has been invited and has not joined yet.{" "}
        <Link
          href={`/admin/tenants/${tenantId}/invitations`}
          className="font-semibold text-brand-strong hover:underline"
        >
          See the invitation
        </Link>
      </p>
      </Panel>
    );
  }
  return (
    <Panel className="space-y-5">
      <NoticeBox
        tone="warn"
        title="No owner invited yet"
      >
        <p className="mt-1">
          Nobody can sign in to this account. Invite the owner below.
        </p>
      </NoticeBox>
      <OwnerInvitePanel created={{ id: tenantId, slug }} />
    </Panel>
  );
}
