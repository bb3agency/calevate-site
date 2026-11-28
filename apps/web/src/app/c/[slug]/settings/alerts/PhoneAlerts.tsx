"use client";

import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import { SettingRow, SettingRows } from "@/components/console/settingRow";
import { ProblemNotice, Skeleton, formatIST } from "@/components/ui";
import {
  usePausePhoneDevice,
  usePushStatus,
  useRemovePhoneDevice,
  useTestPhoneDevice,
  useTurnOnPhoneAlerts,
  type PauseFor,
  type PushDevice,
  type PushStatus,
} from "@/lib/api/pushAlerts";
import { useClientSession } from "@/lib/api/session";
import { leadWords, useAccountCapabilities } from "@/lib/businessCapabilities";
import {
  askNotificationPermission,
  notificationPermission,
  phoneAlertSupport,
  thisDeviceId,
} from "@/lib/desktopAlerts";

/**
 * PHONE ALERTS (D-1054): the same urgent alerts as the Computer column, on a phone, even with
 * Calevate closed. Which alerts is the Phone column of the table above; this section turns a
 * device on, pauses it and sends it a test. On iPhone the app must be on the Home Screen first,
 * and the screen says so rather than "not supported".
 */
export function PhoneAlerts() {
  const session = useClientSession();
  const status = usePushStatus(session);
  return (
    <Section title="On your phone" description="Alerts even when Calevate is closed.">
      {status.error != null ? (
        <ProblemNotice error={status.error} onRetry={() => void status.refetch()} />
      ) : !status.data ? (
        <Skeleton rows={2} label="Loading your phone alerts" />
      ) : (
        <PhoneAlertRows status={status.data} />
      )}
    </Section>
  );
}

function PhoneAlertRows({ status }: { status: PushStatus }) {
  const session = useClientSession();
  const top = leadWords(useAccountCapabilities()).hotLeads;
  const kinds = `${top.charAt(0).toUpperCase()}${top.slice(1)}, failed calls, low credit.`;
  // Read once per render from the browser; none of these change without a reload or a tap.
  const support = phoneAlertSupport();
  const permission = notificationPermission();
  const mineId = thisDeviceId(session.orgSlug);
  const mine = status.devices.find((d) => d.id === mineId) ?? null;
  const others = status.devices.filter((d) => d.id !== mine?.id);

  let hint: string = kinds;
  let showTurnOn = false;
  if (!status.available) hint = "Not switched on yet. Email and the bell still work.";
  else if (support === "needs-install")
    hint = "On iPhone or iPad: tap Share, then Add to Home Screen, then open Calevate from there.";
  else if (support === "unsupported") hint = "This browser cannot show them.";
  else if (permission === "denied") hint = "Blocked by your browser. Allow notifications for this site in its settings.";
  else showTurnOn = mine === null;

  return (
    <SettingRows className="border-y border-line">
      {mine ? (
        <ThisDevice device={mine} hint={kinds} />
      ) : (
        <SettingRow
          label="This device"
          hint={hint}
          value={showTurnOn ? "Off" : "Not available"}
          action={showTurnOn && status.public_key ? <TurnOn publicKey={status.public_key} /> : undefined}
        />
      )}
      {others.map((device) => (
        <OtherDevice key={device.id} device={device} />
      ))}
    </SettingRows>
  );
}

function TurnOn({ publicKey }: { publicKey: string }) {
  const session = useClientSession();
  const turnOn = useTurnOnPhoneAlerts(session);
  const feedback = useActionFeedback(turnOn, {
    errorTitle: "Could not turn on phone alerts",
    successToast: (result) =>
      result.state === "on"
        ? "Phone alerts are on for this device"
        : result.state === "denied"
          ? "Your browser blocked notifications. Allow them in its site settings."
          : "Nothing changed. Tap again and choose Allow.",
  });
  return (
    <ActionButton
      variant="secondary-sm"
      status={feedback.status}
      successLabel="On"
      retryable={feedback.retryable}
      // The permission prompt starts inside the tap itself (Safari's rule); the rest follows.
      onClick={() => feedback.run({ permission: askNotificationPermission(), publicKey })}
    >
      Turn on phone alerts
    </ActionButton>
  );
}

function pausedWords(device: PushDevice): string | null {
  if (!device.paused_until) return null;
  return new Date(device.paused_until).getTime() > Date.now() ? `Paused until ${formatIST(device.paused_until)}` : null;
}

function ThisDevice({ device, hint }: { device: PushDevice; hint: string }) {
  const session = useClientSession();
  const pause = usePausePhoneDevice(session);
  const pauseFeedback = useActionFeedback(pause, { errorTitle: "Could not change the pause" });
  const test = useTestPhoneDevice(session);
  const testFeedback = useActionFeedback(test, {
    errorTitle: "Could not send a test",
    successToast: (data) => (data.queued ? "Test on its way" : "Sent a moment ago. Try again in a minute."),
  });
  const remove = useRemovePhoneDevice(session);
  const removeFeedback = useActionFeedback(remove, {
    errorTitle: "Could not turn off phone alerts",
    successToast: "Phone alerts are off for this device",
  });
  const [chosen, setChosen] = useState<PauseFor | null>(null);
  const paused = pausedWords(device);
  const pauseStatus = (which: PauseFor) => (chosen === which ? pauseFeedback.status : "idle");
  const runPause = (which: PauseFor) => {
    setChosen(which);
    pauseFeedback.run({ deviceId: device.id, pause: which });
  };

  return (
    <div className="space-y-3 py-3.5">
      <SettingRow
        className="py-0!"
        label={`This device · ${device.label ?? "Unnamed"}`}
        hint={paused ?? hint}
        value={paused ? "Paused" : "On"}
      />
      <div className="flex flex-wrap gap-2">
        {paused ? (
          <ActionButton variant="secondary-sm" status={pauseStatus("off")} successLabel="Resumed" onClick={() => runPause("off")}>
            Resume
          </ActionButton>
        ) : (
          <>
            <ActionButton variant="secondary-sm" status={pauseStatus("hour")} successLabel="Paused" onClick={() => runPause("hour")}>
              Pause 1 hour
            </ActionButton>
            <ActionButton variant="secondary-sm" status={pauseStatus("today")} successLabel="Paused" onClick={() => runPause("today")}>
              Pause for today
            </ActionButton>
          </>
        )}
        <ActionButton variant="secondary-sm" status={testFeedback.status} successLabel="Sent" onClick={() => testFeedback.run(device.id)}>
          Send a test
        </ActionButton>
        <ActionButton variant="text" status={removeFeedback.status} successLabel="Off" onClick={() => removeFeedback.run(device.id)}>
          Turn off
        </ActionButton>
      </div>
    </div>
  );
}

function OtherDevice({ device }: { device: PushDevice }) {
  const session = useClientSession();
  const remove = useRemovePhoneDevice(session);
  const feedback = useActionFeedback(remove, { errorTitle: "Could not remove the device", successToast: "Device removed" });
  const paused = pausedWords(device);
  return (
    <SettingRow
      label={device.label ?? "Another device"}
      hint={paused ?? `Added ${formatIST(device.created_at)}`}
      value={paused ? "Paused" : "On"}
      action={
        <ActionButton variant="text" status={feedback.status} successLabel="Removed" onClick={() => feedback.run(device.id)}>
          Remove
        </ActionButton>
      }
    />
  );
}
