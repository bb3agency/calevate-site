"use client";

import { useState, type ReactNode } from "react";

import { useAdminAccess, type AdminAccess } from "@/app/admin/access";
import { PipecatCloudPanel } from "@/app/admin/ops/PipecatCloudPanel";
import { ConfigRow } from "@/app/admin/ops/config/ConfigRow";
import { ChoiceCards } from "@/components/console/choiceCards";
import { Disclosure } from "@/components/ui";
import type { ConfigField, ConfigValue } from "@/lib/api/opsConfig";

/** The setting that says where the loop runs. A step that holds it is drawn by `WhereCallsRun`. */
export const RUNS_ON = "voice_worker_runs_on";

const CLOUD = "pipecat_cloud";
const ADDRESS = "voice_worker_stream_url";
const CLOUD_NAME = "voice_worker_service_host";
const SECRET_SET = "pipecat_cloud_env_set";
const CLOUD_KEY = "pipecat_cloud_private_key";
const PLACE: readonly string[] = [RUNS_ON, ADDRESS, CLOUD_NAME, SECRET_SET];

/**
 * Four settings and two keys that mean one thing, asked as one question. The two Pipecat Cloud
 * names look alike and sat side by side, so a value went into the wrong one: here each choice
 * shows only what it needs, and the secret set waits behind a fold with its default.
 *
 * Choosing a card saves nothing. Every value is still changed on its own row, with the same
 * checks, reason and audit as in Platform configuration; the rows open with the value the
 * choice calls for already filled in.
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

  const address = of(ADDRESS);
  const limits = fields.filter((field) => !PLACE.includes(field.key));
  const cloudKeys = credentials.filter((key) => key === CLOUD_KEY);
  const sharedKeys = credentials.filter((key) => key !== CLOUD_KEY);
  // The catalogue's example is the gateway of the region the loop is deployed in.
  const gateway = address?.control.placeholder ?? undefined;

  // Once another card has been chosen the setting stands with the others it must change with;
  // before that the card already says where calls run.
  const settled = picked === null;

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
      {runsOn && (
        <ChoiceCards
          name="where-calls-run"
          legend="Where calls run"
          description="Choose one to see what it needs. Nothing changes until you save a row below."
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
        {!settled && row(runsOn, choice ?? undefined)}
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
              {settled && row(runsOn)}
            </div>
          </Disclosure>
          <PipecatCloudPanel access={recover} headingLevel={3} />
        </>
      ) : (
        <Disclosure
          variant="inline"
          headingLevel={3}
          title="Not used on our own server"
          subtitle="What only Pipecat Cloud reads, and the choice itself."
        >
          <div className="divide-y divide-line">
            {row(of(CLOUD_NAME))}
            {cloudKeys.length > 0 && keyRows(cloudKeys)}
            {row(of(SECRET_SET))}
            {settled && row(runsOn)}
          </div>
        </Disclosure>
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
