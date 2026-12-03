import { useCallback, useState } from "react";

/** Which rows of a list are open for editing. Opening one leaves the others as they are, so half
 *  a line is not lost by looking at the next. */
export function useOpenRows() {
  const [keys, setKeys] = useState<ReadonlySet<string>>(new Set());
  const has = useCallback((key: string) => keys.has(key), [keys]);
  const open = (key: string) => setKeys((held) => new Set(held).add(key));
  const close = (key: string) => setKeys((held) => new Set([...held].filter((one) => one !== key)));
  return { has, open, close };
}
