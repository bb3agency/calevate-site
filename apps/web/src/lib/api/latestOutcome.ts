/**
 * The failure to show where several actions share one error line: the newest action's, or none
 * when that one is under way or went through. Reading them in a fixed order (`a.error ??
 * b.error`) kept an old refusal on screen over what the last press actually came to.
 */
export function latestFailure(...actions: readonly { error: unknown; submittedAt: number }[]): unknown {
  let newest: { error: unknown; submittedAt: number } | null = null;
  for (const action of actions) {
    if (action.submittedAt > 0 && (newest === null || action.submittedAt >= newest.submittedAt)) newest = action;
  }
  return newest?.error ?? null;
}
