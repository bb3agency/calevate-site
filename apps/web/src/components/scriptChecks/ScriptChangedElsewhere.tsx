"use client";

import { useState } from "react";

import { ProblemNotice, SECONDARY_BUTTON_SM } from "@/components/ui";
import type { ApiProblem } from "@/lib/api/client";

/**
 * A script save refused because the script changed after the editor opened it
 * (`script_changed_elsewhere`): the server's sentence, and Reload, which reads the newer script
 * and closes the editor, so the owner makes their change again on top of it.
 */
export function ScriptChangedElsewhere({ error, onReload }: { error: ApiProblem; onReload: () => Promise<unknown> }) {
  const [reloading, setReloading] = useState(false);
  const reload = async () => {
    setReloading(true);
    try {
      await onReload();
    } finally {
      setReloading(false);
    }
  };
  return (
    <div role="group" aria-label="The script changed" className="space-y-2">
      <ProblemNotice error={error} />
      <button type="button" className={SECONDARY_BUTTON_SM} disabled={reloading} onClick={() => void reload()}>
        {reloading ? "Reloading…" : "Reload the script"}
      </button>
    </div>
  );
}
