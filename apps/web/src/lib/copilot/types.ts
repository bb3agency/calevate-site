import type { StepResults } from "./liveEvents";

/**
 * The vocabulary the screen assistant and the screens it can fill in agree on.
 *
 * Everything here is a description of a screen a human is looking at, not of an API
 * resource — which is why nothing in this file is generated from the OpenAPI schema and
 * why every value is a STRING. A control on a form holds text until somebody submits it;
 * `""` is the honest spelling of "empty", and a number that has been through
 * `JSON.parse` on the way to a rupee field would be hard rule 7's defect one screen
 * earlier. The screen converts on the way in and on the way out; this layer never does.
 *
 * ## The one rule that shapes the whole module
 *
 * A screen DECLARES what it holds (`useCopilotSurface`), and the assistant reads that
 * declaration. Nothing here scrapes the DOM to find out what is on screen. Scraping is
 * the design that appears to work on the screen you tested and silently reads a
 * neighbouring dialog's inputs on the next one, and it cannot tell a rupee ceiling from
 * a phone number, which is exactly the distinction `personal` below has to carry.
 */

/** What kind of control a field is — the wire's own six, spelled the way it spells them. */
export type CopilotFieldType = "text" | "number" | "select" | "bool" | "date" | "textarea";

/**
 * What a field holds that a person would recognise as being ABOUT a person.
 *
 * A boolean would have been enough for the wire (`redacted: true`), and it is not enough
 * here: the placeholder handed to the model has to be readable enough for it to reason
 * with ("«PHONE_1» is the escalation number") and it must not be guessed from the value.
 * Sniffing was the alternative and it fails in both directions — a `+91…` in a WhatsApp
 * TEMPLATE ID is not a phone number, and a customer's name is not detectable at all.
 * So the screen says which kind it is, because the screen is the only thing that knows.
 */
export type PersonalKind = "phone" | "email" | "name" | "text";

export interface CopilotOption {
  value: string;
  label: string;
}

export interface CopilotField {
  /**
   * The field's stable, semantic id — and, wherever the screen has one, the DOM `id` of
   * the control itself.
   *
   * The same idea as `lib/api/businessProfile.ts::profileFieldId`, which derives `#profile-services-1
   * -price_inr` from the wire path `services.1.price_inr`, and the same reason: a control
   * and the thing said about it must not be given two different names. It is what the
   * model names in a `fill`, what `apply` dispatches on, and what the highlight looks up.
   */
  id: string;
  label: string;
  type: CopilotFieldType;
  /** The value as it is RIGHT NOW. `""` is empty; there is no `null`. */
  value: string;
  /** Every accepted value, for a `select` or a set of choice cards. */
  options?: CopilotOption[] | null;
  /** Default true. A read-only field is still worth SENDING — the model reasons about it. */
  writable?: boolean;
  /** The sentence already under the control, if it explains something a model would need. */
  help?: string | null;
  /** Set when the value is personal data. See `redaction.ts` — this is D-127 G-2's seam. */
  personal?: PersonalKind;
  /**
   * The language a line callers HEAR is spoken in ("te-IN"), on an opening line or an
   * example line (D-832). The server refuses a fill of it that uses a textbook word the
   * language's spoken-style list names.
   */
  spokenLanguage?: string;
  /**
   * An instruction the in-call model reads and no caller hears (the role, the goal, a guide
   * step, the ending). The server refuses a fill of it written in an Indic script (D-831).
   */
  instruction?: boolean;
}

/**
 * How a screen keeps what is filled into it (D-832), which is what the panel tells the
 * person after a fill: `button`, held until the screen's save button; `autosave`, kept as a
 * draft at once and live only through `liveStep`; `immediate`, saved as each change is
 * made; `view`, a filter that changes only what is shown.
 */
export type CopilotSaves = "button" | "autosave" | "immediate" | "view";

/** Something loaded on the screen that is not editable but is worth knowing. */
export interface CopilotFact {
  key: string;
  label: string;
  value: string;
  personal?: PersonalKind;
}

/**
 * One field the assistant wants filled in. The wire's `fill` item, unchanged.
 *
 * `value` IS NOT ALWAYS A STRING, and declaring it as one crashed the panel. The server
 * types each filled value to the field's own declared `type`: a `bool` field gets `true`,
 * a `number` field gets `12` — deliberately, because sending `"12"` for a number would
 * make the browser parse a value the server had already validated. Since
 * `CopilotFieldType` has always included `"bool"` and `"number"`, any screen declaring
 * one would have reached `restore(item.value)`, whose body is `text.split(...)`, and
 * thrown a TypeError on the first fill.
 *
 * Found by the server lane before either half shipped; the fix is here rather than a
 * server that stringifies, because the type a control holds is a property of the control.
 */
export interface CopilotFillItem {
  field_id: string;
  value: string | number | boolean | null;
}

/**
 * One screen's declaration of itself.
 *
 * `apply` is deliberately the ONLY way a value reaches the screen, and it is the screen's
 * own function: the screens that hold a typed draft object apply to their setter, which
 * is a real state update React re-renders from, rather than being driven through their
 * own DOM. `dom.ts` exists for the minority that have neither a draft nor per-field
 * setters, and says at its top why it is the last resort.
 */
export interface CopilotSurface {
  /** The route as a human would name it — `/c/{slug}/agents/new`, slug substituted. */
  route: string;
  /** What the screen is called on screen. Sent so the model can say "this screen". */
  title: string;
  realm: "client" | "admin";
  /**
   * ADMIN REALM ONLY: the client account this page is about. Sent as the ask's
   * `tenant_id`, which is what scopes the assistant's account tools and its live account
   * state to that client (`AdminCopilotAskIn`). Without it an operator on a client's page
   * gets an assistant that can read only what the page volunteered. Screens under
   * `/admin/tenants/{id}` need not set it: `adminTenantOf` reads it from the address.
   */
  tenantId?: string;
  fields: CopilotField[];
  facts?: CopilotFact[];
  /** How this screen keeps filled values. Undefined reads as `button`, the common case. */
  saves?: CopilotSaves;
  /** With `autosave`: the control that puts the draft live, as labelled ("Put it live"). */
  liveStep?: string;
  /**
   * Put these values into the screen. Called once per batch, never per field: a screen
   * with one draft object must be able to apply six fields in ONE state update, because
   * six sequential updates against a stale closure lose five of them.
   *
   * Unknown `field_id`s are the screen's to ignore. The panel already filters to declared
   * ids, so anything reaching here that is not declared is a bug on our side, not the
   * model's, and a screen crashing on it would take the console with it.
   */
  apply: (items: CopilotFillItem[]) => void;
  /**
   * IS THERE WORK ON THIS SCREEN THAT WOULD BE LOST BY LEAVING IT? D-524.
   *
   * The assistant can now open another screen (`CopilotNavigation`), and the one thing the
   * SERVER cannot know is whether the form in front of the person is dirty — it is told
   * that fields exist, never that any of them has been touched. So this is the screen's
   * own answer, and it is the AUTHORITATIVE one when it is given: `true` means ask before
   * leaving, `false` means "I have nothing unsaved, go".
   *
   * **OPTIONAL, AND WHAT `undefined` MEANS IS "I DID NOT SAY", NEVER "NO".** A screen that
   * has not been taught this question is not a screen with nothing to lose, so
   * `unsaved.ts` falls back to a conservative reading — a screen with any writable field
   * is treated as possibly dirty and the person is asked. Asking when there was nothing to
   * lose costs one click; not asking when there was costs the work. Declare it and the
   * question stops being asked needlessly; leave it out and nothing is ever discarded
   * silently.
   *
   * Read at navigation time through the holder, like every other value here, so it is the
   * state at the moment of the move rather than at the moment of the question.
   */
  unsaved?: boolean;
  /**
   * Set ONLY by `fallback.ts::fallbackSurface`, on the surface the dock composes for a
   * screen that declared nothing (D-501). Never set by a screen: a screen that sets it
   * would be claiming it cannot see itself.
   *
   * It exists because the panel's copy has to be able to tell the two apart, and the
   * FIELD COUNT cannot: a read-only screen declaring `noFill` and zero fields is a real
   * declaration, and telling its user "I can't see this screen" would be as wrong as
   * telling a fallback's user "this screen has 0 fields".
   */
  undeclared?: boolean;
}

/**
 * The wire value as the string a text-shaped control holds.
 *
 * `CopilotFillItem.value` is typed to the FIELD, so a screen that declared `text` gets a
 * string and one that declared `bool` gets a boolean — but the union permits every shape
 * at the call site, and a screen holding `useState<string>` cannot take the others. This
 * is the one coercion, in one place, so eleven screens do not each grow a cast.
 *
 * `null` becomes `""` because on a text control that is what "clear it" looks like; there
 * is no other representation of empty in a `useState<string>`. A boolean or a number
 * reaching here means a screen declared a type it does not hold — `String()` is wrong but
 * recoverable, where a crash mid-fill loses the whole batch including the fields that
 * were right.
 */
export function asText(value: CopilotFillItem["value"]): string {
  return value === null ? "" : String(value);
}

/**
 * The `apply` a READ-ONLY screen declares — a dashboard, a log, a statement.
 *
 * Most screens in the client console hold no writable control at all: they render counts,
 * statuses and a filter or two. They still declare themselves, because a launcher that is
 * absent on nineteen screens out of thirty teaches a person the assistant does not exist,
 * and because the copilot's read tools can answer "why is this campaign held" perfectly
 * well from a screen whose only contribution is "you are on the campaign screen and
 * the launch check says held".
 *
 * A named export rather than `apply: () => {}` written out at each of those call sites:
 * one spelling means a reader can tell "this screen has nothing to fill" from "this screen
 * forgot to wire its setters", which two dozen anonymous empty arrows cannot.
 *
 * It takes NO parameter, which is what TypeScript wants of a function used where one
 * taking `CopilotFillItem[]` is expected — a narrower parameter list is assignable, and
 * naming an argument this body cannot use is an unused binding the linter is right about.
 * Nothing reaches it in any case: the panel filters fills to DECLARED ids, and a screen
 * that declares no writable field has none to be filled.
 */
export function noFill(): void {
  /* Nothing to fill — see above. */
}

/**
 * A described, server-signed intent — the `proposal` SSE frame, unchanged.
 *
 * **NOTHING HAS HAPPENED WHEN ONE OF THESE ARRIVES.** It is the copilot's write surface,
 * and the whole design is that the write tools cannot mutate anything: they read, they
 * describe, and they return this (`apps/api/copilot/write_tools.py`). The change happens
 * only if the person presses Confirm, which posts `token` back — UNCHANGED, and with
 * nothing beside it — to `POST /v1/copilot/confirm`.
 *
 * ## Every string here is the SERVER'S, and the browser composes none of them
 *
 * `title`, `summary`, `current` and `proposed` are written server-side from what the tool
 * READ, not from what the model said it would do. A console that re-derived the sentence
 * from `tool` and `object_id` would be a second, drifting account of the change, and it
 * would be the one the person actually approved. So the card renders these verbatim; the
 * only strings it adds are its own chrome ("Confirm", "Dismiss", "Suggestion").
 *
 * `current` is nullable because a tool may have no single value to name; every tool
 * shipped so far has one, and the pair is what makes the decision informed — "set this to
 * Hot" is a label, "it is Contacted now, this makes it Hot" is a description.
 *
 * `object_id` is an id and never a name or a number (hard rule 6): this crosses the same
 * wire the answer does. It is not rendered.
 *
 * `expires_at` is an ISO instant five minutes after minting. The card disables its own
 * Confirm at that point rather than letting somebody click into a refusal.
 */
export interface CopilotProposal {
  token: string;
  tool: string;
  title: string;
  summary: string;
  object_type: string;
  object_id: string;
  current: string | null;
  proposed: string;
  /**
   * What it costs, in a sentence, or `null` for "nothing". D-500.
   *
   * Never a rupee figure, deliberately: the per-minute rate is a property of the account's
   * plan, so the server's sentence says what is billed and names the screen that holds the
   * amount. Render it verbatim when it is non-null and render nothing when it is null —
   * "Cost: none" is a line that makes a free action look like a priced one.
   */
  cost: string | null;
  /**
   * Whether and how it can be taken back. NEVER null, and never softened.
   *
   * This is the field the console owes the person most. The panel offers an Undo for a
   * field fill, so somebody has already learned that this assistant's changes come back —
   * and for a launch they do not. Render it on every card.
   */
  reversal: string;
  expires_at: string;
  /**
   * The step-up string an ADMIN action's confirm must send as `X-Confirm-Action`, or a
   * client emailed-code template with `{org}` for the account (D-893), or
   * absent/`null` (D-694). The same string the console button for that action sends.
   */
  confirm_action?: string | null;
  /**
   * Set when the proposal is a PLAN over many records (D-893): the card reads the plan from
   * `GET /v1/copilot/plans/{plan_id}` and Confirm with this token approves exactly it.
   */
  plan_id?: string | null;
}

/**
 * A TIER 1 action that HAS ALREADY HAPPENED — the `action` SSE frame, unchanged. D-500.
 *
 * **THE OPPOSITE PROMISE FROM `CopilotProposal`, AND THE TWO MUST NEVER LOOK THE SAME.**
 * A proposal is an offer with a Confirm button and nothing behind it yet; this is a
 * receipt. There is no token and no button, because the change is done: the assistant's
 * risk tiering (`apps/api/copilot/actions.py`) lets an action run without a click only when
 * it is reversible, reaches no caller and spends nothing, and creating a draft agent is the
 * shape of that.
 *
 * Every string is the SERVER'S. `detail` is composed from what the executor returned,
 * `reversal` says what taking it back would mean, and `where` says where the result now
 * lives — which is the console's half of "act without navigating": the assistant does the
 * thing from whatever screen the person is on and then tells them where it went, rather
 * than moving them or pre-filling a form for them to save.
 *
 * `applied: false` means the world was already in that state, which is a real outcome and
 * not a failure (D-65).
 */
export interface CopilotAction {
  tool: string;
  title: string;
  detail: string;
  object_type: string;
  object_id: string;
  applied: boolean;
  reversal: string;
  where: string;
  /**
   * The activity-log row this action wrote (D-694), which an Undo posts back. Absent or
   * `null` on a receipt with nothing behind it to undo.
   */
  action_id?: string | null;
  /**
   * Until when Undo is offered — an ISO instant — or `null` when there is nothing to undo
   * (a change that moved nothing). A question asked again replays the first receipt with
   * `applied: false` and the first change's window. The receipt hides its Undo button once
   * this has passed.
   */
  undoable_until?: string | null;
}

/**
 * A SCREEN TO OPEN — the `navigate` SSE frame. D-524.
 *
 * **THE ONE FRAME ON THIS STREAM THE BROWSER HAS TO ACT ON.** Text, fills, proposals,
 * receipts and steps are all things to render; this one is a route change, so it is a
 * separate type and a separate handler for `CopilotAction`'s reason — one shape carrying
 * both would be a receipt that sometimes navigates.
 *
 * It is Tier 1 (`apps/api/copilot/actions.py`): reversible with the back button, reaching
 * no caller, spending nothing. So it arrives with no token and no Confirm button, and it is
 * RENDERED as a receipt exactly like `CopilotAction`.
 *
 * ## `route` is a TEMPLATE, and it is checked here before anything moves
 *
 * It carries a literal `{slug}` (`/c/{slug}/credits`) because the server is never told this
 * account's slug on this path — a declaring screen sends the template
 * (`lib/copilot/registry.ts`). `resolveDestination` substitutes the slug and then checks the
 * result against `lib/clientNav.ts`; a route that is not in that list does not navigate,
 * whatever the server said. The server side is the same shape (the model names a SCREEN and
 * the route is a constant from an inventory), so there are two closed lists and neither half
 * moves anybody on the other's word alone.
 *
 * `screen`, `where`, `detail` and `reversal` are the server's own sentences and are the only
 * things a person is shown or a screen reader hears. `route` is never rendered.
 */
export interface CopilotNavigation {
  tool: string;
  /* The destination's name as the sidebar spells it — "Credits & billing". The example
     used to be "Calling credit", which was one of the FOUR money entries D-525 collapsed
     into that one hub; a doc comment quoting a sidebar label that no longer exists is how
     the next reader learns the wrong vocabulary from us. */
  screen: string;
  /** The route TEMPLATE, `{slug}` unsubstituted. Acted on, never rendered. */
  route: string;
  /** "Credits & billing, under Account in the left sidebar". */
  where: string;
  /** "Opening …" — never "Opened", because this browser decides when. */
  detail: string;
  /** How to come back. The panel's Undo does not reach a route change. */
  reversal: string;
}

/**
 * One tool call as it happens — the `step` SSE frame. D-500.
 *
 * TWO FRAMES PER CALL, sharing an `id`: `running` when it starts, then exactly one of
 * `done` / `refused` / `failed`, which normally carries `elapsed_ms` — but not always, and
 * the exception is the point: a `refused` step that ran nothing reports NO duration rather
 * than "0 ms". Key the row by `id` and REPLACE it, rather than appending, or one lookup
 * renders as two lines.
 *
 * Purely observational: dropping every one of these loses no outcome, which is what makes
 * it safe to render live. `args` and `detail` are bounded previews the server has already
 * stripped and truncated; they are the person's own account data going back to the person's
 * own screen, and they are never logged or stored anywhere.
 */
export interface CopilotStep {
  id: string;
  tool: string;
  status: "running" | "done" | "refused" | "failed";
  args: string;
  /**
   * OPTIONAL ON THE WIRE, not merely nullable — `CopilotStepEvent` declares only `id`,
   * `tool`, `status` and `args` as required (`apps/api/copilot/stream_contract_test.py`
   * pins that literally), so a frame may omit this key entirely.
   */
  detail?: string | null;
  /**
   * How long the call took, in milliseconds — or absent/`null`.
   *
   * NULL IS NOT ZERO, and this is the reason the field is read with `!= null` rather than
   * `!== null` everywhere: it is null while the step is still running AND when nothing was
   * timed at all, which is what a refusal that ran nothing reports. Rendering "0 ms" for
   * that would claim a lookup happened instantly when no lookup happened.
   */
  elapsed_ms?: number | null;
  /**
   * The words a person reads for this step ("Searching your calls…" while it runs,
   * "Searched your calls" once done), from the server's one label table
   * (`apps/api/copilot/step_labels.py`). Optional: an older server sends none.
   */
  label?: string | null;
  /**
   * A troubleshoot read's checklist (D-935, `CopilotDiagnosis`): drawn as a card under the
   * steps. Absent on every other step.
   */
  diagnosis?: CopilotDiagnosis | null;
  /**
   * A form fill's fields, by this screen's own ids; absent on every other step. A refused
   * fill whose every field a later fill wrote reads as tried again (`StepList`).
   */
  field_ids?: string[] | null;
  /** What a read tool found (campaigns, agents, sources, calls, leads), for the step's row. */
  results?: StepResults | null;
}

/** One troubleshoot check's button: a console screen, or a sentence sent to Pip. */
export interface CopilotCheckFix {
  label: string;
  screen?: string | null;
  route?: string | null;
  where?: string | null;
  ask?: string | null;
}

/** One troubleshoot check. `unknown` is an answer: it was not checked, not "fine". */
export interface CopilotCheck {
  key: string;
  label: string;
  status: "ok" | "problem" | "unknown";
  detail: string;
  evidence?: string[];
  fix?: CopilotCheckFix | null;
}

/** The checks of one troubleshoot question, in order; the first `problem` is the cause. */
export interface CopilotDiagnosis {
  family: "agent" | "call" | "campaign" | "delivery" | "knowledge";
  subject: string;
  verdict: string;
  checks: CopilotCheck[];
}

/**
 * A request handed to a BACKGROUND JOB — the `job` SSE frame (D-694).
 *
 * The job keeps working after the answer ends. The panel follows it on
 * `GET /v1/copilot/jobs/{job_id}`; anything irreversible it reaches waits in the Approvals
 * inbox rather than happening.
 */
export interface CopilotJobFrame {
  job_id: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  goal: string;
  detail: string;
}
