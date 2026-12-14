"use client";

import { useState } from "react";

import { keepViewAsGrantsOf } from "@/lib/api/admin";
import { useAdminSessionRow } from "@/lib/authn/adminSession";

/**
 * Lets go of the view-as grants another operator left in this tab, before any screen asks with
 * one. The API refuses a grant that is not the operator's own, and the tab would go on sending
 * it until it was about to expire. Render it first inside the admin session gate: it acts while
 * rendering, and every read starts after.
 */
export function ViewAsGrantsOwner(): null {
  const operatorId = useAdminSessionRow()?.subject_id ?? null;
  const [checked, setChecked] = useState<string | null>(null);
  if (operatorId !== null && checked !== operatorId) {
    keepViewAsGrantsOf(operatorId);
    setChecked(operatorId);
  }
  return null;
}
