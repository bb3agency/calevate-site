"use client";

/**
 * GIVE THIS CLIENT A PHONE NUMBER, from one of our own accounts (D-1097).
 *
 * Primary job: *pick a number and give it to this client.* Two ways to have one: a number our
 * account already holds and no client uses, or a new one bought now. The server says which
 * accounts there are, whether new numbers can be bought in each, and what stands between one
 * and a ringing phone; nothing here knows one platform from another.
 *
 * An account that calls do not run on yet is offered too: a client gets its number there before
 * the switch, and it starts ringing with it.
 *
 * A number given goes on the client's first inbound line, since only a line answers a number.
 */

import Link from "next/link";
import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { RadioGroup } from "@/components/arc/radio-group";
import { SearchField } from "@/components/arc/search-field";
import { ConfirmDialog } from "@/components/confirmDialog";
import { Drawer } from "@/components/console/drawer";
import { EmptyState } from "@/components/console/emptyState";
import { SegmentedControl } from "@/components/interior/segmented-control";
import {
  FIELD,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatPhone,
} from "@/components/ui";
import { useProvisionNumber, type ProvisionNumberBody } from "@/lib/api/admin";
import { codeOf } from "@/lib/authn/problems";
import {
  useBuyNumber,
  useHeldNumbers,
  useNumbersForSale,
  type NumberAccount,
} from "@/lib/api/numbers";
import { searchDigits } from "@/lib/api/ownNumbers";
import { carrierRent } from "@/lib/numberDisplay";
import { configHref } from "@/app/admin/ops/config/configSections";
import { resetIfSettled } from "@/app/admin/resetIfSettled";

import { firstPeriodPhrase } from "./firstPeriod";

type Direction = "inbound" | "outbound" | "both";

/**
 * The platforms the give-a-number route records a number on. A `Record` over the route's own
 * `provider` type, so a platform added to or dropped from that route breaks this line rather
 * than offering an account whose numbers the route refuses.
 */
const GIVES_ON: Record<ProvisionNumberBody["provider"], true> = { bolna: true, pipecat: true, plivo: true };
type GivingAccount = NumberAccount & { engine: ProvisionNumberBody["provider"] };

function givesOn(account: NumberAccount): account is GivingAccount {
  return Object.hasOwn(GIVES_ON, account.engine);
}
type Way = "held" | "new";

/** What the server's number search takes. */
const PATTERN_MAX = 8;

const DIRECTIONS: { value: Direction; label: string }[] = [
  { value: "both", label: "Incoming and outgoing calls" },
  { value: "inbound", label: "Incoming calls only" },
  { value: "outbound", label: "Outgoing calls only" },
];

export function AddNumberDrawer({
  tenantId,
  clientName,
  accounts,
  startOn,
  canWrite,
  onClose,
}: {
  tenantId: string;
  clientName: string;
  accounts: NumberAccount[];
  /** The account to open on (`?add=`), when the address names one. */
  startOn: string | null;
  canWrite: boolean;
  onClose: () => void;
}) {
  const giving = accounts.filter(givesOn);
  const places = giving.map((account) => ({
    value: account.engine as string,
    label: sentence(account.label),
  }));
  const asked = places.find((place) => place.value === startOn)?.value;
  const [picked, setPicked] = useState<string | null>(null);
  const place = picked ?? asked ?? places[0]?.value ?? "";
  const account = giving.find((one) => one.engine === place);

  return (
    <Drawer open onClose={onClose} title="Add a number" description={`For ${clientName}.`}>
      <div className="space-y-6">
        {places.length === 0 && (
          <NoticeBox tone="warn" title="No phone-number account is set up">
            Save the voice platform&apos;s key in{" "}
            <Link href={configHref("credentials")} className="underline underline-offset-4">
              Platform configuration
            </Link>{" "}
            first.
          </NoticeBox>
        )}
        {places.length > 1 && (
          <SegmentedControl label="Held by" options={places} value={place} onValueChange={setPicked} fill />
        )}
        {account && (
          <FromAccount
            key={account.engine}
            tenantId={tenantId}
            clientName={clientName}
            account={account}
            canWrite={canWrite}
            onDone={onClose}
          />
        )}
      </div>
    </Drawer>
  );
}

function sentence(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function FromAccount({
  tenantId,
  clientName,
  account,
  canWrite,
  onDone,
}: {
  tenantId: string;
  clientName: string;
  account: GivingAccount;
  canWrite: boolean;
  onDone: () => void;
}) {
  const [way, setWay] = useState<Way>("held");
  const [direction, setDirection] = useState<Direction>("both");
  return (
    <div className="space-y-6">
      <p className="text-meta text-ink-muted">
        An Indian number is rented in the client&apos;s own name.{" "}
        <Link
          href={`/admin/new-numbers?client=${tenantId}`}
          className="font-medium text-ink underline underline-offset-4"
        >
          See its documents
        </Link>
      </p>
      {!account.in_use && (
        <NoticeBox tone="neutral">
          Calls do not run here yet. The number starts ringing when you switch to it.
        </NoticeBox>
      )}
      {account.answering_blocked && (
        <NoticeBox tone="warn" title="Incoming calls are not ready">
          {account.answering_blocked}{" "}
          <Link href={configHref("voice-engine")} className="underline underline-offset-4">
            Open voice engine settings
          </Link>
        </NoticeBox>
      )}
      <label className="block">
        <span className={FIELD_LABEL}>Use it for</span>
        <select
          className={FIELD}
          value={direction}
          onChange={(event) => setDirection(event.target.value as Direction)}
        >
          {DIRECTIONS.map((one) => (
            <option key={one.value} value={one.value}>
              {one.label}
            </option>
          ))}
        </select>
      </label>
      {account.buying_blocked === null && (
        <SegmentedControl
          label="Which number"
          options={[
            { value: "held", label: "One we have" },
            { value: "new", label: "Buy a new one" },
          ]}
          value={way}
          onValueChange={(next) => setWay(next as Way)}
          fill
        />
      )}
      {way === "held" ? (
        <HeldNumbers
          tenantId={tenantId}
          clientName={clientName}
          account={account}
          direction={direction}
          canWrite={canWrite}
          onDone={onDone}
          onBuy={() => setWay("new")}
        />
      ) : (
        <NewNumber
          tenantId={tenantId}
          clientName={clientName}
          account={account}
          direction={direction}
          canWrite={canWrite}
          onDone={onDone}
        />
      )}
    </div>
  );
}

/** Who picks up, in one sentence, from what the server did. */
function answeredBy(line: string | null | undefined, direction: Direction): string {
  if (direction === "outbound") return "It makes calls only.";
  return line ? `${line} answers it.` : "No inbound line answers it yet.";
}

function rent(amount: string | null, rupees: string | null | undefined, account: NumberAccount): string | null {
  return amount === null ? null : `Costs us ${carrierRent(amount, account.rent_currency, rupees)} a month`;
}

function HeldNumbers({
  tenantId,
  clientName,
  account,
  direction,
  canWrite,
  onDone,
  onBuy,
}: {
  tenantId: string;
  clientName: string;
  account: GivingAccount;
  direction: Direction;
  canWrite: boolean;
  onDone: () => void;
  onBuy: () => void;
}) {
  const held = useHeldNumbers(account.engine, tenantId);
  const give = useProvisionNumber(tenantId);
  // The drawer closes on success, so what happened is said in a toast.
  const feedback = useActionFeedback(give, {
    errorDisplay: "inline",
    successToast: (data) => `${formatPhone(data.e164)} is ${clientName}'s`,
    successDescription: (data) => answeredBy(data.answered_by_line, direction),
  });
  const [chosen, setChosen] = useState<string | null>(null);

  if (held.error) return <ProblemNotice error={held.error} onRetry={() => void held.refetch()} />;
  if (!held.data) return <Skeleton rows={3} label="Reading the numbers we have" />;
  if (held.data.length === 0) {
    return (
      <EmptyState
        message="No spare number."
        hint={account.buying_blocked ?? "Every number in this account is with a client."}
        action={
          account.buying_blocked === null ? (
            <ActionButton variant="secondary-sm" onClick={onBuy}>
              Buy a new one
            </ActionButton>
          ) : undefined
        }
      />
    );
  }
  const picked = held.data.find((number) => number.e164 === chosen);
  return (
    <div className="space-y-4">
      <RadioGroup
        label="Number"
        options={held.data.map((number) => ({
          value: number.e164,
          label: <span className="tabular-nums">{formatPhone(number.e164)}</span>,
          hint: [
            number.moves ? `${clientName} has it now. Giving it here moves it` : null,
            number.series === "standard" ? null : `${number.series} series`,
            rent(number.monthly_rental_usd, number.monthly_rental_inr, account),
          ]
            .filter(Boolean)
            .join(" · "),
        }))}
        value={chosen}
        onChange={setChosen}
      />
      {give.error && <ProblemNotice error={give.error} />}
      <ActionButton
        status={feedback.status}
        pendingLabel="Adding…"
        successLabel="Added"
        className="max-sm:w-full max-sm:justify-center"
        disabled={!canWrite || picked === undefined}
        onClick={() =>
          picked &&
          give.mutate(
            { e164: picked.e164, series: picked.series, provider: account.engine, direction },
            { onSuccess: onDone },
          )
        }
      >
        {picked?.moves ? "Move it here" : `Give it to ${clientName}`}
      </ActionButton>
      {account.buying_blocked && (
        <p className="text-meta text-ink-muted">Need another? {account.buying_blocked}</p>
      )}
    </div>
  );
}

function NewNumber({
  tenantId,
  clientName,
  account,
  direction,
  canWrite,
  onDone,
}: {
  tenantId: string;
  clientName: string;
  account: GivingAccount;
  direction: Direction;
  canWrite: boolean;
  onDone: () => void;
}) {
  const [digits, setDigits] = useState("");
  const [asked, setAsked] = useState("");
  const offers = useNumbersForSale(account.engine, asked);
  const buy = useBuyNumber(tenantId);
  const feedback = useActionFeedback(buy, {
    errorDisplay: "inline",
    successToast: (data) => `${formatPhone(data.e164)} is ${clientName}'s`,
    successDescription: (data) =>
      `${answeredBy(data.answered_by_line, direction)} ${
        data.client_inr_per_month === null
          ? "They pay nothing until a number price is set."
          : firstPeriodPhrase(data.first_period, data.client_inr_per_month)
      }`,
  });
  const [chosen, setChosen] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const notAccepted = codeOf(buy.error) === "number_application_not_accepted";
  const picked = offers.data?.find((offer) => offer.e164 === chosen && offer.monthly_price_usd !== null);

  return (
    <div className="space-y-4">
      <SearchField
        label="Digits it starts with"
        inputMode="numeric"
        maxLength={PATTERN_MAX}
        placeholder="80"
        value={digits}
        onValueChange={(value) => setDigits(searchDigits(value))}
        onSearch={(value) => {
          setAsked(searchDigits(value));
          setChosen(null);
        }}
      />
      {offers.error ? (
        <ProblemNotice error={offers.error} onRetry={() => void offers.refetch()} />
      ) : !offers.data ? (
        <Skeleton rows={3} label="Finding numbers" />
      ) : offers.data.length === 0 ? (
        <EmptyState variant="filtered" message="No number matches. Try fewer digits." onClear={() => {
          setDigits("");
          setAsked("");
        }} />
      ) : (
        <RadioGroup
          label="Number"
          options={offers.data.map((offer) => ({
            value: offer.e164,
            label: <span className="tabular-nums">{formatPhone(offer.e164)}</span>,
            hint: [offer.locality ?? offer.region, rent(offer.monthly_price_usd, offer.monthly_price_inr, account) ?? "No price given, so it cannot be bought"]
              .filter(Boolean)
              .join(" · "),
            disabled: offer.monthly_price_usd === null,
          }))}
          value={chosen}
          onChange={setChosen}
        />
      )}
      <ActionButton
        className="max-sm:w-full max-sm:justify-center"
        disabled={!canWrite || picked === undefined}
        onClick={() => {
          resetIfSettled(buy);
          setConfirming(true);
        }}
      >
        Buy for {clientName}
      </ActionButton>
      {confirming && picked && (
        <ConfirmDialog
          title={`Buy ${formatPhone(picked.e164)}`}
          confirmLabel="Buy it"
          tone="primary"
          pendingLabel="Buying…"
          status={feedback.status}
          error={notAccepted ? null : buy.error}
          onCancel={() => {
            if (!buy.isPending) setConfirming(false);
          }}
          onConfirm={() =>
            buy.mutate(
              {
                e164: picked.e164,
                country: "IN",
                provider: picked.provider,
                monthly_price_usd: picked.monthly_price_usd ?? "",
                engine: account.engine,
                direction,
              },
              { onSuccess: onDone },
            )
          }
        >
          {notAccepted && (
            <div role="alert">
              <NoticeBox
                tone="warn"
                title="Its documents are not accepted yet"
                action={
                  <Link
                    href={`/admin/new-numbers?client=${tenantId}`}
                    className={SECONDARY_BUTTON_SM}
                  >
                    Open its documents
                  </Link>
                }
              >
                <p className="mt-1">A number is rented in the client&apos;s own name. Nothing was bought.</p>
              </NoticeBox>
            </div>
          )}
          <p>
            We pay {carrierRent(picked.monthly_price_usd ?? "", account.rent_currency, picked.monthly_price_inr)} now and every month until the number is given up.
            If it fails, check this client&apos;s numbers before you try again.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
