import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useScrollToHash } from "@/lib/scrollToHash";

function Page({ ready }: { ready: boolean }) {
  useScrollToHash(ready);
  return ready ? <section id="calling-numbers">Calling numbers</section> : <p>Loading</p>;
}

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.restoreAllMocks();
});

describe("a link to a section the page draws after it loads", () => {
  it("brings the section into view once it is there, and only once", () => {
    const seen = vi.fn();
    Element.prototype.scrollIntoView = seen;
    window.history.replaceState(null, "", "/c/acme/verify-business#calling-numbers");
    const { rerender } = render(<Page ready={false} />);
    expect(seen).not.toHaveBeenCalled();
    rerender(<Page ready />);
    expect(seen.mock.instances).toEqual([document.getElementById("calling-numbers")]);
    rerender(<Page ready={false} />);
    rerender(<Page ready />);
    expect(seen).toHaveBeenCalledTimes(1);
  });

  it("leaves a page opened without one where it is", () => {
    const seen = vi.fn();
    Element.prototype.scrollIntoView = seen;
    render(<Page ready />);
    expect(seen).not.toHaveBeenCalled();
  });
});
