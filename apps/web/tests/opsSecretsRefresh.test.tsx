import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OPS_MODEL_PRICES_PATH, useModelPrices } from "@/lib/api/opsModelPricing";
import { OPS_SECRETS_PATH, useRemoveSecret, useSetSecret } from "@/lib/api/opsSecrets";

import { renderAdminPage } from "./harness";

/** Which models can be used depends on whose key is saved, so both writes re-read them. */
function Probe() {
  const prices = useModelPrices();
  const set = useSetSecret();
  const remove = useRemoveSecret();
  return (
    <>
      <p>{prices.data ? "prices read" : "reading"}</p>
      <button onClick={() => set.mutate({ key: "gemini_api_key", value: "v", reason: "new key" })}>save</button>
      <button onClick={() => remove.mutate({ key: "gemini_api_key" })}>remove</button>
    </>
  );
}

describe("the models an operator may use follow the keys", () => {
  it.each(["save", "remove"])("re-reads the model prices on %s", async (act) => {
    const { calls } = renderAdminPage(<Probe />, {
      [OPS_MODEL_PRICES_PATH]: { models: [] },
      [`PUT ${OPS_SECRETS_PATH}/gemini_api_key`]: {},
      [`DELETE ${OPS_SECRETS_PATH}/gemini_api_key`]: {},
    });
    const reads = () => calls.filter((c) => c.path === OPS_MODEL_PRICES_PATH).length;
    await screen.findByText("prices read");
    expect(reads()).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: act }));
    await waitFor(() => expect(reads()).toBe(2));
  });
});
