import type { InboundLine } from "@/lib/api/inboundLines";
import type { CopilotFact } from "@/lib/copilot/types";

/** `CopilotFact.value` holds 2,000 characters on the server (`copilot/schemas.py`). */
const TASK_SHOWN = 1_500;

const DRAFT_WORDS: Partial<Record<NonNullable<InboundLine["proposal"]>["status"], string>> = {
  drafting: "Pip is writing one now",
  ready: "one waits on this page for review",
};

/** What Pip is told of a line's or campaign's main task, script and waiting draft. */
export function jobFacts(job: Pick<InboundLine, "main_task" | "script" | "proposal">): CopilotFact[] {
  const task = job.main_task.trim();
  return [
    {
      key: "main_task",
      label: "Its main task, what its calls are for",
      value: task === "" ? "not written yet" : task.length > TASK_SHOWN ? `${task.slice(0, TASK_SHOWN)}…` : task,
    },
    { key: "script", label: "Its script", value: job.script ? "written" : "not written yet" },
    {
      key: "script_draft",
      label: "A new script draft",
      value: (job.proposal && DRAFT_WORDS[job.proposal.status]) ?? "none",
    },
  ];
}
