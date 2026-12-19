import { ReviewScreen } from "../ReviewScreen";

/** `?publish=1` opens on publishing what is already decided. */
export default async function LanguageReviewPage({
  params,
  searchParams,
}: {
  params: Promise<{ language: string }>;
  searchParams: Promise<{ publish?: string }>;
}) {
  const [{ language }, { publish }] = await Promise.all([params, searchParams]);
  return <ReviewScreen language={decodeURIComponent(language)} startPublishing={publish === "1"} />;
}
