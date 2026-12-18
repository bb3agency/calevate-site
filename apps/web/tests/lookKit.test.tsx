import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AgentMark, AgentName, AgentRoster } from "@/components/console/agentMark";
import { FoldPanel, FoldPanels } from "@/components/console/foldPanel";
import { PageTop, PageTopFrame } from "@/components/console/pageTop";
import { PageColumns } from "@/components/console/panel";
import { ResultChip } from "@/components/console/resultChip";
import { Section } from "@/components/console/section";
import { agentInitial, agentSlots, preferredAgentSlot } from "@/lib/agentColour";

const look = vi.hoisted(() => ({ now: "whyb" as "whyb" | undefined }));
vi.mock("@/lib/look", () => ({ useLook: () => look.now }));

afterEach(() => {
  cleanup();
  look.now = "whyb";
  window.localStorage.clear();
});

const id = (tail: number) => `0190a1b2-c3d4-7e5f-8a9b-1000${tail.toString(16).padStart(8, "0")}`;

describe("an agent's colour", () => {
  it("never changes when an agent is added, whatever order the server lists them in", () => {
    const before = agentSlots([id(3), id(11), id(19)]);
    const after = agentSlots([id(40), id(19), id(3), id(11)]);
    for (const [agent, slot] of before) expect(after.get(agent)).toBe(slot);
  });

  it("gives sixteen agents sixteen marks, solid ones first", () => {
    // Every id here asks for the same slot: the worst case.
    const ids = Array.from({ length: 16 }, (_, i) => id(i * 8));
    expect(new Set(ids.map(preferredAgentSlot)).size).toBe(1);
    const slots = [...agentSlots(ids).values()];
    expect(new Set(slots).size).toBe(16);
    expect(slots.slice(0, 8).every((slot) => slot < 8)).toBe(true);
  });

  it("takes whole letters in any script", () => {
    expect(agentInitial("asha")).toBe("A");
    expect(agentInitial("  ")).toBe("?");
    expect(agentInitial("కీర్తి")).toBe("కీ");
  });

  it("is grey while the roster loads or with no id, and the roster's slot once it has it", () => {
    const slot = () => document.querySelector("[data-agent-slot]")?.getAttribute("data-agent-slot");
    const { rerender } = render(<AgentRoster ids={undefined}><AgentMark id={id(8)} name="Asha" /></AgentRoster>);
    expect(slot()).toBe("none");
    rerender(<AgentRoster ids={[id(0), id(8)]}><AgentMark id={id(8)} name="Asha" /></AgentRoster>);
    expect(slot()).toBe("1");
    rerender(<AgentRoster ids={[id(0), id(8)]}><AgentMark id={null} name="Asha" /></AgentRoster>);
    expect(slot()).toBe("none");
    // A deleted agent on an old call keeps the slot its id asks for.
    rerender(<AgentRoster ids={[id(0)]}><AgentMark id={id(10)} name="Ravi" /></AgentRoster>);
    expect(slot()).toBe("2");
  });

  it("is decoration: only the name is read out", () => {
    const { container } = render(<AgentName id={id(1)} name="Asha" />);
    expect(container.querySelector("[aria-hidden]")?.textContent).toBe("A");
    expect(screen.getByText("Asha")).toBeTruthy();
  });
});

describe("Section panel", () => {
  const panels = () => document.querySelectorAll('[data-slot="panel"]').length;

  it("is one sheet, however deep the sections go", () => {
    render(<Section panel title="Calls"><Section panel headingLevel={3} title="Today">x</Section></Section>);
    expect(panels()).toBe(1);
    expect(screen.getByRole("heading", { level: 3, name: "Today" })).toBeTruthy();
  });

  it("does nothing on a route with the old look, so a shared piece is safe in campaigns", () => {
    look.now = undefined;
    const { container } = render(<Section panel title="Calls" className="mt-2">x</Section>);
    expect(panels()).toBe(0);
    expect(container.querySelector(".rounded-card")).toBeNull();
  });
});

describe("PageTop", () => {
  const top = <PageTop title="Asha" summary={<>Took <b>12 calls</b> today.</>} actions={<button type="button">Try it</button>} />;

  it("fills the shell's page top: one h1, its sentence and its action", () => {
    render(<PageTopFrame on title="Agents">{top}</PageTopFrame>);
    expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Asha"]);
    const header = document.querySelector('[data-slot="page-top"]')!;
    expect(header.textContent).toContain("Took 12 calls today.");
    expect(header.contains(screen.getByRole("button", { name: "Try it" }))).toBe(true);
  });

  it("leaves the menu's word when the screen has said nothing yet, and puts it back after", () => {
    const { rerender } = render(<PageTopFrame on title="Agents"><p>Loading</p></PageTopFrame>);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Agents");
    rerender(<PageTopFrame on title="Agents">{top}</PageTopFrame>);
    rerender(<PageTopFrame on title="Agents"><p>Refused</p></PageTopFrame>);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Agents");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("draws nothing inside a shell that keeps the old look", () => {
    const { container } = render(<PageTopFrame on={false} title="Campaigns">{top}</PageTopFrame>);
    expect(container.textContent).toBe("");
  });

  it("stands on its own outside a shell, and can be a client page's h2", () => {
    const { unmount } = render(top);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Asha");
    unmount();
    render(<PageTopFrame on level={2} title="Credits"><p /></PageTopFrame>);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Credits");
  });
});

it("keeps a page's columns in reading order, the side first only when asked", () => {
  const { container, rerender } = render(<PageColumns side={<p>side</p>}><p>main</p></PageColumns>);
  expect(container.textContent).toBe("mainside");
  rerender(<PageColumns sideFirst side={<p>side</p>}><p>main</p></PageColumns>);
  expect(container.textContent).toBe("sidemain");
});

it("says a result in words, with a tick only when it is finished for good", () => {
  const { container } = render(<><ResultChip family="won">Goal reached</ResultChip><ResultChip family="won" mark="done">Won</ResultChip></>);
  expect(screen.getByText("Goal reached")).toBeTruthy();
  expect(container.querySelectorAll("svg")).toHaveLength(1);
});

describe("FoldPanel", () => {
  it("opens when a link on the same page names it", async () => {
    render(<FoldPanel id="prices" title="Prices" defaultOpen={false}>Inside</FoldPanel>);
    expect(screen.getByRole("button", { name: "Prices" }).getAttribute("aria-expanded")).toBe("false");
    act(() => {
      window.location.hash = "#prices";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(screen.getByRole("button", { name: "Prices" }).getAttribute("aria-expanded")).toBe("true");
    window.location.hash = "";
  });


  it("folds without losing what was typed, and is remembered", () => {
    const page = <FoldPanels><FoldPanel title="Prices"><input aria-label="Price" /></FoldPanel></FoldPanels>;
    const { unmount } = render(page);
    fireEvent.change(screen.getByLabelText("Price"), { target: { value: "500" } });
    fireEvent.click(screen.getByRole("button", { name: "Prices" }));
    expect(screen.getByRole("button", { name: "Prices" }).getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect((screen.getByLabelText("Price") as HTMLInputElement).value).toBe("500");
    fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
    unmount();
    render(page);
    expect(screen.getByRole("button", { name: "Prices" }).getAttribute("aria-expanded")).toBe("false");
  });
});
