"use client";

/**
 * In-call ACTIONS — the Actions area of an agent and the account's Connections.
 *
 * Every type here comes off the generated `schema.d.ts`, never a hand-written mirror, so a
 * server change to the tool or credential shape surfaces as a `tsc` error rather than a
 * runtime surprise (the same doctrine as `integrations.ts` and `whatsappAlerts.ts`).
 *
 * The master switch and the per-tool `enabled` are the SERVER's state, and a change reaches
 * a live agent at once (D-700): this module does not try to recompute "is it live".
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { accountAction, withAccountCode } from "./accountCode";
import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type ActionsSettings = Schemas["ActionsSettingsOut"];
export type ActionTool = Schemas["ToolOut"];
export type ActionToolInput = Schemas["ToolIn"];
export type ActionParam = Schemas["ParamIn"];
export type IntegrationCredential = Schemas["CredentialOut"];
export type NewCredential = Schemas["CreateCredentialIn"];
export type TestResult = Schemas["TestActionOut"];
export type ConnectOut = Schemas["ConnectOut"];
export type ConnectionsStatus = Schemas["ConnectionsStatusOut"];
export type CredentialTest = Schemas["CredentialTestOut"];
export type ActionRun = Schemas["InvocationOut"];

/** The accounts a client connects by signing in to them, not by pasting a key. */
export type OAuthKind = "google_calendar" | "google_sheets" | "zoho_crm" | "hubspot";
export type SheetsPicker = Schemas["SheetsPickerOut"];

/** A short-lived token and key for Google's file picker on the owner's own connection. */
export function openSheetsPicker(session: Session, credentialId: string): Promise<SheetsPicker> {
  return apiRequest<SheetsPicker>(
    session,
    `/v1/integrations/google-sheets/${encodeURIComponent(credentialId)}/picker`,
    { method: "POST" },
  );
}

export const actionKeys = {
  agent: (org: string, agentId: string) => ["actions", org, agentId] as const,
  credentials: (org: string) => ["actions", "credentials", org] as const,
  connections: (org: string) => ["actions", "connections", org] as const,
  log: (org: string, agentId: string, toolId: string) =>
    ["actions", org, agentId, "log", toolId] as const,
};

const agentPath = (agentId: string) => `/v1/agents/${encodeURIComponent(agentId)}/actions`;
const CREDS_PATH = "/v1/integrations/credentials";

/** The master switch + every configured tool + whether calendar can be offered. `org:read`. */
export function useAgentActions(session: Session, agentId: string): UseQueryResult<ActionsSettings> {
  return useQuery({
    queryKey: actionKeys.agent(session.orgSlug, agentId),
    queryFn: () => apiRequest<ActionsSettings>(session, agentPath(agentId)),
  });
}

/** Connected accounts and saved keys — fingerprints only, never the secret. */
export function useCredentials(session: Session): UseQueryResult<IntegrationCredential[]> {
  return useQuery({
    queryKey: actionKeys.credentials(session.orgSlug),
    queryFn: () => apiRequest<IntegrationCredential[]>(session, CREDS_PATH),
  });
}

/** Which sign-in connections this deployment can offer, and where a sheet is shared. */
export function useConnectionsStatus(session: Session): UseQueryResult<ConnectionsStatus> {
  return useQuery({
    queryKey: actionKeys.connections(session.orgSlug),
    queryFn: () =>
      apiRequest<ConnectionsStatus>(session, "/v1/integrations/connections/status"),
  });
}

export function useCreateCredential(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: NewCredential) => {
      const confirmAction = accountAction(session, "create_credential");
      return withAccountCode(confirmAction, "Saving a key for your agent to use.", () =>
        apiRequest<IntegrationCredential>(session, CREDS_PATH, {
          method: "POST",
          body,
          confirmAction,
        }),
      );
    },
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.credentials(session.orgSlug) }),
  });
}

/** Put a new key in place of a saved one. Every action that uses it carries on with the new one. */
export function useReplaceCredential(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: Schemas["RotateCredentialIn"] & { id: string }) => {
      const confirmAction = `rotate_credential:${id}`;
      return withAccountCode(confirmAction, "Replacing a key your agent uses.", () =>
        apiRequest<IntegrationCredential>(session, `${CREDS_PATH}/${encodeURIComponent(id)}/rotate`, {
          method: "POST",
          body,
          confirmAction,
        }),
      );
    },
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.credentials(session.orgSlug) }),
  });
}

/**
 * Disconnect an account. Every action using it leaves the live agents at once and, if a
 * caller still reaches one, the agent says it cannot do that right now.
 */
export function useDeleteCredential(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (credentialId: string) =>
      apiRequest<void>(session, `${CREDS_PATH}/${encodeURIComponent(credentialId)}`, {
        method: "DELETE",
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["actions"] }),
  });
}

/** Prove a connection works without sending anything to anyone. */
export function useTestCredential(session: Session) {
  return useMutation({
    mutationFn: (credentialId: string) =>
      apiRequest<CredentialTest>(
        session,
        `${CREDS_PATH}/${encodeURIComponent(credentialId)}/test`,
        { method: "POST" },
      ),
  });
}

/** Begin a sign-in connection — answers the consent page to open in a popup. */
export function useOAuthConnect(session: Session) {
  return useMutation({
    mutationFn: (kind: OAuthKind) =>
      apiRequest<ConnectOut>(session, `/v1/integrations/oauth/${kind}/connect`, {
        method: "GET",
      }),
  });
}

/** Finish a sign-in connection with what the provider handed back to our callback page. */
export function useOAuthComplete(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      kind,
      code,
      state,
      accountsServer,
      replaces = null,
    }: {
      kind: OAuthKind;
      code: string;
      state: string;
      accountsServer: string | null;
      /** Reconnect: the connection whose sign-in this renews, in place. */
      replaces?: string | null;
    }) =>
      apiRequest<IntegrationCredential>(session, `/v1/integrations/oauth/${kind}/callback`, {
        method: "POST",
        body: { code, state, accounts_server: accountsServer, replaces },
      }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.credentials(session.orgSlug) }),
  });
}

/** Turn the whole feature on or off for one agent. Live calls follow at once. */
export function useSetMasterSwitch(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (enabled: boolean) =>
      apiRequest<ActionsSettings>(session, `${agentPath(agentId)}/enabled`, {
        method: "PUT",
        body: { enabled },
      }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.agent(session.orgSlug, agentId) }),
  });
}

export function useCreateAction(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: ActionToolInput) =>
      apiRequest<ActionTool>(session, agentPath(agentId), { method: "POST", body }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.agent(session.orgSlug, agentId) }),
  });
}

export function useUpdateAction(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ toolId, body }: { toolId: string; body: ActionToolInput }) =>
      apiRequest<ActionTool>(session, `${agentPath(agentId)}/${encodeURIComponent(toolId)}`, {
        method: "PUT",
        body,
      }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.agent(session.orgSlug, agentId) }),
  });
}

function putEnabled(session: Session, agentId: string, toolId: string, enabled: boolean) {
  return apiRequest<ActionTool>(session, `${agentPath(agentId)}/${encodeURIComponent(toolId)}/enabled`, {
    method: "PUT",
    body: { enabled },
  });
}

/**
 * The refetch is awaited, not fired: a switch reads `tool.enabled`, and a mutation that
 * settled before the list came back let the switch spring back and be pressed again.
 */
export function useSetActionEnabled(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ toolId, enabled }: { toolId: string; enabled: boolean }) =>
      putEnabled(session, agentId, toolId, enabled),
    onSuccess: () => client.invalidateQueries({ queryKey: actionKeys.agent(session.orgSlug, agentId) }),
  });
}

/**
 * Booking is two actions (check the calendar, book a time) behind one switch. One
 * submission covers both, in turn, so its pending state and its refusal describe the
 * switch: two `mutate`s on one mutation reported only the second, and a refused first
 * half left booking half on with nothing said.
 */
export function useSetBookingEnabled(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ toolIds, enabled }: { toolIds: readonly string[]; enabled: boolean }) => {
      for (const toolId of toolIds) await putEnabled(session, agentId, toolId, enabled);
    },
    onSettled: () => client.invalidateQueries({ queryKey: actionKeys.agent(session.orgSlug, agentId) }),
  });
}

export function useDeleteAction(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (toolId: string) =>
      apiRequest<void>(session, `${agentPath(agentId)}/${encodeURIComponent(toolId)}`, {
        method: "DELETE",
      }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: actionKeys.agent(session.orgSlug, agentId) }),
  });
}

/**
 * Run an action once with sample values. It executes the REAL external call — a WhatsApp
 * test really sends, a booking really books — so the screen must say so. A WhatsApp or
 * payment-link test goes only to one of the business's own numbers (`testPhone`).
 */
export function useTestAction(session: Session, agentId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      toolId,
      values,
      testPhone,
    }: {
      toolId: string;
      values: Record<string, unknown>;
      testPhone: string | null;
    }) =>
      apiRequest<TestResult>(session, `${agentPath(agentId)}/${encodeURIComponent(toolId)}/test`, {
        method: "POST",
        body: { values, test_phone: testPhone },
      }),
    onSuccess: (_result, { toolId }) =>
      void client.invalidateQueries({
        queryKey: actionKeys.log(session.orgSlug, agentId, toolId),
      }),
  });
}

/** The most recent runs of one action: when, from where, and the outcome. */
export function useActionLog(
  session: Session,
  agentId: string,
  toolId: string,
  enabled: boolean,
): UseQueryResult<ActionRun[]> {
  return useQuery({
    queryKey: actionKeys.log(session.orgSlug, agentId, toolId),
    queryFn: () =>
      apiRequest<ActionRun[]>(
        session,
        `${agentPath(agentId)}/${encodeURIComponent(toolId)}/log`,
      ),
    enabled,
  });
}

export const ACTION_KIND_LABELS: Record<string, string> = {
  custom_api: "Your own API",
  whatsapp: "WhatsApp message",
  calendar: "Google Calendar",
  sheets: "Google Sheets",
  payment_link: "Payment link",
  crm: "CRM record",
  caller_lookup: "Know the caller",
};

export const PROVIDER_LABELS: Record<string, string> = {
  aisensy: "AiSensy",
  meta_cloud: "WhatsApp Cloud API",
  interakt: "Interakt",
  custom: "Other (your own API)",
  google: "Google Calendar",
  google_calendar: "Google Calendar",
  google_sheets: "Google Sheets",
  zoho: "Zoho CRM",
  zoho_crm: "Zoho CRM",
  hubspot: "HubSpot",
  razorpay: "Razorpay",
  sheet: "Google Sheet",
  api: "Your own API",
  custom_api: "Your own API key",
  leadsquared: "LeadSquared",
};

/** What an outcome code means, in the client's words, for the run log and test results. */
export const RUN_STATUS_LABELS: Record<string, string> = {
  delivered: "Message sent",
  link_sent: "Payment link sent",
  booked: "Booked",
  checked: "Checked the calendar",
  found: "Found",
  not_found: "Not found",
  row_added: "Row added",
  row_updated: "Row updated",
  crm_saved: "Saved to CRM",
  no_credential: "Account not connected",
  credential_unusable: "Account needs reconnecting",
  auth_failed: "Account refused the connection",
  auth_unavailable: "Account was busy, try again",
  not_opted_in: "Caller has not agreed to WhatsApp",
  consent_not_asked: "Caller was not asked about WhatsApp",
  caller_declined: "Caller said no to WhatsApp",
  reask_locked: "Caller said no recently, not asked again",
  blocked: "Number may not be contacted",
  slot_taken: "Slot already taken",
  timeout: "Took too long",
  sheet_not_shared: "Sheet not chosen for WHYB Voice",
  trial_payment_links: "Not on a free trial",
  amount_outside_rules: "Amount outside your limits",
  link_not_sent: "Payment link made but not sent",
  link_not_created: "Payment link could not be made",
  booking_failed: "Booking did not go through",
  calendar_error: "Calendar could not be read",
  crm_error: "CRM did not accept it",
  lookup_failed: "Look-up did not work",
  sheet_error: "Sheet could not be updated",
  sheet_column_missing: "A column is missing from the sheet",
  sheet_too_large: "The sheet is too big to use",
  sheet_busy: "Sheet was busy, trying again",
  calendar_busy: "Calendar was busy, try again",
  misconfigured: "Action set up incompletely",
  missing_template_value: "A message detail is missing",
  no_amount: "No amount given",
  no_recipient: "No one to send it to",
  no_call: "Only works during a call",
  no_caller_number: "Caller's number not known",
  no_start_time: "No time given",
  no_end_time: "No end time given",
  unreadable_time: "Time not understood",
  time_in_past: "That time has passed",
  outside_hours: "Outside your booking hours",
};

/** The one thing to do about an outcome the owner can fix, under its label. */
export const RUN_STATUS_NEXT: Record<string, string> = {
  no_credential: "Connect the account on Integrations, then choose it here.",
  credential_unusable: "Disconnect the account on Integrations and connect it again.",
  auth_failed: "Disconnect the account on Integrations and connect it again.",
  auth_unavailable: "Run the test again in a minute.",
  sheet_not_shared: "Choose the spreadsheet again in Google's file picker.",
  sheet_column_missing: "Add the column to row 1 of the sheet, spelled as here.",
  sheet_too_large: "Use a smaller sheet, or move older rows to another tab.",
  sheet_busy: "Run the test again in a minute.",
  calendar_busy: "Run the test again in a minute.",
  calendar_error: "Check the calendar ID, and that this Google account can edit it.",
  booking_failed: "Check that this Google account can edit the calendar.",
  link_not_created: "Check your Razorpay keys on Integrations.",
  trial_payment_links: "Payment links work once your plan is paid.",
  amount_outside_rules: "Try an amount inside your limits, or change the limits.",
  outside_hours: "Try a time inside your booking hours.",
  time_in_past: "Try a time in the future.",
  unreadable_time: "Give the date and time as YYYY-MM-DDTHH:MM.",
  timeout: "It took too long to answer. Check the address answers quickly.",
  misconfigured: "Open Change and fill in what is missing.",
  no_caller_number: "Give a test number above.",
};

export const RUN_SOURCE_LABELS: Record<string, string> = {
  in_call: "On a call",
  background: "After the agent moved on",
  after_call: "After the call",
  test: "Test",
};
