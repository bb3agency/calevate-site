import { render, screen } from "@testing-library/react";
import { beforeAll, expect, it, vi } from "vitest";

// `SIGNUP_OPEN` is read at module scope, so it must be set before the import (see signup.test.tsx).
vi.hoisted(() => {
  process.env.NEXT_PUBLIC_SELF_SERVE_SIGNUP_ENABLED = "true";
});

let Closing: typeof import("@/components/marketing/home/closing").Closing;

beforeAll(async () => {
  ({ Closing } = await import("@/components/marketing/home/closing"));
});

it("offers the open door under its one name, not as a question about how to get one", () => {
  render(<Closing />);
  const links = screen.getAllByRole("link", { name: /Get started/ });
  expect(links.every((a) => a.getAttribute("href") === "/signup")).toBe(true);
  expect(screen.queryByRole("link", { name: /How to get one/i })).toBeNull();
});
