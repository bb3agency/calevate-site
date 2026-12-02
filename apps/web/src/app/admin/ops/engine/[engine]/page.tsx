"use client";

import { use } from "react";

import { EngineSetupScreen } from "./EngineSetupScreen";

/** The steps that get one engine ready (`EngineSetupScreen`). */
export default function EngineSetupPage({ params }: { params: Promise<{ engine: string }> }) {
  const { engine } = use(params);
  return <EngineSetupScreen name={engine} />;
}
