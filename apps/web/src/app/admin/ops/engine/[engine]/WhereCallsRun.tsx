"use client";

import { useState, type ReactNode } from "react";

import { useAdminAccess, type AdminAccess } from "@/app/admin/access";
import { PipecatCloudPanel } from "@/app/admin/ops/PipecatCloudPanel";
import { ConfigRow } from "@/app/admin/ops/config/ConfigRow";
import { ChoiceCards } from "@/components/console/choiceCards";
import { Disclosure } from "@/components/ui";
import type { ConfigField, ConfigValue } from "@/lib/api/opsConfig";

import { LoopHome } from "./LoopHome";

/** The setting that says where the loop runs. A step that holds it is drawn by `WhereCallsRun`. */
export const RUNS_ON = "voice_worker_runs_on";

const CLOUD = "pipecat_cloud";
const ADDRESS = "voice_worker_stream_url";
const CLOUD_NAME = "voice_worker_service_host";
const OTHER_ADDRESS = "voice_worker_standby_url";
const STAND_IN = "voice_worker_stand_in";
const SERVER_ALARMS: readonly string[] = [
  "voice_server_disk_percent",
  "voice_server_steal_percent",
  "voice_server_certificate_days",
];
const SECRET_SET = "pipecat_cloud_env_set";
const CLOUD_KEY = "pipecat_cloud_private_key";
const PLACE: readonly string[] = [
  RUNS_ON,
  ADDRESS,
  OTHER_ADDRESS,
  STAND_IN,
  CLOUD_NAME,
  SECRET_SET,
  ...SERVER_ALARMS,
];

/**
 * Four settings and two keys that mean one thing, asked as one question. The two Pipecat Cloud
 * names look alike and sat side by side, so a value went into the wrong one: here each choice
 * shows only what it needs, and the secret set waits behind a fold with its default.
 *
 * `LoopHome` above says where calls go and moves them. Choosing a card here saves nothing: it shows
 * what that place needs, its address being the one in use or the one kept for the other place.
 * Every value is changed on its own row, with the same checks, reason and audit as in Platform
 * configuration.
 */
export function WhereCallsRun({
  fields,
  credentials,
  settings,
  keyRows,
}: {
  /** This step's settings, in the server's order. */
  fields: readonly ConfigField[];
  credentials: readonly string[];
  settings: AdminAccess;
  keyRows: (keys: readonly string[]) => ReactNode;
}) {
  const of = (key: string) => fields.find((field) => field.key === key);
  const runsOn = of(RUNS_ON);
  const now = typeof runsOn?.value === "string" ? runsOn.value : null;
  const [picked, setPicked] = useState<string | null>(null);
  const choice = picked ?? now;
  const cloud = choice === CLOUD;
  const recover = useAdminAccess("ops:manage", "run the platform recovery tools");

  const address = of(choice === now ? ADDRESS : OTHER_ADDRESS);
  const limits = fields.filter((field) => !PLACE.includes(field.key));
  const cloudKeys = credentials.filter((key) => key === CLOUD_KEY);
  const sharedKeys = credentials.filter((key) => key !== CLOUD_KEY);
  // The catalogue's example is the gateway of the region the loop is deployed in.
  const gateway = address?.control.placeholder ?? undefined;

  const serverRows = [STAND_IN, ...SERVER_ALARMS].flatMap((key) => of(key) ?? []);

  const row = (field: ConfigField | undefined, suggested?: ConfigValue) =>
    field && (
      <ConfigRow
        key={field.key}
        field={{ ...field, used_by_current_engine: true }}
        access={settings}
        suggested={suggested}
      />
    );

  return (
    <div className="space-y-6">
      <LoopHome access={settings} />
      {runsOn && (
        <ChoiceCards
          name="where-calls-run"
          legend="What each place needs"
          description="Choose one to see its settings. This moves no call."
          columns="sm:grid-cols-2"
          value={choice}
          onChange={setPicked}
          options={runsOn.options.map((option) => ({
            value: option.value,
            label: option.label,
            hint: [option.hint, option.value === now ? "Calls run here now." : null]
              .filter(Boolean)
              .join(" "),
          }))}
        />
      )}

      <div className="divide-y divide-line">
        {row(address, cloud ? gateway : undefined)}
        {cloud && row(of(CLOUD_NAME))}
        {cloud && cloudKeys.length > 0 && keyRows(cloudKeys)}
        {sharedKeys.length > 0 && keyRows(sharedKeys)}
      </div>

      {cloud ? (
        <>
          <Disclosure
            variant="inline"
            headingLevel={3}
            title="Advanced"
            subtitle="Leave the secret set at its default unless the deploy file names another."
          >
            <div className="divide-y divide-line">
              {row(of(SECRET_SET))}
              {row(runsOn)}
            </div>
          </Disclosure>
          <PipecatCloudPanel access={recover} headingLevel={3} />
        </>
      ) : (
        serverRows.length > 0 && (
          <Disclosure
            variant="inline"
            headingLevel={3}
            title="If our server is in trouble"
            subtitle="Pipecat Cloud in its place, and when to warn us."
          >
            <div className="divide-y divide-line">{serverRows.map((field) => row(field))}</div>
          </Disclosure>
        )
      )}

      {limits.length > 0 && (
        <Disclosure
          variant="inline"
          headingLevel={3}
          title="Limits on calls"
          subtitle="How many at once, and how long a caller put through may talk."
        >
          <div className="divide-y divide-line">{limits.map((field) => row(field))}</div>
        </Disclosure>
      )}
    </div>
  );
}
