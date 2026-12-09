"use client";

/**
 * Phone numbers rented in the client's OWN calling account, in the business's own name
 * (D-693).
 *
 * The journey is three steps, and the server decides which one the account is on
 * (`status.step`): verify the business, have the business details approved for phone
 * numbers, then buy. Nothing here re-derives that order — a screen that recomputed it would
 * disagree with the purchase gate on exactly the day it matters.
 *
 * Client-facing words name no vendor, plan or vendor price: `inr_per_month` is OUR price.
 */

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";

import { asciiDigits } from "@/lib/phoneNumber";

import { accountAction, withAccountCode } from "./accountCode";
import { agentKeys } from "./agents";
import { callingNumbersKey } from "./autodialerNotice";
import { apiRequest, type Session } from "./client";
import { goLiveKey } from "./goLive";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type OwnNumbersStatus = Schemas["OwnNumbersStatusOut"];
export type OwnNumberCity = Schemas["CityOut"];
export type OwnAvailableNumber = Schemas["AvailableOwnNumberOut"];
export type OwnAvailableNumbers = Schemas["AvailableOwnNumbersOut"];
export type PurchaseOwnNumberIn = Schemas["PurchaseOwnNumberIn"];
/** The calling-numbers statement ticked on a purchase (D-1116). */
export type CallingNumbersAtPurchase = Schemas["CallingNumbersAtPurchaseIn"];
export type PurchasedOwnNumber = Schemas["PurchasedOwnNumberOut"];
export type ReleasedOwnNumber = Schemas["ReleasedOwnNumberOut"];
export type BusinessDetailsSent = Schemas["BusinessDetailsSentOut"];
export type FirstPeriod = PurchasedOwnNumber["first_period"];
export type OwnNumberDirection = PurchaseOwnNumberIn["direction"];

/**
 * Which screen the number flow is, from what the server says about the account:
 *
 * - `trial`: on a free trial still running (`trial_access.restricting_trial`). Numbers,
 *   business verification and the business details are all refused until it pays, so
 *   nothing in the flow is offered; adding credit is the one action.
 * - `needs_credit`: the trial ended unpaid, or there never was a trial and nothing has been
 *   paid and no calling account exists. The calling account is set up on the first payment
 *   (`billing/first_payment`), so the flow cannot start until credit is added.
 * - `journey`: the three steps, with the server's `step` marked next.
 *
 * An unpaid account with no trial whose calling account an operator already set up gets the
 * journey: that account can go on, and its purchase meets the credit check at Buy.
 */
export type NumberStage = "trial" | "needs_credit" | "journey";

export function numberStage(status: OwnNumbersStatus): NumberStage {
  if (status.trial === "running") return "trial";
  if (status.trial === "ended" || status.step === "add_credit") return "needs_credit";
  if (!status.paid && status.step === "workspace" && status.account_setup === "not_provisioned") {
    return "needs_credit";
  }
  return "journey";
}

const BASE = "/v1/numbers/own";

/** The number search takes up to ten digits and nothing else (`^\d{1,10}$` on the server,
 * client and admin alike), so the field keeps only those and no search is refused for it.
 * Digits in any script count: a Telugu or Hindi keyboard types its own. */
export const SEARCH_DIGITS_MAX = 10;

export function searchDigits(value: string): string {
  return asciiDigits(value).slice(0, SEARCH_DIGITS_MAX);
}

export const OWN_NUMBERS_PATHS = {
  status: `${BASE}/status`,
  businessDetails: `${BASE}/business-details`,
  cities: `${BASE}/cities`,
  purchase: `${BASE}/purchase`,
  release: (numberId: string) => `${BASE}/${numberId}/release`,
  available: (city: string, pattern: string, cursor: string | null) => {
    const query = new URLSearchParams({ city });
    if (pattern) query.set("pattern", pattern);
    if (cursor) query.set("cursor", cursor);
    return `${BASE}/available?${query.toString()}`;
  },
} as const;

export const ownNumberKeys = {
  status: (org: string) => ["own-numbers", org, "status"] as const,
  cities: (org: string) => ["own-numbers", org, "cities"] as const,
  available: (org: string, city: string, pattern: string) =>
    ["own-numbers", org, "available", city, pattern] as const,
};

export function useOwnNumbersStatus(session: Session): UseQueryResult<OwnNumbersStatus> {
  return useQuery({
    queryKey: ownNumberKeys.status(session.orgSlug),
    queryFn: () => apiRequest<OwnNumbersStatus>(session, OWN_NUMBERS_PATHS.status),
  });
}

export function useSendOwnBusinessDetails(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<BusinessDetailsSent>(session, OWN_NUMBERS_PATHS.businessDetails, {
        method: "POST",
      }),
    onSuccess: () =>
      void client.invalidateQueries({ queryKey: ownNumberKeys.status(session.orgSlug) }),
  });
}

export function useOwnNumberCities(session: Session, enabled: boolean): UseQueryResult<OwnNumberCity[]> {
  return useQuery({
    queryKey: ownNumberKeys.cities(session.orgSlug),
    queryFn: () => apiRequest<OwnNumberCity[]>(session, OWN_NUMBERS_PATHS.cities),
    enabled,
    staleTime: 5 * 60_000,
  });
}

/** Numbers on offer in one city, a page at a time; the next page is asked for by cursor. */
export function useOwnAvailableNumbers(
  session: Session,
  search: { city: string; pattern: string } | null,
) {
  return useInfiniteQuery({
    queryKey: ownNumberKeys.available(session.orgSlug, search?.city ?? "", search?.pattern ?? ""),
    queryFn: ({ pageParam }) =>
      apiRequest<OwnAvailableNumbers>(
        session,
        OWN_NUMBERS_PATHS.available(search?.city ?? "", search?.pattern ?? "", pageParam),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last: OwnAvailableNumbers) => last.next_cursor,
    enabled: search !== null,
    // A search is a round trip to a rate-limited inventory; the list is a minute's truth.
    staleTime: 60_000,
    retry: false,
  });
}

/**
 * A request key for one press of Buy: 8-100 characters of `[A-Za-z0-9_-]`.
 *
 * The caller mints it when the confirmation opens and REUSES it on every retry of that
 * purchase, so a double press or a "press Buy again" after an unconfirmed purchase finishes
 * the same request instead of renting a second number.
 */
export function newRequestKey(): string {
  const cryptoApi = globalThis.crypto;
  if (typeof cryptoApi?.randomUUID === "function") return cryptoApi.randomUUID().replace(/-/g, "");
  return `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
}

/** **Spends money on a recurring commitment.** `retry: false`: a framework retry with a
 *  fresh body is the caller's key decision, never the library's. It asks for the code
 *  emailed for `buy_number:<slug>` (D-730), as Pip's purchase does; the resend after the
 *  code carries the same `request_key`, so it can never buy twice. */
export function usePurchaseOwnNumber(session: Session) {
  const client = useQueryClient();
  return useMutation({
    retry: false,
    mutationFn: (body: PurchaseOwnNumberIn) => {
      const confirmAction = accountAction(session, "buy_number");
      return withAccountCode(confirmAction, "Renting a phone number for your business.", () =>
        apiRequest<PurchasedOwnNumber>(session, OWN_NUMBERS_PATHS.purchase, {
          method: "POST",
          body,
          confirmAction,
        }),
      );
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["own-numbers", session.orgSlug] });
      void client.invalidateQueries({ queryKey: ["campaign-numbers", session.orgSlug] });
      void client.invalidateQueries({ queryKey: ["wallet", session.orgSlug] });
      // A number bought for an agent changes that agent's number count.
      void client.invalidateQueries({ queryKey: agentKeys.all(session.orgSlug) });
      void client.invalidateQueries({ queryKey: agentKeys.allDetails(session.orgSlug) });
      // The go-live guide's number step; it is on no live topic.
      void client.invalidateQueries({ queryKey: goLiveKey(session.orgSlug) });
      // A new number is unconfirmed, or confirmed with the purchase (D-1116).
      void client.invalidateQueries({ queryKey: callingNumbersKey(session.orgSlug) });
    },
  });
}

export function useReleaseOwnNumber(session: Session) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (numberId: string) =>
      apiRequest<ReleasedOwnNumber>(session, OWN_NUMBERS_PATHS.release(numberId), {
        method: "POST",
        body: { confirm: true },
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["own-numbers", session.orgSlug] });
      void client.invalidateQueries({ queryKey: ["campaign-numbers", session.orgSlug] });
      // A released number no longer counts towards the agent that answered on it.
      void client.invalidateQueries({ queryKey: agentKeys.all(session.orgSlug) });
      void client.invalidateQueries({ queryKey: agentKeys.allDetails(session.orgSlug) });
      // Releasing the last number undoes the go-live guide's number step.
      void client.invalidateQueries({ queryKey: goLiveKey(session.orgSlug) });
      // A released number is no longer one to confirm.
      void client.invalidateQueries({ queryKey: callingNumbersKey(session.orgSlug) });
    },
  });
}
