/**
 * The accounts a signed-in person can open (`GET /v1/auth/client/accounts`), for `/c` when
 * `/v1/me` answers `org_required`: a person in more than one account picks where to go.
 */

import type { components } from "@/lib/api/schema";
import { clientAuthn } from "@/lib/authn/clientAuthn";

export type MyAccounts = components["schemas"]["ClientAccountsOut"];
export type MyAccount = components["schemas"]["ClientAccountOut"];

export const MY_ACCOUNTS_KEY = ["my-accounts"] as const;

export function listMyAccounts(): Promise<MyAccounts> {
  return clientAuthn.request<MyAccounts>("/accounts");
}
