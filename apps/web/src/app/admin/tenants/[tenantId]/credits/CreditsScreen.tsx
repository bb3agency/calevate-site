"use client";

import { useState } from "react";

import { useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import {
  PRIMARY_BUTTON,
  ProblemNotice,
  SECONDARY_BUTTON,
  formatINRExact,
  Skeleton,
} from "@/components/ui";
import { Chooser, ChooserItem } from "@/components/console/chooser";
import { Drawer } from "@/components/console/drawer";
import { PageTop } from "@/components/console/pageTop";
import { InOrder, PageColumns, PageStack, Panel } from "@/components/console/panel";
import { useAdminAccess } from "@/app/admin/access";
import { resetIfSettled } from "@/app/admin/resetIfSettled";
import { minutesLine } from "@/components/admin/credit";
import { adminSession, useTenant } from "@/lib/api/admin";
import {
  useCredits,
  useRecordAdjustment,
  useRecordRestatement,
  useRecordTopUp,
  type Credits,
} from "@/lib/api/credits";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { ACT_TITLE, type Act } from "./acts";
import { CorrectionForm } from "./CorrectionForm";
import { GrantPanel } from "./GrantPanel";
import { OverrideForm } from "./OverrideForm";
import { PaidStatusPanel } from "./PaidStatusPanel";
import { RecordForm } from "./RecordForm";
import { RefundPanel } from "./RefundPanel";
import { RestatementForm } from "./RestatementForm";
import { TrialCallPanel, TrialPanel } from "./TrialPanel";
import { WalletHistory } from "./WalletHistory";
import { CorrectionCard, LedgerUnreadable, WalletSummary } from "./WalletSummary";

/**
 * CREDITS — keep this client's wallet right: see what is on it, record money that arrived,
 * and repair a wrong entry by appending one.
 *
 * The wallet and its history are the screen; every write opens in a drawer over it, one at
 * a time, so the ledger an operator is about to append to stays in view behind the form.
 * Each form keeps its double keying, its typed confirmation and its blast radius above its
 * button exactly as before — moving a control into a drawer changes where it is, never what
 * it asks of the person pressing it.
 *
 * THE WRITES ARE WITHHELD WHEN THE LEDGER CANNOT BE READ. A failed read must not render as
 * "nothing on this wallet" (also a REAL state, and the one an operator acts on by
 * crediting), and a write form over a ledger nobody can see removes the check that catches
 * a payment a colleague recorded ten minutes ago. So `unreadable` renders no write control.
 *
 * The three money mutations live HERE rather than inside their forms: a successful write
 * invalidates the read, and a mutation held in a form the re-read remounts would lose its
 * own receipt at the moment the write landed.
 */
export function CreditsScreen({ tenantId }: { tenantId: string }) {
  // The tenant layout has already resolved this read; a cache hit.
  const tenant = useTenant(tenantId).data;
  const ledger = useCredits(adminSession(), tenantId);
  const save = useRecordTopUp(adminSession(), tenantId);
  const correct = useRecordAdjustment(adminSession(), tenantId);
  const restate = useRecordRestatement(adminSession(), tenantId);
  // Each form shows the refusal under its own button, and its receipt beside it.
  const saveFeedback = useActionFeedback(save, { errorDisplay: "inline" });
  const correctFeedback = useActionFeedback(correct, { errorDisplay: "inline" });
  const restateFeedback = useActionFeedback(restate, { errorDisplay: "inline" });
  // All `admin:tenants`, each with its own sentence: a restriction note has to name the
  // control it sits under, or an operator cannot tell which button it is about.
  const write = useAdminAccess("admin:tenants", "record a payment on this client's wallet");
  const amend = useAdminAccess("admin:tenants", "correct an entry on this client's wallet");
  const uprate = useAdminAccess("admin:tenants", "restate a payment on this client's wallet");
  const reprice = useAdminAccess(
    "admin:tenants",
    "sell one of this client's lots at another pack's rates",
  );
  const [act, setAct] = useState<Act | null>(null);
  /** Opens a write. What the last one answered belongs to it, and would sit above an empty form. */
  const open = (next: Act) => {
    resetIfSettled(save);
    resetIfSettled(correct);
    resetIfSettled(restate);
    setAct(next);
  };

  const state = ledgerState(ledger, act !== null);

  /*
   * THE SCREEN, DECLARED TO THE ASSISTANT: who and what is on the wallet. The top-up form
   * pushes its own surface (with its money fields read-only) while its drawer is open; this
   * one is what is left when no write is open.
   */
  useCopilotSurface({
    route: "/admin/tenants/{id}/credits",
    title: "Credits",
    realm: "admin",
    fields: [],
    facts:
      state.status === "read"
        ? [
            { key: "client", label: "Client", value: tenant?.name ?? "not read yet" },
            { key: "balance_inr", label: "Calling credit on the ledger now (₹)", value: state.wallet.balance_inr },
            { key: "paid_inr", label: "Paid for, lifetime (₹)", value: state.wallet.paid_inr },
            { key: "granted_inr", label: "Given, lifetime (₹)", value: state.wallet.granted_inr },
            { key: "is_low", label: "Below the low-balance line", value: state.wallet.is_low ? "yes" : "no" },
          ]
        : [
            { key: "client", label: "Client", value: tenant?.name ?? "not read yet" },
            {
              key: "wallet",
              label: "The wallet",
              value: state.status === "unreadable" ? "could not be read" : "still loading",
            },
          ],
    apply: noFill,
  });

  // Tests render this page without the tenant layout; the layout owns the real guards.
  if (!tenant)
    return (
      <Panel>
        <Skeleton rows={6} />
      </Panel>
    );
  const clientName = tenant.name;

  const minutes = minutesLine(tenant);

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            {state.status === "read" ? (
              <>
                <b>{formatINRExact(state.wallet.balance_inr)}</b> on the wallet
                {minutes ? (
                  <>
                    , about <b>{minutes}</b>
                  </>
                ) : null}
                .{" "}
              </>
            ) : null}
            Every line is permanent: a mistake is fixed by adding an entry, never by changing one.
          </>
        }
        actions={
          state.status === "read" ? (
            <>
              <button type="button" className={SECONDARY_BUTTON} onClick={() => open({ kind: "choose" })}>
                Fix or adjust
              </button>
              <button type="button" className={PRIMARY_BUTTON} onClick={() => open({ kind: "record" })}>
                Record a payment
              </button>
            </>
          ) : undefined
        }
      />

      {ledger.error && (
        <Panel>
          <ProblemNotice error={ledger.error} onRetry={() => ledger.refetch()} />
        </Panel>
      )}

      {state.status === "loading" ? (
        <Panel>
          <Skeleton rows={6} />
        </Panel>
      ) : state.status === "unreadable" ? (
        <LedgerUnreadable />
      ) : (
        <>
          <PageColumns
            mixed
            side={
              <InOrder place={3}>
                <TrialPanel tenantId={tenantId} clientName={clientName} />
              </InOrder>
            }
          >
            <InOrder place={1}>
              <WalletSummary wallet={state.wallet} tenant={tenant} />
            </InOrder>
            <InOrder place={2}>
              <PaidStatusPanel tenantId={tenantId} clientName={clientName} />
            </InOrder>
            <InOrder place={4}>
              <TrialCallPanel tenantId={tenantId} clientName={clientName} />
            </InOrder>
          </PageColumns>
          {/* As broad as the page: seven columns, and a bank reference that must be read whole. */}
          <WalletHistory wallet={state.wallet} onAct={open} />

          <Drawer
            open={act !== null}
            onClose={() => setAct(null)}
            title={act ? ACT_TITLE[act.kind] : ""}
            description={clientName}
            width="lg"
          >
            {act && (
              <ActBody
                act={act}
                wallet={state.wallet}
                tenantId={tenantId}
                clientName={clientName}
                onAct={open}
                mutations={{ save, correct, restate }}
                statuses={{
                  save: saveFeedback.status,
                  correct: correctFeedback.status,
                  restate: restateFeedback.status,
                }}
                access={{ write, amend, uprate, reprice }}
              />
            )}
          </Drawer>
        </>
      )}

      {/* On every branch: it depends on no read, and the operator most likely to need it is
          the one who has just credited the wrong account and come back to a screen that
          will not load. */}
      <CorrectionCard />
    </PageStack>
  );
}

/**
 * The wallet as this screen may know it — three states, never a fourth. A balance of ₹0 and
 * a balance we could not read are OPPOSITE facts, and `Credits | undefined` collapses them.
 * Error FIRST: a refetch that fails leaves the previous `data` in place, and a stale balance
 * rendered as the current one is the same lie as an invented one. The exception is while a write
 * is open: taking it away would drop what was typed, and the receipt of a refund or a gift that
 * has just gone through, and the next thing done would be to send it again. The error shows above.
 */
type LedgerState =
  | { status: "loading" }
  | { status: "unreadable" }
  | { status: "read"; wallet: Credits };

function ledgerState(
  query: { data: Credits | undefined; isError: boolean },
  writing: boolean,
): LedgerState {
  if (query.isError && !(writing && query.data)) return { status: "unreadable" };
  if (!query.data) return { status: "loading" };
  return { status: "read", wallet: query.data };
}

type Access = ReturnType<typeof useAdminAccess>;

function ActBody({
  act,
  wallet,
  tenantId,
  clientName,
  onAct,
  mutations,
  statuses,
  access,
}: {
  act: Act;
  wallet: Credits;
  tenantId: string;
  clientName: string;
  onAct: (act: Act) => void;
  mutations: {
    save: ReturnType<typeof useRecordTopUp>;
    correct: ReturnType<typeof useRecordAdjustment>;
    restate: ReturnType<typeof useRecordRestatement>;
  };
  statuses: { save: FeedbackStatus; correct: FeedbackStatus; restate: FeedbackStatus };
  access: { write: Access; amend: Access; uprate: Access; reprice: Access };
}) {
  switch (act.kind) {
    case "choose":
      return <FixChooser wallet={wallet} onAct={onAct} />;
    case "record":
      return (
        <RecordForm
          clientName={clientName}
          wallet={wallet}
          save={mutations.save}
          status={statuses.save}
          write={access.write}
        />
      );
    case "correct":
      return (
        <CorrectionForm
          clientName={clientName}
          wallet={wallet}
          correct={mutations.correct}
          status={statuses.correct}
          write={access.amend}
          initialEntryId={act.entryId}
        />
      );
    case "restate":
      return (
        <RestatementForm
          clientName={clientName}
          wallet={wallet}
          restate={mutations.restate}
          status={statuses.restate}
          write={access.uprate}
          initialPaymentRef={act.paymentRef}
        />
      );
    case "refund":
      return (
        <RefundPanel
          clientName={clientName}
          wallet={wallet}
          tenantId={tenantId}
          session={adminSession()}
          initialPaymentRef={act.paymentRef}
        />
      );
    case "grant":
      return (
        <GrantPanel
          clientName={clientName}
          wallet={wallet}
          tenantId={tenantId}
          session={adminSession()}
        />
      );
    case "reprice":
      return (
        <OverrideForm
          lots={wallet.lots}
          packs={wallet.override_packs}
          tenantId={tenantId}
          write={access.reprice}
          clientName={clientName}
          initialLotId={act.lotId}
        />
      );
  }
}

/**
 * WHICH WRITE, by the mistake or the decision in front of the operator. Each opens the same
 * form a row's menu opens, without a row chosen. An act with nothing to act on still opens:
 * its form says why in its own words rather than leaving a dead button to guess at.
 */
function FixChooser({ wallet, onAct }: { wallet: Credits; onAct: (act: Act) => void }) {
  const choices: { act: Act; line: string }[] = [
    { act: { kind: "correct" }, line: "Too much was credited — the wrong client, or more than arrived." },
    { act: { kind: "restate" }, line: "Too little was credited against a bank transfer." },
    { act: { kind: "refund" }, line: "Send a captured payment back through the payment provider." },
    { act: { kind: "grant" }, line: "Credit with no payment behind it." },
    ...(wallet.lots.length > 0
      ? [{ act: { kind: "reprice" } as Act, line: "Make the minutes in one lot cheaper." }]
      : []),
  ];
  return (
    <Chooser label="What needs fixing">
      {choices.map(({ act, line }) => (
        <ChooserItem
          key={act.kind}
          title={ACT_TITLE[act.kind]}
          description={line}
          onSelect={() => onAct(act)}
        />
      ))}
    </Chooser>
  );
}
