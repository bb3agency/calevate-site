import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import CallLinesPage from "@/app/admin/ops/call-lines/page";
import CallWordsPage from "@/app/admin/ops/call-words/page";
import { heardOn, smallPrice, waitingSummary, wordsToHear } from "@/app/admin/ops/how-agents-speak/describe";
import HowAgentsSpeakPage from "@/app/admin/ops/how-agents-speak/page";
import { ReviewScreen } from "@/app/admin/ops/how-agents-speak/review/ReviewScreen";
import SpokenStylePage from "@/app/admin/ops/spoken-style/page";
import { CALL_WORDS_PATH } from "@/lib/api/callWords";
import { speakingPath, type Review, type ReviewDecision } from "@/lib/api/speaking";
import { SPOKEN_STYLE_PATH } from "@/lib/api/spokenStyle";
import { VOICE_LINES_PATH } from "@/lib/api/voiceLines";

import { CALL_WORDS } from "./fixtures/callWords";
import { TELUGU_REVIEW } from "./fixtures/speaking";
import { STYLE_LIST, TELUGU_STYLE } from "./fixtures/spokenStyle";
import { VOICE_LINES } from "./fixtures/voiceLines";
import { problem, renderAdminPage, type RouteAnswer, type Routes } from "./harness";

/**
 * Ops > How agents speak (D-1137). What it must get right, worst failure first:
 *
 * 1. A decision is sent as it was pressed, one that cannot be saved is never lost, and the item
 *    being read is never swapped for another.
 * 2. Undo takes back the last answer and nothing else; a skipped item comes back at the end.
 * 3. Publishing carries the server's confirmation and says what it will change.
 * 4. The paid helps run only when pressed, and are not there without their key.
 * 5. Every old address lands on its part of the page, and every old list is on it.
 */

vi.mock("next/navigation", async (original) => ({
  ...(await original<typeof import("next/navigation")>()),
  redirect: (to: string) => {
    throw new Error(`REDIRECT ${to}`);
  },
}));

const SUPERADMIN: AdminMe = {
  user_id: "0192f0aa-7777-7000-8000-0000000000e1",
  realm: "admin",
  role: "superadmin",
  permissions: ["ops:manage", "admin:tenants"],
};
const OPERATOR: AdminMe = { ...SUPERADMIN, role: "operator", permissions: ["admin:tenants"] };

const REVIEW = `${speakingPath("te-IN")}/review`;
const STYLE = `${SPOKEN_STYLE_PATH}/te-IN`;

/** A server that keeps what is decided, as the real one does. */
function server(start: Review = TELUGU_REVIEW): { answer: RouteAnswer; review: () => Review } {
  let held = structuredClone(start);
  let revision = 0;
  const before = new Map<string, unknown[]>();
  return {
    review: () => held,
    answer: (call) => {
      const sent: ReviewDecision = JSON.parse(call.body ?? "{}");
      const item = held.items.find((i) => i.kind === sent.kind && i.key === sent.key);
      if (!item) throw new Error("no such item");
      const id = `${item.kind}:${item.key}`;
      if (sent.action === "undo") Object.assign(item, before.get(id)?.pop());
      else {
        before.set(id, [...(before.get(id) ?? []), { status: item.status, value: item.value }]);
        item.status = sent.action === "remove" ? "retired" : "approved";
        if (sent.action === "change") item.value = sent.value ?? null;
      }
      item.revision = ++revision;
      const left = held.items.filter((i) => i.status === "needs_review").length;
      held = { ...held, progress: { ...held.progress, left, kept: 8 - 2 - left } };
      return { item, progress: held.progress };
    },
  };
}

function routes(extra: Routes = {}): Routes {
  const kept = server();
  return {
    [ADMIN_ME_PATH]: SUPERADMIN,
    [SPOKEN_STYLE_PATH]: STYLE_LIST,
    [STYLE]: TELUGU_STYLE,
    [VOICE_LINES_PATH]: VOICE_LINES,
    [CALL_WORDS_PATH]: CALL_WORDS,
    [`GET ${REVIEW}`]: () => kept.review(),
    [`POST ${REVIEW}`]: kept.answer,
    [`POST ${STYLE}/publish`]: { ...TELUGU_STYLE, unpublished_changes: 0 },
    ...extra,
  };
}

const sent = (calls: { method: string; path: string; body: string | null }[]) =>
  calls.filter((c) => c.method === "POST" && c.path === REVIEW).map((c): ReviewDecision => JSON.parse(c.body ?? "{}"));
const press = (key: string) => fireEvent.keyDown(document.body, { key });
const title = () => screen.getByRole("heading", { level: 2 }).textContent;

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("How agents speak", () => {
  it("says how much of each language is checked, with one main button", async () => {
    renderAdminPage(<HowAgentsSpeakPage />, routes());
    const carryOn = await screen.findByRole("link", { name: "Carry on, 5 left in Telugu" });
    expect(carryOn.getAttribute("href")).toBe("/admin/ops/how-agents-speak/review/te-IN");
    expect(screen.getByText(/3 of 8 checked/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Publish Telugu" }).getAttribute("href")).toContain("publish=1");
    expect(screen.getByRole("link", { name: "Review Hindi" })).toBeTruthy();
  });

  it("holds every old list, folded, and reads the word lists only when they are opened", async () => {
    const { calls } = renderAdminPage(<HowAgentsSpeakPage />, routes());
    const fold = async (name: string) => {
      fireEvent.click(await screen.findByRole("button", { name }));
    };
    await fold("Words agents use");
    expect(await screen.findByText("ధన్యవాదాలు → thanks అండి", { exact: false })).toBeTruthy();
    await fold("Lines callers hear");
    expect(await screen.findByText("When something goes wrong on our own call service")).toBeTruthy();
    await fold("How it sounds");
    expect(await screen.findByText("Opening lines")).toBeTruthy();
    expect(calls.some((c) => c.path === CALL_WORDS_PATH)).toBe(false);
    await fold("Advanced: what the system listens for");
    expect(await screen.findByText("1 list needs your words")).toBeTruthy();
  });

  it("tells a session without ops:manage that it may not change the words", async () => {
    renderAdminPage(<HowAgentsSpeakPage />, routes({ [ADMIN_ME_PATH]: OPERATOR }));
    expect(await screen.findByText(/change how agents speak/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: /Review/ })).toBeNull();
  });

  it.each([
    [SpokenStylePage, "words"],
    [CallLinesPage, "lines"],
    [CallWordsPage, "listening"],
  ])("sends each old address to its part of the page", (Page, part) => {
    expect(() => Page()).toThrow(`REDIRECT /admin/ops/how-agents-speak#${part}`);
  });
});

describe("The language review", () => {
  it("goes through a language by keyboard: keep, skip, remove, undo", async () => {
    const { calls } = renderAdminPage(<ReviewScreen language="te-IN" />, routes());
    expect(await screen.findByText("price", { selector: "p" })).toBeTruthy();
    expect(screen.getByText("price", { selector: "mark" })).toBeTruthy();
    expect(screen.getByText("Agents said the old word on 14 calls and the new one on 1 call in the last 30 days.")).toBeTruthy();
    expect(screen.getByText("2 of 8 checked")).toBeTruthy();

    press("k");
    expect(title()).toBe("The call cannot go on");
    expect(screen.getByText("3 of 8 checked")).toBeTruthy();
    // A line always says something, so there is nothing to remove.
    expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
    press("r");
    expect(title()).toBe("The call cannot go on");
    press("s");
    press("s");
    press("r");
    await waitFor(() =>
      expect(sent(calls)).toEqual([
        { kind: "swap", key: "ధర", action: "keep" },
        { kind: "swap", key: "దయచేసి", action: "remove" },
      ]),
    );
    press("u");
    await waitFor(() => expect(sent(calls).at(-1)).toMatchObject({ key: "దయచేసి", action: "undo", revision: 2 }));
    expect(await screen.findByText("leave it out")).toBeTruthy();
    // The skip before it is next to be taken back, and sends nothing.
    press("u");
    expect(await screen.findByText("Please hold.")).toBeTruthy();
    expect(sent(calls)).toHaveLength(3);
  });

  it("brings skipped items back at the end, and remembers them", async () => {
    const first = renderAdminPage(<ReviewScreen language="te-IN" />, routes());
    await screen.findByText("price", { selector: "p" });
    fireEvent.click(screen.getByRole("button", { name: /^Skip/ }));
    first.unmount();
    renderAdminPage(<ReviewScreen language="te-IN" />, routes());
    await waitFor(() => expect(title()).toBe("The call cannot go on"));
    for (let n = 0; n < 5; n += 1) press("k");
    expect(await screen.findByText("price", { selector: "p" })).toBeTruthy();
    press("k");
    expect(await screen.findByText("All of Telugu is checked")).toBeTruthy();
  });

  it("changes the words in place, and stays on them when the server refuses", async () => {
    const kept = server();
    let refuse = true;
    const { calls } = renderAdminPage(
      <ReviewScreen language="te-IN" />,
      routes({
        [`POST ${REVIEW}`]: ((call) =>
          refuse
            ? problem(422, { title: "That line cannot be said", detail: "Write every word in Telugu letters.", retryable: false })
            : kept.answer(call)) as RouteAnswer,
      }),
    );
    await screen.findByText("price", { selector: "p" });
    press("c");
    const box = screen.getByRole("textbox", { name: "The words" });
    expect(document.activeElement).toBe(box);
    expect((box as HTMLTextAreaElement).value).toBe("price");
    fireEvent.change(box, { target: { value: "rate" } });
    // A letter typed into the words is a letter, not a key.
    fireEvent.keyDown(box, { key: "k" });
    expect(sent(calls)).toHaveLength(0);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByText("Write every word in Telugu letters.")).toBeTruthy();
    expect((screen.getByRole("textbox", { name: "The words" }) as HTMLTextAreaElement).value).toBe("rate");
    refuse = false;
    fireEvent.click(screen.getByRole("button", { name: /Save|Try again/ }));
    await waitFor(() => expect(title()).toBe("The call cannot go on"));
    expect(sent(calls).at(-1)).toEqual({
      kind: "swap",
      key: "ధర",
      action: "change",
      value: { formal: "ధర", spoken: "rate", in_prompt: true },
      revision: null,
    });
  });

  it("Escape leaves the words as they were, and unchanged words are simply kept", async () => {
    const { calls } = renderAdminPage(<ReviewScreen language="te-IN" />, routes());
    await screen.findByText("price", { selector: "p" });
    press("c");
    fireEvent.change(screen.getByRole("textbox", { name: "The words" }), { target: { value: "x" } });
    fireEvent.keyDown(screen.getByRole("textbox", { name: "The words" }), { key: "Escape" });
    expect(screen.getByText("price", { selector: "p" })).toBeTruthy();
    press("c");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent(calls)).toEqual([{ kind: "swap", key: "ధర", action: "keep" }]));
  });

  it("asks for a line nobody wrote instead of offering to keep it", async () => {
    renderAdminPage(<ReviewScreen language="te-IN" />, routes());
    await screen.findByText("price", { selector: "p" });
    press("s");
    press("s");
    expect(screen.getByText("Nobody has written this in Telugu, so callers hear it in English.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Write it/ }));
    expect((screen.getByRole("textbox", { name: "The words" }) as HTMLTextAreaElement).value).toBe("");
    expect(screen.getByRole("button", { name: "Save" }).hasAttribute("disabled")).toBe(true);
  });

  it("holds answers made offline, keeps the item being read, and saves them later", async () => {
    const kept = server();
    let online = false;
    const { calls } = renderAdminPage(
      <ReviewScreen language="te-IN" />,
      routes({
        [`POST ${REVIEW}`]: ((call) => {
          if (!online) throw new TypeError("Failed to fetch");
          return kept.answer(call);
        }) as RouteAnswer,
      }),
    );
    await screen.findByText("price", { selector: "p" });
    press("k");
    press("k");
    expect(await screen.findByText("2 answers are not saved")).toBeTruthy();
    expect(screen.getByText("Please hold.")).toBeTruthy();
    const leaving = new Event("beforeunload", { cancelable: true });
    act(() => void window.dispatchEvent(leaving));
    expect(leaving.defaultPrevented).toBe(true);
    online = true;
    fireEvent.click(screen.getByRole("button", { name: "Save now" }));
    await waitFor(() => expect(screen.queryByText(/not saved/)).toBeNull());
    expect(sent(calls).slice(-2).map((d) => d.key)).toEqual(["ధర", "trouble"]);
    expect(screen.getByText("Please hold.")).toBeTruthy();
  });

  it("shows an answer the server will never take again", async () => {
    renderAdminPage(
      <ReviewScreen language="te-IN" />,
      routes({ [`POST ${REVIEW}`]: problem(404, { title: "Not found", detail: "It is gone.", retryable: false }) }),
    );
    await screen.findByText("price", { selector: "p" });
    press("k");
    expect(await screen.findByText("It is gone.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show it again" }));
    expect(screen.getByText("price", { selector: "p" })).toBeTruthy();
  });

  it("publishes part-way, saying what changes and what does not, then carries on", async () => {
    const { calls } = renderAdminPage(<ReviewScreen language="te-IN" />, routes());
    await screen.findByText("price", { selector: "p" });
    expect(screen.queryByRole("button", { name: "Publish what is done" })).toBeNull();
    press("k");
    fireEvent.click(await screen.findByRole("button", { name: "Publish what is done" }));
    expect(screen.getByRole("heading", { name: "1 kept" })).toBeTruthy();
    expect(screen.getByText(/The 5 you have not checked stay as they are/)).toBeTruthy();
    expect((screen.getByLabelText(/^Checked by/) as HTMLInputElement).value).toBe("Sri");
    fireEvent.change(screen.getByLabelText(/^Checked by/), { target: { value: "Umesh" } });
    fireEvent.click(screen.getByRole("button", { name: "Publish to live agents" }));
    expect(await screen.findByText("Telugu is published")).toBeTruthy();
    const publish = calls.find((c) => c.path.endsWith("/publish"));
    expect(JSON.parse(publish?.body ?? "{}")).toEqual({ reviewer_name: "Umesh", note: null });
    const header = Object.entries(publish?.headers ?? {}).find(([name]) => name.toLowerCase() === "x-confirm-action");
    expect(header?.[1]).toBe("publish_spoken_style:te-IN");
    fireEvent.click(screen.getByRole("button", { name: "Carry on, 5 left" }));
    expect(title()).toBe("The call cannot go on");
  });

  it("opens on publishing when asked, with who published before", async () => {
    renderAdminPage(<ReviewScreen language="te-IN" startPublishing />, routes());
    expect(await screen.findByText("Nothing new to publish")).toBeTruthy();
    expect(screen.getByText("Published before (1)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Publish to live agents" })).toBeNull();
  });

  it("offers suggestions only when asked, and saves none by itself", async () => {
    const { calls } = renderAdminPage(
      <ReviewScreen language="te-IN" />,
      routes({ [`POST ${speakingPath("te-IN")}/suggest`]: { suggestions: ["rate"], cost_inr: "0.04" } }),
    );
    await screen.findByText("price", { selector: "p" });
    expect(screen.getByText(/Suggest: 5 paise/)).toBeTruthy();
    expect(calls.some((c) => c.path.endsWith("/suggest"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Suggest" }));
    fireEvent.click(await screen.findByRole("button", { name: "rate" }));
    expect((screen.getByRole("textbox", { name: "The words" }) as HTMLTextAreaElement).value).toBe("rate");
    expect(sent(calls)).toEqual([]);
  });

  it("plays a line once fetched, without paying for it again", async () => {
    const play = vi.fn(() => Promise.resolve());
    vi.stubGlobal(
      "Audio",
      class {
        src: string;
        constructor(src: string) {
          this.src = src;
        }
        play = play;
        pause = () => undefined;
        addEventListener = () => undefined;
      },
    );
    URL.createObjectURL = () => "blob:x";
    URL.revokeObjectURL = () => undefined;
    const { calls } = renderAdminPage(
      <ReviewScreen language="te-IN" />,
      routes({ [`POST ${speakingPath("te-IN")}/hear`]: { sound: true } }),
    );
    await screen.findByText("price", { selector: "p" });
    fireEvent.click(screen.getByRole("button", { name: "Hear it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    fireEvent.click(await screen.findByRole("button", { name: "Hear it" }));
    await waitFor(() => expect(play).toHaveBeenCalledTimes(2));
    const heard = calls.filter((c) => c.path.endsWith("/hear"));
    expect(heard).toHaveLength(1);
    // A swap is heard inside its sentence.
    expect(JSON.parse(heard[0].body ?? "{}").text).toBe(TELUGU_REVIEW.items[0].example);
  });

  it("has no helps without their keys, and says so when no call could be counted", async () => {
    const bare: Review = { ...TELUGU_REVIEW, hear: null, suggest: null, calls_read: 0 };
    renderAdminPage(<ReviewScreen language="te-IN" />, routes({ [`GET ${REVIEW}`]: bare }));
    await screen.findByText("price", { selector: "p" });
    expect(screen.queryByRole("button", { name: "Hear it" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Suggest" })).toBeNull();
    expect(screen.getByText(/There are no real calls yet/)).toBeTruthy();
  });

  it("leaves the keys alone while something is open over it", async () => {
    const { calls } = renderAdminPage(
      <>
        <div role="dialog" />
        <ReviewScreen language="te-IN" />
      </>,
      routes(),
    );
    await screen.findByText("price", { selector: "p" });
    press("k");
    expect(sent(calls)).toEqual([]);
    expect(within(document.body).getByText("2 of 8 checked")).toBeTruthy();
  });

  it("says prices, counts and sums in words a person uses", () => {
    expect([0.004, 0.01, 0.062].map(smallPrice)).toEqual(["under 1 paisa", "1 paisa", "7 paise"]);
    expect(waitingSummary({ kept: 42, changed: 11, removed: 3 })).toBe("42 kept, 11 changed, 3 removed");
    expect(waitingSummary({ kept: 0, changed: 0, removed: 0 })).toBe("");
    const [swap, line, , bracketed, rule, example] = TELUGU_REVIEW.items;
    expect(heardOn({ ...line, heard: { calls: 1, instead: 0 } }, 30)).toBe("Heard on 1 call in the last 30 days.");
    expect(heardOn(rule, 30)).toBeNull();
    expect(wordsToHear(example)).toBe("చెప్పండి.");
    expect(wordsToHear(bracketed)).toBeNull();
    expect(wordsToHear({ ...swap, example: null })).toBe("price");
  });
});
