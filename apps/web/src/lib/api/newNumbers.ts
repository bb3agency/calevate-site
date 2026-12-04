"use client";

/**
 * A client's way to its new phone number (D-1099, `apps/api/campaigns/new_number_routes.py`): the
 * operator's list and the client's one task. The server decides the step and whose turn it is;
 * nothing here works either out again.
 */

import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest, lastNumberConfirmation, releaseNumberConfirmation } from "./admin";
import { apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type ClientJourney = Schemas["JourneyOut"];
export type ClientJourneys = Schemas["JourneysOut"];
export type JourneyDetail = Schemas["JourneyDetailOut"];
export type JourneyNumber = Schemas["JourneyNumberOut"];
export type JourneyStep = ClientJourney["step"];
export type NumberEngine = NonNullable<ClientJourney["engine"]>;
export type CertificateKind = NonNullable<ClientJourney["certificate_wanted"]>;
export type TellClients = Schemas["TellIn"];
export type RecordApplication = Schemas["RecordApplicationIn"];
export type NewNumber = Schemas["NewNumberOut"];

export const NEW_NUMBERS_PATH = "/v1/admin/new-numbers";
export const NEW_NUMBER_PATH = "/v1/new-number";
const BOARD_KEY = ["admin", "new-numbers"] as const;
export const newNumberKey = (orgSlug: string) => ["new-number", orgSlug] as const;

export const sendPapersConfirmation = (tenantId: string, engine: NumberEngine) =>
  `send_business_papers:${tenantId}:${engine}`;

const planned = (path: string, engine: NumberEngine | null) =>
  engine === null ? path : `${path}?engine=${engine}`;

/** Every client's place, planned for `engine` where none was chosen for it. */
export function useJourneys(engine: NumberEngine | null): UseQueryResult<ClientJourneys> {
  return useQuery({
    queryKey: [...BOARD_KEY, "list", engine],
    queryFn: () => apiRequest<ClientJourneys>(adminSession(), planned(NEW_NUMBERS_PATH, engine)),
  });
}

/** What would be sent for one client, and what the phone company asks for, read from it now. */
export function useJourneyDetail(
  tenantId: string,
  engine: NumberEngine | null,
): UseQueryResult<JourneyDetail> {
  return useQuery({
    queryKey: [...BOARD_KEY, "one", tenantId, engine],
    queryFn: () =>
      apiRequest<JourneyDetail>(adminSession(), planned(`${NEW_NUMBERS_PATH}/${tenantId}`, engine)),
  });
}

function useReread() {
  const client = useQueryClient();
  return () => void client.invalidateQueries({ queryKey: BOARD_KEY });
}

export function useTellClients() {
  const reread = useReread();
  return useMutation({
    mutationFn: (body: TellClients) =>
      apiRequest<Schemas["ClientsToldOut"]>(adminSession(), `${NEW_NUMBERS_PATH}/tell`, {
        method: "POST",
        body,
      }),
    onSuccess: reread,
  });
}

export function useSendPapers(tenantId: string) {
  const reread = useReread();
  return useMutation({
    mutationFn: (engine: NumberEngine) =>
      confirmedAdminRequest<ClientJourney>(
        `${NEW_NUMBERS_PATH}/${tenantId}/application`,
        {
          method: "POST",
          body: { engine },
          confirmAction: sendPapersConfirmation(tenantId, engine),
        },
        "Sending this client's documents.",
      ),
    // A refusal can still have moved it: an answer that was lost leaves it being sent.
    onSettled: reread,
  });
}

/** Before anything was filed: plan this client's number on `engine` instead. */
export function useChangeNumberEngine() {
  const reread = useReread();
  return useMutation({
    mutationFn: ({ tenantId, engine }: { tenantId: string; engine: NumberEngine }) =>
      apiRequest<ClientJourney>(adminSession(), `${NEW_NUMBERS_PATH}/${tenantId}/engine`, {
        method: "PUT",
        body: { engine },
      }),
    onSuccess: reread,
  });
}

export function useCheckPapers() {
  const reread = useReread();
  return useMutation({
    mutationFn: (tenantId: string) =>
      apiRequest<ClientJourney>(
        adminSession(),
        `${NEW_NUMBERS_PATH}/${tenantId}/application/check`,
        { method: "POST" },
      ),
    onSuccess: reread,
  });
}

export function useRecordPapers(tenantId: string) {
  const reread = useReread();
  return useMutation({
    mutationFn: (body: RecordApplication) =>
      apiRequest<ClientJourney>(adminSession(), `${NEW_NUMBERS_PATH}/${tenantId}/application`, {
        method: "PUT",
        body,
      }),
    onSuccess: reread,
  });
}

export function useReleaseOldNumber() {
  const client = useQueryClient();
  const reread = useReread();
  return useMutation({
    mutationFn: ({ tenantId, numberId, knowingly }: { tenantId: string; numberId: string; knowingly: boolean }) =>
      confirmedAdminRequest<ClientJourney>(
        `${NEW_NUMBERS_PATH}/${tenantId}/numbers/${numberId}/release`,
        {
          method: "POST",
          confirmAction: (knowingly ? lastNumberConfirmation : releaseNumberConfirmation)(tenantId, numberId),
        },
        "Giving the old number up.",
      ),
    onSuccess: () => {
      reread();
      void client.invalidateQueries({ queryKey: ["admin", "number-costs"] });
    },
  });
}

// --- the client's own ------------------------------------------------------------------------

export function useNewNumber(session: Session): UseQueryResult<NewNumber> {
  return useQuery({
    queryKey: newNumberKey(session.orgSlug),
    queryFn: () => apiRequest<NewNumber>(session, NEW_NUMBER_PATH),
  });
}

function useStep(session: Session, path: "start" | "callers-told") {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<NewNumber>(session, `${NEW_NUMBER_PATH}/${path}`, { method: "POST" }),
    onSuccess: (state) => client.setQueryData(newNumberKey(session.orgSlug), state),
  });
}

export const useAskForNumber = (session: Session) => useStep(session, "start");
export const useCallersTold = (session: Session) => useStep(session, "callers-told");
