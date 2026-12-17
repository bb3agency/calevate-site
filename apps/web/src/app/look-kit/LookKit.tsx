"use client";

import { useState } from "react";

import { BarChart } from "@/components/arc/bar-chart";
import { ActionButton } from "@/components/arc/feedback";
import { ActionRow, ActionRows } from "@/components/console/actionRow";
import { AgentMark, AgentName, AgentRoster } from "@/components/console/agentMark";
import { DataTable } from "@/components/console/dataTable";
import { Drawer } from "@/components/console/drawer";
import { EmptyState } from "@/components/console/emptyState";
import { FoldPanel, FoldPanels } from "@/components/console/foldPanel";
import { Metric, MetricRow } from "@/components/console/metric";
import { PageTop } from "@/components/console/pageTop";
import { PageColumns, PageStack, PanelSections } from "@/components/console/panel";
import { ResultChip } from "@/components/console/resultChip";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { LookMarker } from "@/components/lookMarker";
import { Card, Disclosure, FIELD, FIELD_LABEL, FilterChip, NoticeBox, PRIMARY_BUTTON, SECONDARY_BUTTON, SECONDARY_BUTTON_SM } from "@/components/ui";
import { founderLine } from "@/lib/founderLines";
import { RESULT_FILL } from "@/lib/resultTone";

// Made-up people and calls. Nine agents, so the outline marks show as well as the solid ones.
const AGENTS = ["Asha", "Ravi", "Lakshmi", "Keerthi", "Imran", "Divya", "Suresh", "Meena", "Arjun"].map((name, i) => ({
  id: `0190a1b2-c3d4-7e5f-8a9b-1000000000${String(i + 10)}`,
  name,
}));

const CALLS = [
  { id: "1", who: "Anjali Rao", agent: AGENTS[0], family: "won", words: "Site visit booked", at: "12:42" },
  { id: "2", who: "Ravi Teja", agent: AGENTS[0], family: "interested", words: "Interested", at: "12:31" },
  { id: "3", who: "Suresh Kumar", agent: AGENTS[1], family: "callback", words: "Call-back booked", at: "12:18" },
  { id: "4", who: "+91 98480 22338", agent: AGENTS[2], family: "lost", words: "Did not connect", at: "11:20" },
  { id: "5", who: "Sri Lakshmi Multispeciality Dental Clinic, Vijayawada", agent: AGENTS[3], family: "other", words: "Answered", at: "11:04" },
] as const;

const DAYS = ["Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon"];

export function LookKit() {
  const [chip, setChip] = useState("All");
  const [drawer, setDrawer] = useState(false);
  return (
    <AgentRoster ids={AGENTS.map((agent) => agent.id)}>
      <LookMarker />
      <main className="min-h-dvh bg-(--page) px-4 py-6 lg:px-8">
        <div className="mx-auto max-w-[1180px]">
          <PageTop
            title="Dashboard"
            status={<StatusPill tone="ok">Live</StatusPill>}
            summary={
              <>
                Your agents handled <b>38 calls</b> today and booked <b>9 appointments</b>. Two calls are on now.
              </>
            }
            actions={
              <>
                <button type="button" className={SECONDARY_BUTTON} onClick={() => setDrawer(true)}>
                  Open a drawer
                </button>
                <button type="button" className={PRIMARY_BUTTON}>
                  New agent
                </button>
              </>
            }
          />
          <PageStack>
          <PageColumns
            side={
              <>
                <Section panel title="Needs you" action={<button type="button" className={TEXT_ACTION}>View all</button>}>
                  <ActionRows label="Needs you">
                    <ActionRow lead={<ResultChip family="lost">Missed</ResultChip>} title="Priya" detail="No one answered at 11:20" action={<button type="button" className={SECONDARY_BUTTON_SM}>Call</button>} />
                    <ActionRow lead={<ResultChip family="callback">Call back</ResultChip>} title="Suresh Kumar" detail="Due in 25 minutes" action={<button type="button" className={SECONDARY_BUTTON_SM}>Open</button>} />
                    <ActionRow lead={<ResultChip family="interested">Question</ResultChip>} title={founderLine("marketing.feature_mockups.1")} detail="Asked 4 times, no answer yet" action={<button type="button" className={SECONDARY_BUTTON_SM}>Answer</button>} />
                  </ActionRows>
                </Section>
                <Section panel title="Agents now">
                  <ActionRows label="Agents now">
                    {AGENTS.slice(0, 3).map((agent, i) => (
                      <ActionRow
                        key={agent.id}
                        lead={<AgentMark {...agent} size="lg" />}
                        title={agent.name}
                        detail={["Front desk", "Payment reminders", "Follow-ups"][i]}
                        action={<StatusPill tone={i === 2 ? "neutral" : "ok"}>{["On 2 calls", "Ready", "Paused"][i]}</StatusPill>}
                      />
                    ))}
                  </ActionRows>
                </Section>
              </>
            }
          >
            <Section panel title="Calls this week">
              <BarChart
                title="Calls by result"
                hideTitle
                stacked
                maxBarWidth={64}
                categories={DAYS}
                series={[
                  { label: "Booked", values: [5, 7, 6, 8, 9, 6, 9], color: RESULT_FILL.won },
                  { label: "Interested", values: [8, 6, 9, 10, 8, 7, 11], color: RESULT_FILL.interested },
                  { label: "Call back", values: [4, 5, 3, 6, 4, 3, 5], color: RESULT_FILL.callback },
                  { label: "Others", values: [9, 8, 7, 9, 10, 6, 13], color: RESULT_FILL.other },
                ]}
              />
            </Section>
            <Section panel title="Latest calls">
              <DataTable
                label="Latest calls"
                rows={[...CALLS]}
                getRowId={(call) => call.id}
                columns={[
                  { id: "who", header: "Caller", width: "grow", cell: (call) => <span className="font-semibold">{call.who}</span>, sort: { value: (call) => call.who } },
                  { id: "agent", header: "Agent", cell: (call) => <AgentName {...call.agent} /> },
                  { id: "result", header: "Result", cell: (call) => <ResultChip family={call.family}>{call.words}</ResultChip> },
                  { id: "at", header: "Time", width: "fit", align: "right", cell: (call) => <span className="tabular-nums text-ink-muted">{call.at}</span> },
                ]}
              />
            </Section>
            <Section panel title="Figures">
              <MetricRow className="border-b-0 pb-0">
                <Metric label="Calls" value="38" delta={{ text: "+12%", direction: "up", good: true }} />
                <Metric label="Answered" value="86%" hint="33 of 38" />
                <Metric label="Minutes" value="142" />
                <Metric label="Spent" value="₹1,250.00" status={{ tone: "warn", label: "Running low" }} />
              </MetricRow>
            </Section>
          </PageColumns>

            <NoticeBox tone="warn" title="Two agents have no phone number" action={<button type="button" className={TEXT_ACTION}>Choose a number</button>}>
              Callers cannot reach them yet.
            </NoticeBox>
            <div className="flex flex-wrap gap-2">
              {["All", "Booked", "Interested", "Missed"].map((label) => (
                <FilterChip key={label} label={label} active={chip === label} onClick={() => setChip(label)} />
              ))}
            </div>
            <Section panel title="Every chip and mark">
              <div className="space-y-4">
                <div className="flex flex-wrap gap-2">
                  <ResultChip family="other" mark="hollow">New</ResultChip>
                  <ResultChip family="other">Contacted</ResultChip>
                  <ResultChip family="interested">Interested</ResultChip>
                  <ResultChip family="won">Goal reached</ResultChip>
                  <ResultChip family="won" mark="done">Won</ResultChip>
                  <ResultChip family="lost">Lost</ResultChip>
                </div>
                <div className="flex flex-wrap gap-2">
                  {(["ok", "info", "warn", "stop", "neutral"] as const).map((tone) => (
                    <StatusPill key={tone} tone={tone}>{{ ok: "Live", info: "In review", warn: "Not live yet", stop: "Stopped", neutral: "Paused" }[tone]}</StatusPill>
                  ))}
                </div>
                <div className="flex flex-wrap gap-x-5 gap-y-3">
                  {AGENTS.map((agent) => <AgentName key={agent.id} {...agent} size="md" />)}
                </div>
                <div className="flex flex-wrap items-end gap-3">
                  <label className="w-64 max-w-full">
                    <span className={FIELD_LABEL}>Business name</span>
                    <input className={FIELD} defaultValue="Sri Clinic" />
                  </label>
                  <ActionButton variant="secondary" status="idle">Secondary</ActionButton>
                  <button type="button" className={PRIMARY_BUTTON} disabled>Not yet</button>
                </div>
              </div>
            </Section>
            <FoldPanels header={<h2 className="text-heading text-ink">Panels that fold</h2>}>
              <FoldPanel title="Prices" aside="12 answers" hint="What your agent says when asked.">
                <p className="text-body text-ink-muted">A consultation is ₹500.</p>
              </FoldPanel>
              <FoldPanel title="Documents" aside="3 files" defaultOpen={false}>
                <p className="text-body text-ink-muted">Nothing here.</p>
              </FoldPanel>
            </FoldPanels>
            <DataTable
              label="A table on the canvas"
              rows={CALLS.slice(0, 2)}
              getRowId={(call) => call.id}
              columns={[
                { id: "who", header: "Caller", width: "grow", cell: (call) => call.who },
                { id: "at", header: "Time", width: "fit", align: "right", cell: (call) => call.at },
              ]}
            />
            <EmptyState message="No calls yet." hint="They show here as your agent takes them." />
            <Section panel title="Call-backs">
              <EmptyState message="No call-backs booked." />
            </Section>
            <Section panel title="Several blocks, one panel">
              <PanelSections>
                <Section panel headingLevel={3} title="Opening hours" description="When your agent may promise a visit.">
                  <p className="text-body text-ink">Mon to Sat, 9 am to 6 pm</p>
                </Section>
                <Section panel headingLevel={3} title="Holidays" action={<button type="button" className={TEXT_ACTION}>Add</button>}>
                  <p className="text-body text-ink">None this month</p>
                </Section>
              </PanelSections>
            </Section>
            <Card title="An older card">
              <p className="text-body text-ink">It measures as a panel does.</p>
            </Card>
            <Disclosure title="A panel of its own that opens" subtitle="Closed until asked">
              <p className="text-body text-ink">Its words.</p>
            </Disclosure>
          </PageStack>
        </div>
      </main>
      <Drawer open={drawer} onClose={() => setDrawer(false)} title="A drawer wears the page's look">
        <p className="text-body text-ink-muted">It is drawn outside the page.</p>
        <ResultChip family="won" className="mt-3">Goal reached</ResultChip>
        <DataTable
          className="mt-4"
          label="A table in a drawer"
          rows={CALLS.slice(0, 3)}
          getRowId={(call) => call.id}
          columns={[
            { id: "who", header: "Caller", width: "grow", cell: (call) => call.who },
            { id: "at", header: "Time", width: "fit", align: "right", cell: (call) => call.at },
          ]}
        />
      </Drawer>
    </AgentRoster>
  );
}
