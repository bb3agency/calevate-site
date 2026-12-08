"use client";

/**
 * The team surface (ROADMAP M3, "client staff roles").
 *
 * Three API decisions this module keeps intact rather than smoothing away, because
 * each of them is a rule the screen must not be able to break:
 *
 * - **A role change carries the role the screen was SHOWING.** `expected_role` is a
 *   compare-and-swap (BACKEND-PATTERNS §5): if another owner changed that person in the
 *   meantime the API answers 409 rather than applying a click made against a stale
 *   picture. So the mutation takes the value the row rendered, never a value re-read
 *   from a cache at submit time.
 * - **Addresses are on the managers' read only.** `GET /v1/members` (`org:read`, a picker)
 *   carries no email; `GET /v1/team/members` (`org:manage`) carries each colleague's
 *   address and the date they joined (D-660); the invitation list carries the full
 *   invited address (D-436).
 * - **The invitation token is returned exactly once.** It is never stored (only its
 *   SHA-256 is) and there is no endpoint that can show it again, so the create response
 *   is held in component state and deliberately NOT written into the query cache — a
 *   cached credential outlives the moment it was needed.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { CLIENT_ACCEPT_INVITE_PATH } from "@/lib/authn/clientAuthn";
import { LINK_TOKEN_PARAM } from "@/lib/authn/useLinkToken";
import { lookup } from "@/lib/lookup";

import { accountAction, withAccountCode } from "./accountCode";
import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type Member = Schemas["MemberOut"];
/** A colleague with their address — `GET /v1/team/members`, `org:manage` only. */
export type TeamMember = Schemas["MemberContactOut"];
export type PendingInvitation = Schemas["InvitationOut"];
export type CreatedInvitation = Schemas["InvitationCreatedOut"];
export type ResentInvitation = Schemas["ResentInvitationOut"];
export type MemberRemoved = Schemas["MemberRemovedOut"];
export type MemberRole = Schemas["MemberRoleIn"]["role"];

export const teamKeys = {
  members: (org: string) => ["members", org] as const,
  roster: (org: string) => ["members", org, "roster"] as const,
  invitations: (org: string) => ["invitations", org] as const,
};

export function useMembers(session: Session, options: { enabled?: boolean } = {}): UseQueryResult<Member[]> {
  return useQuery({
    queryKey: teamKeys.members(session.orgSlug),
    queryFn: () => apiRequest<Member[]>(session, "/v1/members"),
    enabled: options.enabled ?? true,
    // A team changes when somebody on this screen changes it; the mutations below
    // invalidate the key when they do.
    staleTime: 60_000,
  });
}

/**
 * The team WITH email addresses and join dates, for the people who manage it.
 *
 * `org:manage` on the server — owners hold it, staff do not. Gate the call on the
 * permission (`enabled: false` for a staff session) so a staff screen does not render a
 * 403 as an outage. Keyed under `teamKeys.members`, so every team mutation below
 * invalidates it with the plain list.
 */
export function useTeamMembers(
  session: Session,
  options: { enabled?: boolean } = {},
): UseQueryResult<TeamMember[]> {
  return useQuery({
    queryKey: teamKeys.roster(session.orgSlug),
    queryFn: () => apiRequest<TeamMember[]>(session, "/v1/team/members"),
    enabled: options.enabled ?? true,
    staleTime: 60_000,
  });
}

export function usePendingInvitations(session: Session): UseQueryResult<PendingInvitation[]> {
  return useQuery({
    queryKey: teamKeys.invitations(session.orgSlug),
    queryFn: () => apiRequest<PendingInvitation[]>(session, "/v1/invitations"),
    staleTime: 60_000,
  });
}

/** Both lists move together: accepting, revoking and removing all touch each other. */
/** Mirrors `tenancy/routes.invite_owner_confirmation`: bound to the address. */
export function inviteOwnerConfirmation(session: Session, email: string): string {
  return `${accountAction(session, "invite_owner")}:${email.trim().toLowerCase()}`;
}

/** Mirrors `tenancy/routes.promote_owner_confirmation`: bound to the person. */
export function promoteOwnerConfirmation(session: Session, userId: string): string {
  return `${accountAction(session, "promote_owner")}:${userId}`;
}

function invalidateTeam(client: ReturnType<typeof useQueryClient>, org: string) {
  void client.invalidateQueries({ queryKey: teamKeys.members(org) });
  void client.invalidateQueries({ queryKey: teamKeys.invitations(org) });
}

export function useSetMemberRole(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      userId,
      role,
      expectedRole,
    }: {
      userId: string;
      role: MemberRole;
      /** What the row was showing when the button was pressed — the CAS guard. */
      expectedRole: MemberRole;
    }) => {
      const path = `/v1/members/${userId}`;
      const body = { role, expected_role: expectedRole };
      if (role !== "owner" || expectedRole === "owner") {
        return apiRequest<Member>(session, path, { method: "PATCH", body });
      }
      const action = promoteOwnerConfirmation(session, userId);
      return withAccountCode(action, "Making a colleague an owner of this account.", () =>
        apiRequest<Member>(session, path, { method: "PATCH", body, confirmAction: action }),
      );
    },
    // On a refusal too: `member_role_changed_elsewhere` means the row's role is stale, and
    // until the list is re-read every retry sends the same stale `expected_role` and is
    // refused again.
    onSettled: () => invalidateTeam(client, session.orgSlug),
  });
}

export function useRemoveMember(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) =>
      apiRequest<MemberRemoved>(session, `/v1/members/${userId}`, { method: "DELETE" }),
    // On a refusal too: the person may already be gone, or have become the last owner.
    onSettled: () => invalidateTeam(client, session.orgSlug),
  });
}

export function useInviteMember(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ email, role }: { email: string; role: MemberRole }) => {
      const body = { email, role };
      if (role !== "owner") {
        return apiRequest<CreatedInvitation>(session, "/v1/invitations", { method: "POST", body });
      }
      const action = inviteOwnerConfirmation(session, email);
      return withAccountCode(action, "Inviting an owner of this account.", () =>
        apiRequest<CreatedInvitation>(session, "/v1/invitations", {
          method: "POST",
          body,
          confirmAction: action,
        }),
      );
    },
    onSuccess: () => invalidateTeam(client, session.orgSlug),
  });
}

export function useRevokeInvitation(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (invitationId: string) =>
      apiRequest<PendingInvitation>(session, `/v1/invitations/${invitationId}`, {
        method: "DELETE",
      }),
    onSuccess: () => invalidateTeam(client, session.orgSlug),
  });
}

/**
 * Send a pending invitation again. The server mails a NEW link and the earlier one stops
 * working, so the response carries no token either; it is spaced two minutes apart.
 */
export function useResendInvitation(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (invitationId: string) =>
      apiRequest<ResentInvitation>(session, `/v1/invitations/${invitationId}/resend`, {
        method: "POST",
      }),
    onSuccess: () => invalidateTeam(client, session.orgSlug),
  });
}

/**
 * What the two roles actually mean, in the words a business owner uses.
 *
 * Kept beside the control that sets them rather than in a tooltip: "owner" and "staff"
 * are OUR words, and someone deciding whether a receptionist should be one is deciding
 * about billing access and full phone numbers without being told so anywhere else.
 * The list mirrors `ROLE_PERMISSIONS` in `apps/api/core/rbac.py` — if that table gains
 * a permission that matters to a client, this copy is the other half of the change.
 */
export const ROLE_COPY: Record<string, { label: string; can: string }> = {
  owner: {
    label: "Owner",
    can: "Everything: billing, campaigns, team, full numbers.",
  },
  staff: {
    label: "Staff",
    can: "Leads, calls and agents. No billing or team; numbers masked.",
  },
};

/**
 * The words for whose seat this is, under the account name in the sidebar. An operator
 * viewing the account carries their OWN role (`superadmin`, `operator`, …), which is not a
 * role in this account, so it reads as what they are doing here. `null` while unknown.
 */
export function seatLabel(me: { role: string | null; impersonating: boolean } | undefined): string | null {
  if (me === undefined) return null;
  if (me.impersonating) return "Operator, viewing";
  if (me.role === null) return null;
  return lookup(ROLE_COPY, me.role)?.label ?? "Team member";
}

/**
 * Where an invite link points, and the parameter its token rides in — ONE definition.
 *
 * `settings/team/page.tsx` built `${origin}/invite?token=…` inline once, and two
 * spellings of one URL is how `/invite` came to be a 404 for eight days while the team
 * screen handed the link to owners. This is where they were promised to land.
 *
 * IT NOW POINTS AT `/auth/accept-invitation` (D-177). There were two invite pages —
 * the Clerk-era `/invite`, which asked an invitee to sign up with a vendor first, and
 * D-174's `/auth/accept-invitation`, which takes a password and creates the account in
 * the same call. Two ways to redeem one invitation is a defect by CLAUDE.md even while
 * both work, so newly minted links name the surviving page directly and `/invite`
 * survives only as a redirect for the links already sitting in people's inboxes.
 *
 * Both constants are RE-EXPORTS rather than new values: `CLIENT_ACCEPT_INVITE_PATH` and
 * `LINK_TOKEN_PARAM` are owned by `lib/authn/`, which owns the page. Restating them here
 * is how the two spellings would come back.
 *
 * `origin` is a parameter rather than read from `window` here so the function is usable
 * during server rendering, where the team screen falls back to a relative link.
 */
export const INVITE_PATH = CLIENT_ACCEPT_INVITE_PATH;
export const INVITE_TOKEN_PARAM = LINK_TOKEN_PARAM;

export function inviteLink(token: string, origin?: string): string {
  const path = `${INVITE_PATH}?${INVITE_TOKEN_PARAM}=${encodeURIComponent(token)}`;
  return origin ? `${origin}${path}` : path;
}
