"use client";

import { useRef, useState } from "react";

import { ConfirmDialog } from "@/components/confirmDialog";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";

import { StatusPill } from "@/components/admin/kit";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { FoldPanel, FoldPanels } from "@/components/console/foldPanel";
import { SettingRow, SettingRows } from "@/components/console/settingRow";

import { WriteFailure } from "@/app/admin/writeFailure";
import { WithheldPanel, forbiddenReason, isForbidden } from "@/app/admin/withheld";
import { CheckCircle2, KeyRound, Lock, RefreshCw, ShieldCheck, TriangleAlert } from "lucide-react";

import {
  FIELD,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatCount,
  formatIST,
} from "@/components/ui";
import { CopyButton } from "@/components/interior/copy-button";
import { TypedConfirmation, confirmationMatches } from "@/components/typedConfirmation";
import { useFormValidation } from "@/components/formValidation";
import {
  KeyField,
  MonoValue,
  TestOutcome,
} from "@/app/admin/ops/opsLanguage";
import { groupCredentials } from "@/app/admin/ops/credentialGroups";
import { credentialAnchor } from "@/app/admin/ops/config/configSections";
import {
  useKekState,
  useRemoveSecret,
  useRewrapKeks,
  useSecrets,
  useSetSecret,
  useTestSecret,
  type KekState,
  type PlatformSecret,
  type RewrapResult,
  type SecretsList,
} from "@/lib/api/opsSecrets";

/**
 * Credentials (§8 panel 3) and key management (§8 panel 4).
 *
 * ## What this screen can and cannot do, and why the asymmetry is the security model
 *
 * It can INSTALL a credential and it can TEST one. It can never READ one. §7: "There is
 * no read-back route and there will not be one" — a console that can display a
 * credential leaks every credential through one screenshot or one compromised session.
 * So every row here shows a key name, four characters, a version and a date, and the
 * form is write-only. That is not a UI limitation to work around; it is the property
 * that makes §10's accepted trade acceptable.
 *
 * §10 states the trade plainly and this screen is where it lands: today, stealing every
 * vendor credential requires VPS access; after this, one compromised admin session is
 * enough to REPLACE them. It cannot exfiltrate them, every write is audited into the
 * hash-chained ledger, and every write fires an alert.
 *
 * ## Test before set, and the three ways a test can fail to be a yes
 *
 * `POST /test` sends the candidate to the vendor and stores nothing, so a wrong key is
 * refused at the screen rather than at the next call. The outcomes are deliberately not
 * collapsed: `rejected` is the vendor saying no, `unreachable` is the vendor having a
 * bad day, and `no_probe` is this build having no way to ask. Only the first is a
 * reason to go and find a different key, and rendering the other two as failures would
 * send an operator to rotate a credential that was fine.
 *
 * A green result also states its own limits: it proves the credential authenticates for
 * one read, not that it has every scope this platform uses.
 *
 * ## §52, on a screen where an invented value is worse than usual
 *
 * Loading is a skeleton, failure is a refusal. A credential list rendered from a failed
 * read would show every key as "not installed", which reads as "this platform has no
 * Sarvam key" — an operator would then install one over a working credential.
 *
 * ## What the hardening pass changed
 *
 * 1. **A verdict belongs to ONE candidate, and dies with it.** The test mutation used to
 *    live on the ROW, so its green box outlived the value it was about: type key A, test
 *    it, accept, then edit the box to key B — the tick stayed on screen, above a
 *    different credential, and Install stored B. Worse, closing the form and reopening it
 *    left the same tick over an EMPTY box. The mutations now live in the form, which
 *    unmounts, and any edit to the candidate clears the verdict outright.
 * 2. **An unverified probe is not a tick.** Most probes report `verified=false`
 *    (apps/api/ops/secret_probes.PROBES). Only a verified acceptance gets the green tick;
 *    the rest say what they are in the title.
 * 3. **The install says what the SERVER stored**, from the returned `SecretOut` — the
 *    last four characters and the version it landed at. Before, a successful install
 *    closed the form and produced nothing at all, so an operator's only evidence was a
 *    list refetch that looks identical whether their key or the previous one is in it.
 * 4. **The rewrap cannot double-fire**, and the plaintext does not outlive the form —
 *    see `CREDENTIAL_MUTATION_GC_MS` in `lib/api/opsSecrets.ts`.
 */

type SecretsState =
  | { status: "loading" }
  | { status: "unreadable" }
  /** The server ANSWERED, and the answer was "not you". See `withheld.tsx`. */
  | { status: "forbidden"; said: string | null }
  | { status: "read"; list: SecretsList };

export function secretsState(query: {
  data: SecretsList | undefined;
  error: unknown;
  isLoading: boolean;
}): SecretsState {
  // BEFORE `unreadable`, because a 403 is not a failure to read — it is a read that
  // succeeded in refusing. The two need opposite sentences: "we could not find out"
  // invites a retry (and `ProblemNotice` offers one), while this refusal is settled and
  // pressing the button again can only produce it a second time. The window where an
  // operator meets this at all is narrow — `/admin/ops` withholds the panel outright once
  // `/v1/admin/me` has answered — and it is exactly the window where the identity read is
  // slow or dead, i.e. when the console is least able to explain itself.
  if (isForbidden(query.error)) {
    return { status: "forbidden", said: forbiddenReason(query.error) };
  }
  if (query.error) return { status: "unreadable" };
  if (query.isLoading || !query.data) return { status: "loading" };
  return { status: "read", list: query.data };
}

export function SecretsPanel({
  access,
}: {
  access: { allowed: boolean; reason: string | null };
}) {
  const query = useSecrets();
  const state = secretsState(query);
  // The list is read again every minute: one failed read says so above the rows and leaves them,
  // because one may be open with a pasted key that nobody can show again.
  const listed = state.status === "unreadable" || state.status === "read" ? query.data?.secrets : undefined;

  if (state.status === "forbidden") {
    return (
      <WithheldPanel
        title="Vendor credentials"
        reason={state.said ?? "Your admin role cannot see installed credentials."}
        subject="This panel would list the key names this deployment holds and the last four characters of each."
      />
    );
  }

  return (
    <>
      <Section
        panel
        title="Vendor credentials"
        action={
          listed && (
            <span className="text-meta tabular-nums text-ink-muted">
              {listed.filter(inForce).length} of {listed.length} set
            </span>
          )
        }
        description="The vendor keys this platform holds, shown only by their last four characters."
        info="You can install a key here and test it with the vendor, but this screen can never show you a stored key. If you need the value itself, get it from your vendor's dashboard — it is never kept anywhere you can read it back."
      >
        <div className="space-y-4 empty:hidden">
          {query.error && <ProblemNotice error={query.error} onRetry={() => query.refetch()} />}
          {state.status === "loading" && <Skeleton rows={3} />}

          {state.status === "unreadable" && (
            <NoticeBox
              tone="warn"
              title="We could not read which credentials are installed"
            >
              <p>Do not install a key over one that may be working. The error above says why.</p>
            </NoticeBox>
          )}

        </div>
      </Section>
      {listed && (
        <FoldPanels>
          {groupCredentials(listed).map(({ title, held }) => (
            <FoldPanel
              key={title}
              title={title}
              aside={`${held.filter(inForce).length} of ${held.length} set`}
              hint={missing(held)}
              defaultOpen={listed.length <= SHORT_LIST}
            >
              <ul className="divide-y divide-line [&>li:first-child>div]:pt-0 [&>li:last-child>div]:pb-0">
                {held.map((secret) => (
                  <li
                    key={secret.key}
                    id={credentialAnchor(secret.key)}
                    className="scroll-mt-4 data-[search-hit]:rounded-md"
                  >
                    <SecretRow secret={secret} access={access} />
                  </li>
                ))}
              </ul>
            </FoldPanel>
          ))}
        </FoldPanels>
      )}
    </>
  );
}

/** With this many credentials or fewer, every group opens. */
const SHORT_LIST = 8;
/** Missing keys named on a folded group before "and N more". */
const NAMED = 3;

/** A value saved here or on the server itself is the one in force. */
function inForce(secret: PlatformSecret): boolean {
  return secret.installed || secret.shadowed_by_env;
}

function missing(held: readonly PlatformSecret[]): string | undefined {
  const names = held.filter((secret) => !inForce(secret)).map((secret) => credentialLabel(secret.key));
  if (names.length === 0) return undefined;
  const more = names.length - NAMED;
  return `Not set: ${names.slice(0, NAMED).join(", ")}${more > 0 ? ` and ${more} more` : ""}`;
}

/**
 * A plain name for a credential, shown above its machine key.
 *
 * The key IS fairly self-describing (`cartesia_api_key`), but a person reads "Cartesia API key"
 * faster than the snake_case, and the machine key is always printed beneath it so nothing
 * is hidden. This only reshapes the key's own words — it makes no claim about the vendor —
 * so a new credential the console has never seen still gets a readable title.
 */
function credentialLabel(key: string): string {
  return key
    .split("_")
    .map((word) => {
      if (word === "api") return "API";
      if (word === "url") return "URL";
      if (word === "id") return "ID";
      return word.charAt(0).toUpperCase() + word.slice(1);
    })
    .join(" ");
}

export function SecretRow({
  secret,
  access,
}: {
  secret: PlatformSecret;
  access: { allowed: boolean; reason: string | null };
}) {
  const [open, setOpen] = useState(false);
  // The SERVER's row for what was just stored. Held here rather than in the form, which
  // unmounts — deliberately, because unmounting is what drops the plaintext.
  const [stored, setStored] = useState<PlatformSecret | null>(null);
  const [removing, setRemoving] = useState(false);
  const [removedRow, setRemovedRow] = useState<PlatformSecret | null>(null);

  return (
    <div className="py-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          {/* The plain vendor name first, then the machine key. `break-all` on the key:
              these are unbroken snake_case identifiers with no space for a browser to wrap
              at, so at 320px they painted 15px outside the card. */}
          <p className="flex flex-wrap items-center gap-2 text-body font-medium text-ink">
            {credentialLabel(secret.key)}
            {/* The server's own value is the one in force, whether or not one is saved here. */}
            <StatusPill tone={secret.installed || secret.shadowed_by_env ? "ok" : "neutral"}>
              {secret.shadowed_by_env ? "Set on the server" : secret.installed ? "Set" : "Not set"}
            </StatusPill>
          </p>
          <p className="mt-0.5 break-all text-meta text-ink-muted">
            <MonoValue>{secret.key}</MonoValue>
          </p>
          {secret.installed ? (
            <p className="mt-1 text-meta text-ink-muted">
              Ends <MonoValue className="font-semibold text-ink">…{secret.last_four}</MonoValue>{" "}
              (version <MonoValue>{secret.version}</MonoValue>
              {secret.versions > 1 && <> of {formatCount(secret.versions)}</>}) · last set{" "}
              {formatIST(secret.created_at)} by {secret.created_by ?? "unknown"}
            </p>
          ) : secret.version > 0 ? (
            // A removal is itself a version, so who removed it and when are on the row.
            <p className="mt-1 text-meta text-ink-muted">
              Removed {formatIST(secret.created_at)} by {secret.created_by ?? "unknown"} (version{" "}
              <MonoValue>{secret.version}</MonoValue> of {formatCount(secret.versions)})
            </p>
          ) : null}
          {secret.shadowed_by_env && (
            // The escape hatch that would otherwise make a rotation on this screen silently
            // do nothing: the same key is set on the server itself, and that always wins.
            <p className="mt-1 flex items-start gap-1.5 text-meta text-warn">
              <TriangleAlert aria-hidden className="mt-0.5 h-3 w-3 shrink-0" />
              <span>
                Set in the server environment as <MonoValue>{secret.env_var}</MonoValue>,
                which overrides this screen. Change or remove it there.
              </span>
            </p>
          )}
        </div>
        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={() => {
              // A receipt for the previous install must not sit above the next one.
              setStored(null);
              setRemovedRow(null);
              setOpen((was) => !was);
            }}
            disabled={!access.allowed}
            title={access.reason ?? undefined}
            aria-expanded={open}
            aria-label={
              open
                ? undefined
                : `${secret.installed ? "Rotate" : "Install"} ${credentialLabel(secret.key)}`
            }
            className={TEXT_ACTION}
          >
            {open ? "Cancel" : secret.installed ? "Rotate" : "Install"}
          </button>
          {/* No Remove on an environment-set key: the server's own value would stay in force. */}
          {secret.installed && !secret.shadowed_by_env && !open && (
            <button
              type="button"
              onClick={() => {
                setStored(null);
                setRemovedRow(null);
                setRemoving(true);
              }}
              disabled={!access.allowed}
              title={access.reason ?? undefined}
              aria-label={`Remove ${credentialLabel(secret.key)}`}
              className={TEXT_ACTION}
            >
              Remove
            </button>
          )}
        </div>
      </div>

      {open && (
        <SecretForm
          secret={secret}
          onStored={(row) => {
            setStored(row);
            setOpen(false);
          }}
        />
      )}

      {!open && stored && <StoredReceipt stored={stored} />}
      {!open && removedRow && <RemovedReceipt removed={removedRow} />}

      {removing && (
        <RemoveSecretDialog
          secret={secret}
          onClose={() => setRemoving(false)}
          onRemoved={(row) => {
            setRemovedRow(row);
            setRemoving(false);
          }}
        />
      )}
    </div>
  );
}

/**
 * What stops working when a key is removed, in the operator's terms. Named for the keys
 * whose effect is known; every other key gets the general sentence rather than a guess.
 */
export function removalConsequence(key: string): string {
  switch (key) {
    case "gemini_api_key":
      return "Pip, calls our own model answers and anything else on Google stop using it until a new key is added.";
    case "openai_api_key":
      return "Anything using OpenAI models will stop using OpenAI until a new key is added.";
    default:
      return "Anything on this platform that uses this key stops using it until a new one is installed.";
  }
}

/**
 * Removing a key: the consequence first, then the same typed confirmation an install asks
 * for. Red appears only on the final button, inside the dialog.
 */
function RemoveSecretDialog({
  secret,
  onClose,
  onRemoved,
}: {
  secret: PlatformSecret;
  onClose: () => void;
  onRemoved: (row: PlatformSecret) => void;
}) {
  const remove = useRemoveSecret();
  const removeFeedback = useActionFeedback(remove, { errorDisplay: "inline" });
  const [confirm, setConfirm] = useState("");
  const word = secret.key.toUpperCase();
  const ready = confirmationMatches(confirm, word, "exact");

  return (
    <ConfirmDialog
      title={`Remove the ${credentialLabel(secret.key)}?`}
      confirmLabel="Remove key"
      pendingLabel="Removing…"
      status={removeFeedback.status}
      successLabel="Removed"
      confirmDisabled={!ready}
      // A step-up refusal needs WriteFailure's re-confirm path, so the error is shown in
      // the body rather than through the dialog's generic notice.
      error={null}
      onCancel={onClose}
      onConfirm={() => {
        if (!ready || remove.isPending) return;
        remove.mutate({ key: secret.key }, { onSuccess: (row) => onRemoved(row) });
      }}
    >
      <p className="text-ink">{removalConsequence(secret.key)}</p>
      <p>
        The key ending <MonoValue>…{secret.last_four}</MonoValue> stops being used here. Revoke
        it in the vendor&apos;s dashboard too.
      </p>
      {remove.error && <WriteFailure error={remove.error} actionLabel="Remove" />}
      <TypedConfirmation
        match="exact"
        id={`secret-remove-${secret.key}`}
        phrase={word}
        value={confirm}
        onChange={setConfirm}
      />
    </ConfirmDialog>
  );
}

function RemovedReceipt({ removed }: { removed: PlatformSecret }) {
  return (
    <div className="mt-3 border-t border-line pt-3">
      <p role="status" className="flex items-start gap-2 text-body text-ink">
        <CheckCircle2 aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
        <span>
          Removed. <MonoValue>{removed.key}</MonoValue> is no longer set (version{" "}
          <MonoValue>{removed.version}</MonoValue> of {formatCount(removed.versions)}).
        </span>
      </p>
    </div>
  );
}

/**
 * What the SERVER stored, after it stored it.
 *
 * The four characters here come from the response, not from the candidate in the box —
 * which is the point: they are the server's proof it holds the value the operator meant,
 * and the only fragment anyone may ever see again. Before this existed, a successful
 * install closed the form and said nothing, so "did that work?" was answered by a list
 * that looks the same whether the new key or the old one is in it.
 */
function StoredReceipt({ stored }: { stored: PlatformSecret }) {
  return (
    <div className="mt-3 border-t border-line pt-3">
      <p role="status" className="flex items-start gap-2 text-body text-ink">
        <CheckCircle2 aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
        <span>
          Stored. <MonoValue>{stored.key}</MonoValue> now ends{" "}
          <MonoValue className="font-semibold">…{stored.last_four}</MonoValue> at version{" "}
          <MonoValue>{stored.version}</MonoValue>
          {stored.versions > 1 && <> of {formatCount(stored.versions)} kept</>}.
          {stored.shadowed_by_env && (
            <>
              {" "}
              <span className="font-semibold">
                It is not in force: the same key is set on the server itself (as{" "}
                {stored.env_var}), and the server&apos;s own setting wins.
              </span>
            </>
          )}
        </span>
      </p>
    </div>
  );
}

/** 256 random bits as hex: long enough for every shared secret we hold, and safe to paste. */
function newSharedSecret(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/**
 * The write-only credential form.
 *
 * ITS OWN COMPONENT, and that is a property rather than tidiness: the test and set
 * mutations live here, so closing the form unmounts them — which is what drops both the
 * verdict (it belonged to a candidate that no longer exists) and TanStack's reference to
 * the plaintext in `variables` (see `CREDENTIAL_MUTATION_GC_MS`). Held on the row, as
 * they were, a green "the vendor accepted this credential" survived Cancel and reappeared
 * above an empty box the next time the form was opened.
 */
function SecretForm({
  secret,
  onStored,
}: {
  secret: PlatformSecret;
  onStored: (row: PlatformSecret) => void;
}) {
  const [value, setValue] = useState("");
  // Nothing is replaced by a first key, so its reason is known and there is nothing to
  // confirm by typing: that is kept for a key calls are running on.
  const first = !secret.installed;
  const [reason, setReason] = useState(first ? "First set-up" : "");
  const [made, setMade] = useState<string | null>(null);
  const ours = secret.ours_also_goes;
  const [confirm, setConfirm] = useState("");
  const test = useTestSecret();
  const save = useSetSecret();
  // Inline, never toasted: a failure toast carries a retry that would hold the plaintext
  // key in its closure after this form has unmounted.
  const testFeedback = useActionFeedback(test, { errorDisplay: "inline" });
  const saveFeedback = useActionFeedback(save, { errorDisplay: "inline" });

  const word = secret.key.toUpperCase();
  const valid = useFormValidation();
  // The key and the reason are answered AT their controls now, so an operator who presses
  // Install with an empty box is told which box. The typed confirmation stays here: it is
  // a gate on the act, not an answer on the form.
  const ready = first || confirmationMatches(confirm, word, "exact");
  const whereFrom = ours ? "Paste the value, or make one." : "Paste the key from your vendor's dashboard.";

  return (
    <form
      className="mt-3 space-y-3 border-t border-line pt-3"
      noValidate
      onSubmit={valid.onSubmit(() => {
        if (!ready || save.isPending) return;
        save.mutate(
          { key: secret.key, value, reason: reason.trim() },
          {
            onSuccess: (row) => {
              // Cleared before the unmount rather than relying on it: this is the one
              // string on the screen worth being explicit about.
              setValue("");
              setReason("");
              setConfirm("");
              onStored(row);
            },
          },
        );
      })}
    >
      {save.error && (
        <WriteFailure
          error={save.error}
          actionLabel={secret.installed ? "Rotate" : "Install"}
        />
      )}
      {test.error && <ProblemNotice error={test.error} />}

      {/* THE TEST RESULT, before the key is stored. `TestOutcome` renders the four honest
          outcomes and keeps the "unconfirmed acceptance is not a green tick" guarantee: an
          acceptance by a probe that reports `verified: false` shows as "looks right"
          (neutral). Only a rejection means "find a different key". */}
      {test.data && (
        <TestOutcome
          outcome={test.data.outcome}
          detail={test.data.detail}
          verified={test.data.verified}
          lastFour={test.data.candidate_last_four}
        />
      )}

      <KeyField
        id={`secret-value-${secret.key}`}
        label={secret.installed ? "New key" : "Key"}
        required
        control={valid.track("value", whereFrom)}
        error={valid.message("value")}
        value={value}
        onChange={(next) => {
          setValue(next);
          setMade(null);
          // THE RESULT DIES WITH ITS CANDIDATE. A result is about the exact string that
          // was sent; one keystroke later it is about a string nobody checked, and a stale
          // result box beside a changed value is this panel's version of the lie §52 is
          // named for.
          test.reset();
        }}
        placeholder={whereFrom.replace(/\.$/, "")}
        hint={
          ours
            ? "Only its last four characters are shown after it is saved."
            : "Only its last four characters are shown after it is saved. Your vendor's dashboard keeps the rest."
        }
      />

      {ours && made === null && (
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          onClick={() => {
            const fresh = newSharedSecret();
            setValue(fresh);
            setMade(fresh);
            test.reset();
          }}
        >
          Make one
        </button>
      )}
      {ours && (
        <div className="space-y-2">
          {made !== null && <CopyButton variant="text" value={made} label="Copy new value" />}
          <p className="text-meta text-ink-muted">
            {made !== null && "Copy it before saving. "}
            {ours}
          </p>
        </div>
      )}

      <label className="block">
        <span className={FIELD_LABEL}>Reason</span>
        <input
          {...valid.field("reason", "Say why this key is being stored.")}
          required
          minLength={3}
          maxLength={500}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="e.g. 'rotating after the vendor's breach notice'"
          className={FIELD}
        />
        {valid.error("reason")}
      </label>

      {!first && (
        <TypedConfirmation
          match="exact"
          id={`secret-confirm-${secret.key}`}
          phrase={word}
          value={confirm}
          onChange={setConfirm}
        />
      )}

      {/* THE CONTROL THAT PREVENTS THE OUTAGE, said where the decision is made. A wrong key
          stored here is silent until a call drops, so the test is the thing that catches it
          at the screen. It does NOT block installing — "we couldn't reach the vendor" and
          "we can't test this one" are real answers you must be able to store past — so the
          nudge is a sentence, not a disabled button. */}
      {secret.testable && value.length > 0 && !test.data && !test.isPending && (
        <p className="flex items-start gap-1.5 text-meta text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          Not tested yet. A wrong key shows up only when a call drops.
        </p>
      )}
      {!secret.testable && !ours && (
        // Was a `title` on the button: invisible to a keyboard and to a screen reader,
        // which is where this panel's operators most need it.
        <p className="text-meta text-ink-muted">
          There is no automatic check for this vendor, so the test will say it wasn&apos;t
          checked rather than pass or fail. It is still safe to store — it just won&apos;t be
          verified until the platform first uses it.
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        {/* TEST FIRST, and it needs no typed confirmation: it stores nothing, and a
            confirmation on a check only teaches operators to type past them. */}
        {!ours && (
          <ActionButton
            variant="secondary-sm"
            disabled={value.length === 0}
            status={testFeedback.status}
            pendingLabel="Testing…"
            successLabel="Checked"
            onClick={() => testFeedback.run({ key: secret.key, value })}
          >
            <ShieldCheck aria-hidden className="h-3.5 w-3.5" />
            Test with the vendor
          </ActionButton>
        )}
        <ActionButton
          type="submit"
          variant="primary-sm"
          disabled={!ready}
          status={saveFeedback.status}
          pendingLabel="Storing…"
          successLabel="Stored"
        >
          <KeyRound aria-hidden className="h-3.5 w-3.5" />
          {secret.installed ? "Rotate" : "Install"}
        </ActionButton>
      </div>

      <p className="text-meta text-ink-muted">
        Saving sends a security alert.
      </p>
    </form>
  );
}

/**
 * Key management (§8 panel 4): which KEK is live, how many DEKs are wrapped under it,
 * and the rewrap action.
 *
 * THE NUMBER THAT MATTERS IS `pending`. While it is above zero, some stored credential
 * is still wrapped under a key other than the current one, and removing
 * `PLATFORM_KEK_RETIRED` from the environment would make those rows permanently
 * unreadable. So the panel says that in those words rather than showing a progress bar:
 * the operator's next action (clean up the environment, or run the rewrap again) depends
 * entirely on this one count.
 */
/**
 * The word an operator types to arm the rewrap.
 *
 * A constant rather than two string literals, because it was two: the input's placeholder
 * and the button's `disabled` compared against separate copies of `"REWRAP"`, and the
 * form's submit handler compared against neither. One name, one place to change.
 *
 * It is NOT `REWRAP_CONFIRMATION` — that is the `X-Confirm-Action` string the API checks
 * (`rewrap_platform_keks`), and conflating the word a person types with the header a
 * request carries is how a UI change quietly becomes an API change.
 */
const REWRAP_WORD = "REWRAP";

/**
 * Both stores the master key protects, as one figure: the platform's own vendor keys and
 * clients' saved integration credentials. The retired key is safe to remove only when
 * BOTH are moved, so the panel never shows the first alone. The `??` defaults cover an
 * API that predates the tenant half; they read as "nothing there", which is what such an
 * API would have meant.
 */
function kekTotals(kek: KekState) {
  const tenantTotal = kek.tenant_credentials ?? 0;
  const tenantPending = kek.tenant_credentials_pending ?? 0;
  return {
    total: kek.versions + tenantTotal,
    current: kek.current + (tenantTotal - tenantPending),
    pending: kek.pending + tenantPending,
    complete: kek.tenant_credentials_complete ?? true,
  };
}

function rewrapTotals(result: RewrapResult) {
  const unreadable = [...result.unreadable, ...(result.tenant_credentials_unreadable ?? [])];
  return {
    examined: result.examined + (result.tenant_credentials_examined ?? 0),
    rewrapped: result.rewrapped + (result.tenant_credentials_rewrapped ?? 0),
    unreadable,
    complete: result.tenant_credentials_complete ?? true,
  };
}

export function KeyManagementPanel({
  access,
}: {
  access: { allowed: boolean; reason: string | null };
}) {
  const query = useKekState();
  const rewrap = useRewrapKeks();
  const rewrapFeedback = useActionFeedback(rewrap, { errorDisplay: "inline" });
  const [confirm, setConfirm] = useState("");
  /** One rewrap in flight at a time — see the submit handler for why state cannot do it. */
  const firing = useRef(false);
  const kek: KekState | null = query.error ? null : (query.data ?? null);
  const totals = kek ? kekTotals(kek) : null;
  const relocked = rewrap.data ? rewrapTotals(rewrap.data) : null;

  // `/v1/ops/secrets/kek` carries `platform:secrets` like every other route on that
  // router, so the refusal reaches this panel through the same door as the credential
  // list — and here the generic notice would be actively wrong, because it says the
  // rewrap "is still offered ... it is the recovery action". Offering a recovery action
  // to a session the API will refuse is precisely the 403-shaped control this pass
  // removes.
  if (isForbidden(query.error)) {
    return (
      <WithheldPanel
        title="Key management"
        reason={
          forbiddenReason(query.error) ??
          "Your admin role cannot see key-management state."
        }
        subject="This panel would show which master key is active and how many stored keys are still locked with an older one."
      />
    );
  }

  return (
    <Section
      panel
      title="Key management"
      description="Which master key locks the stored keys, and how many still use an older one."
      info={
        <p>
          Each stored key is encrypted with its own key, and those keys are locked by this
          platform&apos;s master key — the one key that locks all the others. The master key
          lives on the server (as <MonoValue>PLATFORM_KEK</MonoValue>), never in the
          database. Re-locking updates every stored key to the current master key; your
          vendor keys are never unlocked or read to do it.
        </p>
      }
    >
      <div className="space-y-4">

        {query.error && <ProblemNotice error={query.error} onRetry={() => query.refetch()} />}
        {query.isLoading && <Skeleton rows={2} />}

        {/* THE REFUSAL. Without it a failed read left the two verdict boxes absent and the
            rewrap form sitting there alone, which reads as "nothing to report" — and the
            fact that went missing is `pending`, the one number that decides whether
            removing PLATFORM_KEK_RETIRED destroys data. */}
        {query.error !== null && !query.isLoading && (
          <NoticeBox
            tone="warn"
            title="We could not read the key-management state"
          >
            <p>
              Count unknown. Do not remove <MonoValue>PLATFORM_KEK_RETIRED</MonoValue> yet. The
              re-lock below still works.
            </p>
          </NoticeBox>
        )}

        {kek && totals && (
          <>
            <SettingRows className="border-y border-line">
              {/* A key ID (a short code identifying the key without revealing it), NOT a
                  counter (D-96). Shown as an ID, because "#1633907231" invites an operator
                  to read it as a version number and conclude a rotation went badly wrong. */}
              <SettingRow label="Active master key ID" value={<MonoValue className="[overflow-wrap:anywhere]">{kek.active_kek_id}</MonoValue>} />
              <SettingRow
                label="Locked with it"
                value={`${formatCount(totals.current)} of ${formatCount(totals.total)}`}
              />
              <SettingRow label="Previous master key set" value={kek.has_retired_kek ? "yes" : "no"} />
            </SettingRows>

            {!totals.complete ? (
              <NoticeBox
                tone="warn"
                title="We could not count every client's saved keys in time"
              >
                <p className="mt-1">
                  At least {formatCount(totals.pending)} stored keys still use a previous
                  master key.{" "}
                  <span className="font-semibold">
                    Do not remove the previous master key (
                    <MonoValue>PLATFORM_KEK_RETIRED</MonoValue>) from the server yet.
                  </span>{" "}
                  Run the re-lock below until every client is counted.
                </p>
              </NoticeBox>
            ) : totals.pending > 0 ? (
              <NoticeBox
                tone="warn"
                title={`${formatCount(totals.pending)} stored keys are still locked with a previous master key`}
              >
                <p className="mt-1">
                  <span className="font-semibold">
                    Do not remove the previous master key (
                    <MonoValue>PLATFORM_KEK_RETIRED</MonoValue>) from the server yet.
                  </span>{" "}
                  Removing it makes these keys unreadable. Run the re-lock below first.
                </p>
              </NoticeBox>
            ) : (
              <NoticeBox
                tone="ok"
                title="Every stored key is locked with the current master key"
              >
                <p className="mt-1">
                  The previous master key (<MonoValue>PLATFORM_KEK_RETIRED</MonoValue>) can be
                  removed at the next deploy.
                </p>
              </NoticeBox>
            )}
          </>
        )}

        {rewrap.error && <WriteFailure error={rewrap.error} actionLabel="Re-lock every key" />}
        {rewrap.data && relocked && (
          <NoticeBox
            tone={relocked.unreadable.length > 0 ? "stop" : "ok"}
            title={`${formatCount(relocked.rewrapped)} of ${formatCount(relocked.examined)} stored keys re-locked`}
          >
            {relocked.unreadable.length > 0 ? (
              <>
                <p className="mt-1 font-semibold">
                  {formatCount(relocked.unreadable.length)} could NOT be unlocked by any
                  master key the server has.
                </p>
                <p className="mt-1">
                  Find the master key they were locked with and set it as{" "}
                  <MonoValue>PLATFORM_KEK_RETIRED</MonoValue> before anything else, or they
                  are lost.
                </p>
                <ul className="mt-2 space-y-0.5 text-meta">
                  {relocked.unreadable.map((entry) => (
                    <li key={entry}>
                      <MonoValue>{entry}</MonoValue>
                    </li>
                  ))}
                </ul>
              </>
            ) : (
              <p className="mt-1">
                Every stored key the server can unlock is now locked with the master key
                whose ID is <MonoValue>{rewrap.data.active_kek_id}</MonoValue>. No vendor key
                was unlocked to do it.
              </p>
            )}
            {!relocked.complete && (
              <p className="mt-1 font-semibold">
                Not finished. Run it again until this line goes.
              </p>
            )}
          </NoticeBox>
        )}

        <form
          className="space-y-3"
          // No constraint attributes on this one — the only gate is the typed word, which
          // is not a rule about an answer — but `noValidate` all the same, so no later
          // edit can quietly hand this form back to the browser.
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            // THE DOUBLE-FIRE GUARD, and it is a REF rather than either the button's
            // `disabled` or the typed word. Enter inside the text input submits the form,
            // and neither of those closes the window between two fast submits: `isPending`
            // flips a microtask after `mutate`, and `setConfirm("")` does not change the
            // `confirm` this closure already captured — both handlers run against the
            // render that armed the first one. The first draft of this guard did exactly
            // that and fired twice; a ref is the only value that mutates in time.
            if (firing.current || !access.allowed || confirm !== REWRAP_WORD || rewrap.isPending)
              return;
            firing.current = true;
            setConfirm("");
            rewrap.mutate(undefined, {
              // Released on success AND on failure: a rewrap that 500s must be runnable
              // again, and a latch that only opened on success would need a page reload.
              onSettled: () => {
                firing.current = false;
              },
            });
          }}
        >
          {/* REWRAP is a local gate, NOT the API confirmation string
              (`rewrap_platform_keks`, in opsSecrets.ts). */}
          <TypedConfirmation
            match="exact"
            phrase={REWRAP_WORD}
            value={confirm}
            onChange={setConfirm}
            disabled={!access.allowed || rewrap.isPending}
            hint="Re-locks every stored key, including old versions. It never unlocks or reads a vendor key — it only changes which master key protects them."
          />
          {/* The typed word is cleared on submit, so it gates only an idle button: the
              pending, success and failure faces stay readable rather than greyed out. */}
          <ActionButton
            type="submit"
            variant="danger"
            title={access.reason ?? undefined}
            disabled={
              !access.allowed || (confirm !== REWRAP_WORD && rewrapFeedback.status === "idle")
            }
            status={rewrapFeedback.status}
            pendingLabel="Re-locking…"
            successLabel="Re-locked"
          >
            <RefreshCw aria-hidden className="h-4 w-4" />
            Re-lock every key
          </ActionButton>
          {!access.allowed && access.reason && (
            <p className="flex items-start gap-2 text-meta text-ink-muted">
              <Lock aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              {access.reason}
            </p>
          )}
        </form>
      </div>
    </Section>
  );
}
