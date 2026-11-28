import type { Metadata } from "next";

import { JobPage, jobMetadata } from "@/components/marketing/estate/jobPage";

const SLUG = "reminders";

export const metadata: Metadata = jobMetadata(SLUG);

export default function Page() {
  return JobPage({ slug: SLUG });
}
