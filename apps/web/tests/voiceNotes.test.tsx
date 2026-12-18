import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AgentVoiceNotes } from "@/app/c/[slug]/agents/panels/voiceNotes";

import { renderClientPage, stillLoading } from "./harness";

const PATH = "/v1/agents/a1/voice-notes";

describe("teaching an agent how to sound, with Enter", () => {
  it("sends a note once however often Enter is pressed, and not while a keyboard is picking a word", async () => {
    const { calls } = await renderClientPage(<AgentVoiceNotes agentId="a1" />, {
      [PATH]: { items: [], limit: 20 },
      [`POST ${PATH}`]: stillLoading(),
    });
    await screen.findByText("Nothing taught yet.");
    const box = screen.getByLabelText("Teach it how to sound");
    const sent = () => calls.filter((c) => c.method === "POST").length;
    fireEvent.change(box, { target: { value: "Speak slower." } });
    await act(async () => void fireEvent.keyDown(box, { key: "Enter", isComposing: true }));
    expect(sent()).toBe(0);
    await act(async () => void fireEvent.keyDown(box, { key: "Enter" }));
    await waitFor(() => expect(sent()).toBe(1));
    await act(async () => void fireEvent.keyDown(box, { key: "Enter" }));
    expect(sent()).toBe(1);
  });
});
