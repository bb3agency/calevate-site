"use client";

/**
 * Platform configuration — the admin realm's view of `/v1/ops/config`
 * (PLATFORM-CONFIG §7, §8 panel 2).
 *
 * THE TRAP THIS FILE WAS WRITTEN AROUND. A Pydantic field with a default is OPTIONAL in
 * the generated TypeScript, so `editable` would arrive as `boolean | undefined` and the
 * console would have to write `field.editable ?? true` — whose fallback for "we do not
 * know" is "offer the form". Every field the console must trust therefore carries NO
 * default on the API side, and the generated types confirm it: none of them is optional.
 * If one ever comes back optional, the fix is on the API, not a `??` here.
 *
 * ══ WHAT THIS MODULE REFUSES TO DO ══════════════════════════════════════════════════
 *
 * It never decides whether a key is editable, what its source is, or what reverting
 * would restore. All three come from the server, which computes them from the same
 * resolution the running process uses — a console that re-derived them would eventually
 * offer a form for a key the environment is pinning, which is §8's named defect ("a
 * field that silently does nothing is worse than no field").
 */

import { livePoll } from "@/lib/live/liveStatus";
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { adminSession, confirmedAdminRequest } from "./admin";
import { rereadEngineSteps } from "./engineSwitch";
import { ApiProblem, apiRequest } from "./client";

import type { components } from "./schema";

type Schemas = components["schemas"];

export const OPS_CONFIG_PATH = "/v1/ops/config";
export const OPS_CONFIG_QUERY_KEY = ["admin", "ops", "config"] as const;

/** A managed setting's value on the wire. Money is a STRING (`"88.50"`), never a
 *  number — hard rule 7 does not stop at the database. */
export type ConfigValue = string | boolean | number | null;

/** Where the value in force came from. `env` cannot be changed from here. */
export type ConfigSource = "env" | "db" | "default";

/** How to render an editor. Derived server-side from the field's own annotation. */
export type ConfigKind = "string" | "integer" | "number" | "boolean" | "enum" | "decimal";

/**
 * When a change takes effect, as `applies` spells the two answers the API has TODAY.
 *
 * Documentation, deliberately not a narrowing of `ConfigField["applies"]`, which is
 * `string` on the wire. The same call D-75 records for `events`: this union is what THIS
 * BUILD has words for, and the server's value is what the RUNNING DEPLOYMENT sends. A
 * key labelled `on_republish` by a newer API must reach the screen as an unrecognised
 * word it can say so about, not as a response-validation failure — `appliesVerdict` in
 * admin/ops/config/configField.tsx is where that fourth answer is rendered.
 */
export type ConfigApplies = "live" | "on_restart";

/** One managed setting: its value, where that value came from, and whether it may be changed here. */
export type ConfigField = Schemas["ConfigFieldOut"];

/** One value a closed setting accepts; a model option also carries its offer state. */
export type ConfigOption = Schemas["ConfigOptionOut"];

/**
 * How the console edits one setting: the control kind, bounds, unit, format and risk the
 * server derives from the field (`apps/api/ops/config_controls.py`). Read by
 * `admin/ops/config/configControl.ts`.
 */
export type ConfigControl = Schemas["ConfigControlOut"];

/** Our own ThinnestAI workspace, read live, for the developer-workspace picker. */
export type ThinnestWorkspace = Schemas["ThinnestWorkspaceOut"];

export const THINNEST_WORKSPACE_SOURCE_PATH = "/v1/ops/config-sources/thinnest-workspace";

/**
 * The live read behind the developer-workspace picker. Fetched only while the picker is
 * open: it calls ThinnestAI, and a screen of settings should not call a vendor on load.
 * No automatic retry: a refusal is shown with a Retry button the operator presses.
 */
export function useThinnestWorkspace(enabled: boolean): UseQueryResult<ThinnestWorkspace> {
  return useQuery({
    queryKey: ["ops", "config-sources", "thinnest-workspace"],
    queryFn: () => apiRequest<ThinnestWorkspace>(adminSession(), THINNEST_WORKSPACE_SOURCE_PATH),
    enabled,
    retry: false,
  });
}

/** One section of the screen, in the order the server serves them (`ops/config_catalog`). */
export type ConfigSection = Schemas["ConfigSectionOut"];

/**
 * Every managed setting, plus the snapshot's own health.
 *
 * `config_changed_at` is what makes `config_version` legible: a version bumped four
 * seconds ago and one bumped four days ago mean different things when a change is not
 * appearing. Both come from the DATABASE's sentinel, never from the reader's clock.
 */
export type ConfigList = Schemas["ConfigOut"];

/** The answer to a write: what it was, what it is, and the version that now carries it. */
export type ConfigWrite = Schemas["ConfigWriteOut"];

/**
 * The step-up strings, copied from `apps/api/ops/config_routes.py` VERBATIM.
 *
 * Two of them rather than one, because the API binds them separately and says why:
 * setting a value and putting the code default back are different acts, and a header
 * captured for either must not authorise the other. Copied rather than derived from a
 * shared constant, for the reason `useSetTmRegistration` copies its direction rule —
 * this is a property of the request the console is sending, and a mismatch is REFUSED
 * by the server rather than assumed.
 */
export function configConfirmation(key: string): string {
  return `set_config:${key}`;
}

export function revertConfirmation(key: string): string {
  return `revert_config:${key}`;
}


/**
 * A conditional write was refused because the token had moved.
 *
 * 412, and only 412 — `_refuse_stale` in `apps/api/ops/config_service.py` chose it over
 * 409 deliberately (RFC 9110 §15.5.13: "one or more conditions given in the request
 * header fields evaluated to false"), and this reads the status rather than the code so
 * a rename on either side cannot quietly turn the conflict screen off.
 *
 * FAIL DIRECTION IS DELIBERATE. Anything else answers `false` and renders the server's
 * own words through `ProblemNotice`, which leaves the save blocked. The two neighbours
 * matter: 428 `config_if_match_required` is THIS CLIENT failing to send a precondition —
 * a bug here, not a peer — and 409 `config_key_set_in_environment` is a key that cannot
 * be stored at all. Offering "keep mine and replace theirs" for either would be a
 * control with no possible outcome.
 */
export function isLostUpdate(error: unknown): boolean {
  return error instanceof ApiProblem && error.status === 412;
}

export function useOpsConfig(): UseQueryResult<ConfigList> {
  return useQuery({
    queryKey: OPS_CONFIG_QUERY_KEY,
    queryFn: () => apiRequest<ConfigList>(adminSession(), OPS_CONFIG_PATH),
    // Slower than the ops screen's 30s platform poll on purpose: configuration changes
    // are deliberate acts by a person at a keyboard, not a state that drifts underneath
    // one. A tighter poll would clobber a half-typed form more often than it would tell
    // anyone anything.
    refetchInterval: livePoll(60_000),
  });
}

export interface ConfigSetInput {
  key: string;
  value: ConfigValue;
  reason: string;
  /**
   * The entity-tag this edit was decided against, verbatim from the read that showed it.
   *
   * REQUIRED, because the API requires it: `require_if_match` answers 428 without one
   * (RFC 6585), deliberately, so that the runbook curl and the second console get the
   * same protection as this form rather than "a losing write is refused" being a property
   * of one client. Optional here would mean a console that can silently send an
   * unconditional write, which is the property the server just removed.
   */
  ifMatch: string;
}

export function useSetConfig() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ key, value, reason, ifMatch }: ConfigSetInput) =>
      confirmedAdminRequest<ConfigWrite>(
        `${OPS_CONFIG_PATH}/${key}`,
        { method: "PUT", body: { value, reason }, confirmAction: configConfirmation(key), ifMatch },
        "Changing a platform setting.",
      ),
    // Re-read rather than patching the cache with the response. The write changes what
    // the SERVING PROCESS reports for other keys too — the config version moves, and
    // `stale` can flip — and a console that spliced one field into a list it already
    // held would show a fresh row inside a stale page.
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: OPS_CONFIG_QUERY_KEY });
      // Settings are steps of getting an engine ready.
      rereadEngineSteps(client);
      // A setting live agents carry starts a live apply (D-720); show it at once.
      void client.invalidateQueries({ queryKey: ["admin", "ops", "live-apply"] });
      // The pickers' own reads say which choice is in force (`current`, `matches_setting`).
      void client.invalidateQueries({ queryKey: ["ops"] });
    },
    // A REFUSED write re-reads too, and that is the point of the branch rather than
    // tidiness: the screen's next job is to say what the value is NOW, and the only
    // authority for that is the server. Scoped to a lost update — a validation refusal
    // changed nothing, and refetching on every failed save would make a wrong keystroke
    // look like a state change.
    onError: (error: Error) => {
      if (isLostUpdate(error)) void client.invalidateQueries({ queryKey: OPS_CONFIG_QUERY_KEY });
    },
  });
}

export interface ConfigRevertInput {
  key: string;
  /** Reverting is conditional too — arguably more so; see `clear_value`'s docstring. */
  ifMatch: string;
}

export function useRevertConfig() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ key, ifMatch }: ConfigRevertInput) =>
      confirmedAdminRequest<ConfigWrite>(
        `${OPS_CONFIG_PATH}/${key}`,
        { method: "DELETE", confirmAction: revertConfirmation(key), ifMatch },
        "Reverting a platform setting.",
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: OPS_CONFIG_QUERY_KEY });
      // Settings are steps of getting an engine ready.
      rereadEngineSteps(client);
      // A setting live agents carry starts a live apply (D-720); show it at once.
      void client.invalidateQueries({ queryKey: ["admin", "ops", "live-apply"] });
      void client.invalidateQueries({ queryKey: ["ops"] });
    },
    onError: (error: Error) => {
      if (isLostUpdate(error)) void client.invalidateQueries({ queryKey: OPS_CONFIG_QUERY_KEY });
    },
  });
}
