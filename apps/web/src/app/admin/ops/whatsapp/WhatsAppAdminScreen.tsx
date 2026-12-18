"use client";

/**
 * Clients' WhatsApp, for the operator (D-784): whether WHYB Voice's Meta app is set up, how
 * many new clients Meta's weekly limit has left, when Meta last delivered a webhook, and
 * each client's numbers with their templates.
 *
 * The weekly limit is Meta's: 10 new business customers in a rolling 7 days until business
 * verification, app review and access verification are done, then 200
 * (embedded-signup/overview.md, read 15 Oct 2026). The count is ours (successful connects in
 * the audit log); WhatsApp Manager > Partner overview shows Meta's own.
 */

import { ChecklistRows, type ChecklistRow } from "@/components/console/checklist";
import { DataTable, type DataColumn } from "@/components/console/dataTable";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, Panel } from "@/components/console/panel";
import { CopyButton } from "@/components/interior/copy-button";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { ProgressBar } from "@/components/interior/progress-bar";
import { ProblemNotice, RestrictionNote, Skeleton, formatIST, formatISTDate } from "@/components/ui";
import { identityAnswerPending, useAdminAccess, useAdminMe } from "@/app/admin/access";
import { limitLabel, qualityLabel, useAdminWhatsApp, type AdminWhatsApp } from "@/lib/api/whatsapp";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { API_BASE } from "@/lib/api/client";

/** A webhook silence longer than this, with clients connected, is worth a look. */
const QUIET_HOURS = 24;

function hoursSince(at: string | null | undefined): number | null {
  if (!at) return null;
  return (Date.now() - new Date(at).getTime()) / 3_600_000;
}

/** Days before Meta stops serving the pinned Graph version when the row asks for a move. */
const VERSION_WARNING_DAYS = 180;

function versionEnding(expires: string): boolean {
  const left = (new Date(expires).getTime() - Date.now()) / 86_400_000;
  return Number.isFinite(left) && left < VERSION_WARNING_DAYS;
}

function setupRows(data: AdminWhatsApp): ChecklistRow[] {
  return [
    {
      id: "app",
      label: "Meta app ID and Embedded Signup configuration",
      status: data.configured ? "done" : "not_started",
      statusText: data.configured ? "Saved" : "Not saved",
      info: "Ops > Config > Integrations > Clients' WhatsApp. Steps 1 and 3 of runbooks/whatsapp-tech-provider.md.",
    },
    {
      id: "secret",
      label: "Meta app secret",
      status: data.app_secret_set ? "done" : "not_started",
      statusText: data.app_secret_set ? "Saved" : "Not saved",
      info: "Platform configuration > Credentials and keys. Signs every webhook and exchanges each client's signup code.",
    },
    {
      id: "token",
      label: "Webhook verify token",
      status: data.verify_token_set ? "done" : "not_started",
      statusText: data.verify_token_set ? "Saved" : "Not saved",
      info: `Platform configuration > Credentials and keys, then the same string in Meta with the callback URL ${API_BASE}${data.callback_path}.`,
    },
    {
      id: "graph",
      label: `Meta Graph API ${data.graph_version}`,
      status: versionEnding(data.graph_version_expires) ? "waiting" : "done",
      statusText: `Served until ${formatISTDate(data.graph_version_expires) ?? data.graph_version_expires}`,
      info: "Every WhatsApp call uses this version. Move to a newer one, with its tests, well before this date.",
    },
    {
      id: "coexistence",
      label: "Coexistence for WhatsApp Business app users",
      status: data.coexistence ? "done" : "waiting",
      statusText: data.coexistence ? "On" : "Off until Meta confirms India",
      info: "Off until Meta confirms coexistence is available for Indian numbers and app-sent messages can be shown.",
    },
  ];
}

export function WhatsAppAdminScreen() {
  const access = useAdminAccess("admin:tenants", "read clients' WhatsApp");
  // Gated on the permission: the read carries the same one, so a refused admin would get a
  // refusal box (and a pointless request) under the restriction that already says why.
  const identityLoading = identityAnswerPending(useAdminMe());
  const report = useAdminWhatsApp(!identityLoading && !access.refused);
  const data = report.data;
  const accounts = data?.clients.flatMap((c) => c.accounts) ?? [];
  const quietFor = hoursSince(data?.last_event_at);
  const connected = accounts.filter((a) => a.status === "connected").length;

  useCopilotSurface({
    route: "/admin/ops/whatsapp",
    title: "Clients' WhatsApp",
    realm: "admin",
    fields: [],
    // Nothing here is editable: the screen reads.
    apply: () => undefined,
    facts: data
      ? [
          { key: "week", label: "New connections in the last 7 days", value: `${data.week_count} of ${data.weekly_limit}` },
          { key: "configured", label: "Meta app configured", value: data.configured ? "yes" : "no" },
          { key: "clients", label: "Clients with WhatsApp", value: String(data.clients.length) },
          { key: "connected", label: "Numbers connected", value: String(connected) },
          { key: "last_event", label: "Last heard from Meta", value: data.last_event_at ? formatIST(data.last_event_at) : "never" },
        ]
      : [],
  });

  const rows: AccountRow[] = data?.clients.flatMap((client) => client.accounts.map((account) => ({ client: client.name, account }))) ?? [];
  // This deployment's own API host, as on Payments: a written-in production address is wrong anywhere else.
  const callback = data ? `${API_BASE}${data.callback_path}` : "";

  return (
    <PageStack>
      <PageTop
        summaryPending={!access.refused && report.isPending}
        summary={
          <>
            {data ? (
              <>
                <b>
                  {connected} {connected === 1 ? "number" : "numbers"} connected.
                </b>{" "}
                {data.week_count} of {data.weekly_limit} new clients used this week.{" "}
              </>
            ) : null}
            Each client&apos;s own WhatsApp, connected through Meta with WHYB Voice as the Tech Provider.
          </>
        }
      />
      <RestrictionNote reason={access.refused ? access.reason : null} />
      {access.refused ? null : report.isPending ? (
        <Panel>
          <Skeleton rows={6} />
        </Panel>
      ) : report.isError ? (
        <Panel>
          <ProblemNotice error={report.error} what="Clients' WhatsApp could not be read." onRetry={() => void report.refetch()} />
        </Panel>
      ) : data ? (
        <>
          {/* Full width: six columns squeezed beside the set-up panel scrolled sideways. */}
          <Section panel title="Clients" description="Every client with a WhatsApp number connected through Meta.">
            {rows.length === 0 ? (
              <p className="text-body text-ink-muted">No client has connected WhatsApp through Meta yet.</p>
            ) : (
              <DataTable
                label="Clients' WhatsApp numbers"
                rows={rows}
                getRowId={(row) => row.account.id}
                columns={COLUMNS}
              />
            )}
          </Section>
          <PageColumns
            side={
              <>
                <Panel>
                  <ChecklistRows heading="WHYB Voice's Meta set-up" headingLevel={2} rows={setupRows(data)} />
                </Panel>

                <Section
                  panel
                  title="Webhooks"
                  description="Meta tells us about template reviews, account problems and failed messages."
                >
                  <div className="space-y-2">
                    <StatusPill
                      tone={
                        data.last_event_at === null
                          ? connected > 0
                            ? "warn"
                            : "neutral"
                          : quietFor !== null && quietFor > QUIET_HOURS && connected > 0
                            ? "warn"
                            : "ok"
                      }
                    >
                      {data.last_event_at === null ? "Nothing received yet" : `Last heard ${formatIST(data.last_event_at)}`}
                    </StatusPill>
                    <div className="flex items-start gap-2">
                      <span className="min-w-0 flex-1 text-meta text-ink-muted [overflow-wrap:anywhere]">
                        Callback {callback}
                      </span>
                      <CopyButton value={callback} label="Copy callback URL" />
                    </div>
                  </div>
                </Section>
              </>
            }
          >
            <Section
              panel
              title="New clients this week"
              description="Meta's limit on new businesses in any 7 days."
            >
              {/* The bar's own label is cut to one line; here it has room to wrap whole. */}
            <div className="space-y-2 [&_.truncate]:whitespace-normal">
                <ProgressBar
                  value={data.week_count}
                  max={data.weekly_limit}
                  label="New WhatsApp connections in the last 7 days"
                  completeLabel="Limit reached"
                />
                <p className="text-body text-ink">
                  <span className="text-figure tabular-nums">{data.week_count}</span>
                  <span className="text-ink-muted"> of {data.weekly_limit} used</span>
                </p>
                <p className="text-meta text-ink-muted">
                  {data.weekly_limit <= 10
                    ? "Rises to 200 after Meta's verifications and app review."
                    : "Meta's raised limit is in use."}
                </p>
              </div>
            </Section>

          </PageColumns>
        </>
      ) : null}
    </PageStack>
  );
}

type AccountRow = { client: string; account: AdminWhatsApp["clients"][number]["accounts"][number] };

const COLUMNS: DataColumn<AccountRow>[] = [
  {
    id: "client",
    header: "Client",
    width: "grow",
    cell: ({ client, account: a }) => (
      <div className="min-w-0">
        {/* One fact per line: joined with a separator, the narrow column wrapped right
            after it. */}
        <p className="font-semibold text-ink [overflow-wrap:anywhere]">{client}</p>
        <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">{a.verified_name ?? "name pending"}</p>
        <p className="text-meta text-ink-muted tabular-nums">{a.display_phone_number ?? "number pending"}</p>
        {(a.setup_error || a.account_alert || a.last_send_error) && (
          <p className="mt-0.5 text-meta text-ink">
            {[
              a.setup_error && `Set-up: ${a.setup_error}`,
              a.account_alert && `Meta: ${a.account_alert}`,
              a.last_send_error && `Last failed send: ${a.last_send_error}`,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        )}
      </div>
    ),
  },
  {
    id: "quality",
    header: "Quality",
    width: "fit",
    cell: ({ account: a }) => {
      const quality = qualityLabel(a.quality_rating);
      return quality ? <StatusPill tone={quality.tone}>{quality.text}</StatusPill> : (a.quality_rating ?? "Not rated yet");
    },
  },
  {
    id: "limit",
    header: "Daily limit",
    width: "fit",
    // A tier Meta adds that `limitLabel` cannot read is shown as Meta sent it, not hidden.
    cell: ({ account: a }) => limitLabel(a.messaging_limit) ?? a.messaging_limit ?? "Not set by Meta yet",
  },
  {
    id: "key",
    header: "Meta key",
    width: "fit",
    cell: ({ account: a }) =>
      a.token_state === "invalid" ? (
        <StatusPill tone="stop">Reconnect needed</StatusPill>
      ) : a.token_state === "expiring" ? (
        <StatusPill tone="warn">{`Ends ${formatISTDate(a.token_expires_at) ?? "soon"}`}</StatusPill>
      ) : a.token_expires_at ? (
        `Until ${formatISTDate(a.token_expires_at)}`
      ) : (
        "No end date from Meta"
      ),
  },
  {
    id: "templates",
    header: "Templates",
    width: "fit",
    cell: ({ account: a }) =>
      `${a.templates_approved} approved, ${a.templates_pending} waiting, ${a.templates_rejected} refused`,
  },
  {
    id: "status",
    header: "Status",
    width: "fit",
    cell: ({ account: a }) => (
      <StatusPill tone={a.status === "connected" ? "ok" : a.status === "needs_attention" ? "warn" : "neutral"}>
        {a.status === "connected"
          ? "Connected"
          : a.status === "needs_attention"
            ? "Needs attention"
            : a.status === "connecting"
              ? "Setting up"
              : "Disconnected"}
      </StatusPill>
    ),
  },
];
