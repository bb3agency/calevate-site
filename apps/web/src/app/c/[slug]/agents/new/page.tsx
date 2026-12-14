"use client";

import { use } from "react";

import { PageTop } from "@/components/console/pageTop";
import { useClientRealm } from "@/lib/api/session";

import { BuildAgent } from "./BuildAgent";

/** Build an agent. The route module stays thin (D-196); the flow is `./BuildAgent.tsx`. */
export default function NewAgentPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = use(params);
  const { href } = useClientRealm();
  return (
    <div className="max-w-4xl pb-12">
      <PageTop
        title="New agent"
        back={{ href: href(`/c/${slug}/agents`), label: "All agents" }}
        summary="Name it, pick a voice, then give it a job."
      />
      <BuildAgent slug={slug} />
    </div>
  );
}
