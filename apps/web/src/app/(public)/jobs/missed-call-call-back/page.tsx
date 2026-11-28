import type { Metadata } from "next";

import { JobPage, jobMetadata } from "@/components/marketing/estate/jobPage";

const SLUG = "missed-call-call-back";

export const metadata: Metadata = jobMetadata(SLUG);

export default function Page() {
  return JobPage({ slug: SLUG });
}
