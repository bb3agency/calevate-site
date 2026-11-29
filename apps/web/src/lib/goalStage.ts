/**
 * The lead stages by the names a business reads them. `hot` is the platform's key and a sales
 * word that a business selling nothing does not have (founder, 5 Nov 2026: an app calling its
 * registered users has no "hot lead"), so its platform name is "Goal reached"; a business may
 * name any stage in its own words (`/v1/lead-stages`, "App installed"). The server spells
 * the same mapping (`crm/lead_definition.stage_name`) in emails and the bell. Its own module,
 * with no imports, because the shared UI kit reads it too.
 */
export const GOAL_STAGE = "Goal reached";

/** A business's own stage names, stage key to name. Empty shows the platform's. */
export type StageLabels = Readonly<Record<string, string>>;

/** A stage's platform name: `hot` by its goal name, any other capitalised. */
export function defaultStageLabel(stage: string): string {
  if (stage === "hot") return GOAL_STAGE;
  const words = stage.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** A lead stage as a reader sees it: the business's own name when it has one. */
export function stageLabel(stage: string, labels: StageLabels = {}): string {
  return (Object.hasOwn(labels, stage) ? labels[stage] : undefined) || defaultStageLabel(stage);
}

/**
 * What "reached the goal" says after a count or a name: "reached a goal" until the business
 * names its goal stage, then "at App installed". The server's `goal_reached_words`.
 */
export function goalReachedWords(labels: StageLabels = {}): string {
  const named = Object.hasOwn(labels, "hot") ? labels.hot : "";
  return named ? `at ${named}` : "reached a goal";
}
