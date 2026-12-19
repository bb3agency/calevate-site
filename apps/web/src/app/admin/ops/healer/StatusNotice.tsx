"use client";

import { useEffect, useState } from "react";

import { resetIfSettled } from "@/app/admin/resetIfSettled";
import { useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { FIELD, FIELD_LABEL } from "@/components/ui";
import { usePostStatus, type HealerIncident, type StatusComponentKey } from "@/lib/api/opsHealer";

export const STATUS_COMPONENTS: { value: StatusComponentKey; label: string }[] = [
  { value: "calls", label: "Phone calls" },
  { value: "numbers", label: "Phone numbers" },
  { value: "dashboard", label: "Dashboard" },
  { value: "assistant", label: "Pip" },
];

/**
 * An open problem's notice on the public status page: post it, change what it says, or take
 * it off while the problem is still open. Closing the problem ("Mark as handled") is what
 * ends a notice for good; this is for a notice that is wrong now, such as the outage
 * playbook's automatic one once the scope is known (runbooks/auto-healer.md §3).
 */
export function StatusNotice({
  incident,
  editing,
  onClose,
}: {
  incident: HealerIncident;
  /** Which dialog the problem's menu asked for. */
  editing: "post" | "remove" | null;
  onClose: () => void;
}) {
  const post = usePostStatus();
  const feedback = useActionFeedback(post, {
    errorDisplay: "inline",
    successToast: "Status page updated",
  });
  const [title, setTitle] = useState("");
  const [component, setComponent] = useState<StatusComponentKey>(incident.component ?? "calls");
  // Each opening starts from what the public reads now.
  useEffect(() => {
    if (editing === null) return;
    resetIfSettled(post);
    setTitle(incident.public_title ?? "");
    setComponent(incident.component ?? "calls");
    // Only on opening: a background refresh must not write over what is being typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);
  useEffect(() => {
    if (feedback.status === "success") onClose();
    // `onClose` is a new function on every render of the row.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feedback.status]);
  const close = () => {
    resetIfSettled(post);
    onClose();
  };
  const trimmed = title.trim();
  return (
    <>
      {incident.public && (
        <p className="text-meta text-ink">
          On the status page: <span className="font-medium">“{incident.public_title}”</span>
        </p>
      )}
      {editing === "post" && (
        <ConfirmDialog
          title={incident.public ? "Change the status page notice" : "Show this on the status page"}
          confirmLabel={incident.public ? "Change it" : "Post it"}
          tone="primary"
          pendingLabel="Posting…"
          status={feedback.status}
          confirmDisabled={trimmed.length < 3}
          error={post.error}
          onCancel={close}
          onConfirm={() =>
            feedback.run({ incidentId: incident.id, title: trimmed, component })
          }
        >
          <p>The public reads this at whybvoice.com/status. Name no client and no supplier.</p>
          <label className="mt-3 block">
            <span className={FIELD_LABEL}>What the public reads</span>
            <input
              className={FIELD}
              value={title}
              maxLength={120}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <label className="mt-3 block">
            <span className={FIELD_LABEL}>Which part</span>
            <select
              className={FIELD}
              value={component}
              onChange={(event) => setComponent(event.target.value as StatusComponentKey)}
            >
              {STATUS_COMPONENTS.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
        </ConfirmDialog>
      )}
      {editing === "remove" && (
        <ConfirmDialog
          title="Take this off the status page?"
          confirmLabel="Take it off"
          pendingLabel="Taking it off…"
          status={feedback.status}
          error={post.error}
          onCancel={close}
          onConfirm={() => feedback.run({ incidentId: incident.id, title: null, component })}
        >
          The public stops seeing this notice. The problem itself stays open here.
        </ConfirmDialog>
      )}
    </>
  );
}
