"use client";

import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import Link from "next/link";
import { useState } from "react";

import { DataTable } from "@/components/console/dataTable";
import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import {
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON,
  Skeleton,
  formatCount,
  formatCountOf,
} from "@/components/ui";
import { ConfirmDialog } from "@/components/confirmDialog";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { useActAccess, useMe } from "@/lib/api/hooks";
import { latestFailure } from "@/lib/api/latestOutcome";
import {
  ROLE_COPY,
  useMembers,
  usePendingInvitations,
  useRemoveMember,
  useResendInvitation,
  useRevokeInvitation,
  useSetMemberRole,
  useTeamMembers,
  type Member,
  type MemberRole,
} from "@/lib/api/members";
import { useBulkLeads } from "@/lib/api/leads";
import { useClientRealm } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { asText } from "@/lib/copilot/types";

import { ROLES } from "./roles";
import { InviteInline } from "./InviteForm";
import { teamColumns, type TeamRow } from "./teamRows";

/**
 * Team — who has access to this account, and who may change that (ROADMAP M3).
 *
 * Until this screen existed, adding a colleague or taking someone's access away was a
 * support ticket that ended with a WHYB Voice operator running SQL. Three things about it
 * are decisions rather than layout:
 *
 * 1. **Every refusal is explained WHERE the control is.** A `staff` member sees the
 *    people list with no buttons and one sentence saying why; an impersonating operator
 *    (D-22) sees the same list and a different sentence. `useWriteAccess` is the one
 *    place in this app that answers "may this session write", and it distinguishes
 *    "you may not" from "we could not find out" — which matters here more than anywhere,
 *    because a dead Remove button on a permissions screen reads as a broken product and
 *    gets filed as one.
 * 2. **§52's rule, on a screen where the empty state is a security claim.** "You are the
 *    only person on this account" printed over a FAILED request is an invitation to
 *    re-invite people who already have access — and, worse, a quiet answer of "nobody
 *    else has access" to somebody who came here to check exactly that. Loading is a
 *    skeleton, failure is the refusal notice and nothing else, and the empty state is
 *    reachable only through a list the server actually sent.
 * 3. **The invite link is shown once and is never cached.** The API returns the raw
 *    token in the create response and cannot produce it again (only its SHA-256 is
 *    stored). It lives in component state until the page is left.
 *
 * Two API rules the screen renders rather than re-derives: you cannot change your own
 * role or remove yourself (the row says so instead of offering a control the server
 * refuses), and the last owner cannot be demoted or removed (the API is the authority;
 * the note under the list says the rule out loud so it is not discovered as an error).
 */

export function TeamScreen() {
  const { session, href } = useClientRealm();
  const me = useMe(session);
  const members = useMembers(session);
  const invitations = usePendingInvitations(session);

  /**
   * `org:manage` — the permission the API requires for every write on this surface.
   * Reading the team is `org:read`, so a support session keeps the list and loses the
   * buttons, which is exactly the split the endpoints implement. ⚠ THE REASON FOR THAT
   * SPLIT CHANGED: it used to be D-22 refusing `org:manage` to an impersonating operator;
   * it is now the named act below, because the permission itself came back.
   */
  // `useActAccess`, NOT `useWriteAccess`: a view-as operator KEEPS `org:manage`
  // (D-587 made it writable), and the server then refuses `org.membership` inside it —
  // an invitation is an access grant that outlives the session. Asking only the
  // permission rendered working Invite and Remove buttons that the API refused.
  const write = useActAccess(
    session,
    "org:manage",
    "org.membership",
    "change who is on this team",
  );

  const changeRole = useSetMemberRole(session);
  // The staged Save button leaves the row once the role lands, so the change is confirmed
  // in a toast; refusals stay in the notices above the table.
  const changeRoleFeedback = useActionFeedback(changeRole, {
    errorDisplay: "inline",
    successToast: (_data, vars) => `Role changed to ${ROLE_COPY[vars.role].label}`,
  });
  const remove = useRemoveMember(session);
  const removeFeedback = useActionFeedback(remove, { errorDisplay: "inline" });
  // The removed person's leads, handed to the owner in one move (e2e audit OB-35): the
  // same bulk action the Leads screen runs, scoped to the leads still assigned to them.
  const handover = useBulkLeads(session);
  const handoverFeedback = useActionFeedback(handover, { errorDisplay: "inline" });
  const revoke = useRevokeInvitation(session);
  // A cancelled invitation leaves the table, so its outcome is said in a toast.
  const revokeFeedback = useActionFeedback(revoke, {
    errorDisplay: "inline",
    successToast: "Invitation cancelled",
  });
  const resend = useResendInvitation(session);
  // A message sent, and on a phone it is sent from a menu that has closed: said in a toast.
  const resendFeedback = useActionFeedback(resend, {
    errorDisplay: "inline",
    successToast: "Invitation sent again",
  });

  /*
   * THE ADDRESS AND THE ROLE ARE HELD HERE, not in `InviteForm`, because the copilot
   * declaration below reads both — an assistant told "the invite box is empty" while it
   * is filled in has been handed a fact about the screen that is not true of the screen.
   */
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<MemberRole>("staff");

  /**
   * The colleague an owner has asked to remove, held until they confirm it.
   *
   * "Remove" used to revoke a person's access to the whole account on one click, from a
   * button styled `SECONDARY_BUTTON_SM` — the same visual class as a benign action, which
   * is the pairing NN/g names as dangerous UX. The page then reported how many leads were
   * left stranded, which is a consequence disclosed AFTER the fact; the dialog says it
   * before.
   *
   * The whole member, so the dialog can name the person. "Remove this member?" confirms
   * that a removal was intended and says nothing about whose.
   */
  const [removing, setRemoving] = useState<Member | null>(null);

  /* Colleagues' email addresses are owner-only (`org:manage`), so the roster is not even
     requested for a session that may not read it, or while `/v1/me` has not said. The
     column appears only when the roster arrived; a failed read says so under the table
     rather than passing for a team with no addresses. */
  const mayReadRoster =
    me.data !== undefined && me.data.permissions.includes("org:manage");
  const roster = useTeamMembers(session, { enabled: mayReadRoster });
  const emailById = new Map<string, string>();
  if (roster.data) for (const person of roster.data) emailById.set(person.id, person.email);

  /* `.data`, never `.data ?? []` — the difference between "the server said none" and
     "the server did not answer" is this screen's whole honesty (§52). */
  const people = members.data;
  // `Array.isArray`, not a cast: a list endpoint answering with anything else is no list.
  const pending = Array.isArray(invitations.data) ? invitations.data : undefined;
  const myId = me.data?.user_id ?? null;

  /*
   * THE TEAM, DECLARED TO THE ASSISTANT (`lib/copilot/registry.ts`).
   *
   * ## Not one colleague's name or address
   *
   * Every row on this screen is a real person and their email. The counts and the ROLE
   * SPLIT are what answer the questions this screen is opened with — "who can change
   * billing", "why can my receptionist not export leads" — and they name nobody.
   *
   * ## The invite address is declared, and is neither writable nor sent
   *
   * It is `personal: "email"`, so it leaves as `«EMAIL_1»` (D-127 G-2), and it is
   * `writable: false` because inviting somebody into a business's account is a decision
   * about a specific human being; an assistant that invented an address would be handing
   * a stranger the client's CRM. The ROLE beside it IS writable: it is a two-value enum,
   * it is the half people actually get wrong, and it grants nothing on its own — nobody
   * is invited until the owner presses the button.
   */
  useCopilotSurface({
    route: "/c/{slug}/settings/team",
    title: "Who is on this team",
    realm: "client",
    fields: [
      {
        id: "team-invite-email",
        label: "Email address to invite",
        type: "text",
        value: email,
        writable: false,
        personal: "email",
        help: `Typed by the owner. ${ASSISTANT_NAME} is told whether it is filled in, never what it says.`,
      },
      {
        id: "team-invite-role",
        label: "What the invited person may do",
        type: "select",
        value: role,
        options: ROLES.map((value) => ({
          value,
          label: ROLE_COPY[value].label,
        })),
        help: "Owner can change billing and settings; staff works the leads.",
      },
    ],
    facts: [
      {
        key: "state",
        label: "What is on screen",
        value: people
          ? "the team below has loaded"
          : members.error
            ? "the team failed to load, so nobody is listed"
            : "still loading",
      },
      {
        key: "members",
        label: "People on the account",
        value: people ? String(people.length) : "not known",
      },
      {
        key: "role_split",
        label: "How many hold each role",
        value: people
          ? ROLES.map(
              (value) =>
                `${value}: ${people.filter((member) => member.role === value).length}`,
            ).join(", ")
          : "not known",
      },
      {
        key: "pending_invitations",
        label: "Invitations sent and not yet accepted",
        value: pending ? String(pending.length) : "not known",
      },
      {
        key: "may_change",
        label: "May this session invite, re-role or remove anyone?",
        value: write.allowed
          ? "yes"
          : `no — ${write.reason ?? "no reason given"}`,
      },
    ],
    apply: (items) => {
      for (const item of items) {
        if (item.field_id !== "team-invite-role") continue;
        const next = ROLES.find((value) => value === asText(item.value));
        if (next !== undefined) setRole(next);
      }
    },
  });

  const rows: TeamRow[] = [
    ...(people ?? []).map((member) => ({
      kind: "member" as const,
      id: `member-${member.id}`,
      member,
      email: emailById.get(member.id) ?? null,
    })),
    ...(pending ?? []).map((invitation) => ({
      kind: "invite" as const,
      id: `invite-${invitation.id}`,
      invitation,
    })),
  ];
  const columns = teamColumns({
    myId,
    canManage: write.allowed,
    restriction: write.reason,
    showEmail: roster.data !== undefined,
    busyMember:
      changeRole.isPending
        ? (changeRole.variables?.userId ?? null)
        : remove.isPending
          ? (remove.variables ?? null)
          : null,
    busyInvite: revoke.isPending ? (revoke.variables ?? null) : null,
    resendingInvite: resend.isPending ? (resend.variables ?? null) : null,
    roleStatus: changeRole.variables
      ? { id: changeRole.variables.userId, status: changeRoleFeedback.status }
      : null,
    resendStatus: resend.variables ? { id: resend.variables, status: resendFeedback.status } : null,
    revokeStatus: revoke.variables ? { id: revoke.variables, status: revokeFeedback.status } : null,
    onRole: (member, next) =>
      changeRole.mutate({
        userId: member.id,
        role: next,
        // The CAS guard: the role this row was RENDERING, so a change made by another
        // owner in the meantime is reported, not overwritten.
        expectedRole: member.role as MemberRole,
      }),
    onRemove: (member) => setRemoving(member),
    onRevoke: (invitation) => revoke.mutate(invitation.id),
    onResend: (invitation) => resend.mutate(invitation.id),
  });

  const team = (
    <Panel className="space-y-4 empty:hidden">
      {/* A removal refusal belongs inside the dialog while it is open — see below. */}
      {(changeRole.error != null || (remove.error != null && removing == null)) && (
        <ProblemNotice error={latestFailure(changeRole, remove)} />
      )}
      {revoke.error != null && <ProblemNotice error={revoke.error} />}
      {resend.error != null && <ProblemNotice error={resend.error} />}
      {members.error != null && (
        <ProblemNotice error={members.error} onRetry={() => members.refetch()} />
      )}
      {invitations.error != null && (
        <ProblemNotice error={invitations.error} onRetry={() => invitations.refetch()} />
      )}

      {remove.data && (
        <NoticeBox
          tone={handover.isSuccess ? "ok" : "warn"}
          title="Access removed"
          action={
            remove.data.leads_still_assigned > 0 && !handover.isSuccess ? (
              <span className="flex flex-wrap gap-2">
                {myId !== null && (
                  <ActionButton
                    variant="secondary"
                    status={handoverFeedback.status}
                    pendingLabel="Moving…"
                    onClick={() => {
                      const removed = remove.data;
                      if (!removed) return;
                      handover.mutate({
                        lens: { assigned_to: removed.user_id },
                        body: {
                          scope: "filter",
                          action: "assign",
                          assign_to: myId,
                          expected_count: removed.leads_still_assigned,
                        },
                      });
                    }}
                  >
                    Give their leads to me
                  </ActionButton>
                )}
                <Link
                  href={href(`/c/${session.orgSlug}/leads`)}
                  className={SECONDARY_BUTTON}
                >
                  Choose who gets them
                </Link>
              </span>
            ) : undefined
          }
        >
          {handover.isSuccess
            ? `${formatCountOf(handover.data.changed + handover.data.unchanged, "lead")} now with you.`
            : remove.data.leads_still_assigned > 0
              ? `${formatCount(remove.data.leads_still_assigned)} ${
                  remove.data.leads_still_assigned === 1 ? "lead is" : "leads are"
                } still assigned to them.`
              : "No leads to reassign."}
          {handover.error != null && <ProblemNotice error={handover.error} />}
        </NoticeBox>
      )}

      {/* Loading is a skeleton; a failure is the notice above and NOTHING else. There is
          deliberately no "you are the only member" fallback: wrong, it sends an owner off to
          re-invite people who already have access. */}
      {members.isLoading ? (
        <Skeleton rows={4} label="Loading your team" />
      ) : !people ? null : people.length === 0 ? (
        <EmptyState illustration={<EmptySketch kind="leads" />}
          message={<span className="block font-medium text-ink">Nobody is on this account yet</span>}
          hint="Every account has an owner. Try again."
          action={
            <button type="button" className={SECONDARY_BUTTON} onClick={() => void members.refetch()}>
              Try again
            </button>
          }
        />
      ) : (
        <DataTable
          label="People who can sign in, and unused invitations"
          columns={columns}
          rows={rows}
          getRowId={(row) => row.id}
        />
      )}

      {roster.isError && (
        <p className="text-meta text-ink-muted">
          Emails did not load.{" "}
          <button
            type="button"
            onClick={() => void roster.refetch()}
            className="font-medium text-ink underline underline-offset-2 touch:min-h-11"
          >
            Try again
          </button>
        </p>
      )}

      {/* Only from a list the server actually sent empty: over a failed read this sentence
          would tell an owner no unused key to their account exists. */}
      {pending && pending.length === 0 && (
        <p className="flex items-center gap-1 text-meta text-ink-muted">
          <span className="font-medium text-ink">No unused invites.</span>
          <InfoTip label="invite links" className="touch:-my-2.5">
            <p>
              Links expire after 72 hours and work once, for the person invited.
            </p>
          </InfoTip>
        </p>
      )}
    </Panel>
  );

  return (
    <PageStack>
      {/* Counts only from lists the server actually sent: "1 person" while a request is in
          flight, or "0 unused links" over a failed one, is a claim about who has access to
          this business made on no evidence. */}
      <PageTop
        summary={
          <>
            Everyone who can sign in to this account.
            {people && people.length > 0 ? (
              <>
                {" "}
                <b>
                  {formatCount(people.length)} {people.length === 1 ? "person" : "people"}
                </b>
                {pending && pending.length > 0 ? (
                  <>
                    {" · "}
                    <b>{`${formatCount(pending.length)} unused ${pending.length === 1 ? "link" : "links"}`}</b>
                  </>
                ) : null}
              </>
            ) : null}
          </>
        }
      />
      <RestrictionNote reason={write.reason} />
      {write.allowed ? (
        <PageColumns
          sideFirst
          side={<InviteInline email={email} setEmail={setEmail} role={role} setRole={setRole} />}
        >
          {team}
        </PageColumns>
      ) : (
        team
      )}

      {/* Closes only on success. A refused removal (the last owner, a stale row) leaves the
          person on the account, and closing the dialog would say otherwise. */}
      {removing && (
        <ConfirmDialog
          title={`Remove ${removing.name ?? "this member"} from this account?`}
          confirmLabel="Remove their access"
          pendingLabel="Removing…"
          cancelLabel="Keep their access"
          status={removeFeedback.status}
          error={remove.error}
          onCancel={() => {
            remove.reset();
            setRemoving(null);
          }}
          onConfirm={() =>
            remove.mutate(removing.id, {
              onSuccess: () => {
                // The hand-over above belongs to the removal it followed: without this, the
                // next person's notice says the last person's leads "now with you" and
                // offers nothing for theirs.
                handover.reset();
                setRemoving(null);
              },
            })
          }
        >
          <p>They are signed out now. You can invite them back later.</p>
          {/* Said BEFORE the click; the "Access removed" notice reports it afterwards,
              which is the wrong moment to learn it. */}
          <p>Their leads stay assigned to them. Invitations they sent that nobody used stop working.</p>
        </ConfirmDialog>
      )}
    </PageStack>
  );
}
