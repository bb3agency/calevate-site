import { describe, expect, it } from "vitest";

import { roomLabel } from "@/app/c/[slug]/agents/panels/openingLineFix";

/*
 * D-846: what an agent says first is the notices switched on and then its opening line, and
 * only so many characters can be said there. The script counts the line against the room the
 * server measured. A notice switch refused for want of room is `callNotices.test.tsx`'s.
 */

describe("the opening line's room (D-846)", () => {
  it("counts what is left, and how far over, the way the server counts", () => {
    expect(roomLabel("  Namaskaram  ", 12)).toEqual({ label: "2 characters left", over: false });
    expect(roomLabel("a".repeat(13), 12)).toEqual({ label: "1 character too long", over: true });
    // A code point is one character, as the server's len() counts it.
    expect(roomLabel("🙂", 1).over).toBe(false);
  });
});
