"use client";

import { useState } from "react";

/**
 * The box where an owner types what a line or campaign is for. Open while nothing is saved.
 *
 * Pip can save the main task while the page is open. A box nobody has typed in since it opened
 * then takes the saved words and closes; one being typed in is left alone.
 */
export function useTaskBox(saved: string) {
  const [opened, setOpened] = useState(saved);
  const [editing, setEditing] = useState(saved.trim() === "");
  const [text, setText] = useState(saved);
  const reset = () => {
    setOpened(saved);
    setText(saved);
    setEditing(saved.trim() === "");
  };
  if (saved !== opened && text === opened) reset();
  return { editing, setEditing, text, setText, reset };
}
