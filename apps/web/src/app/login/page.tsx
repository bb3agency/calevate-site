import { permanentRedirect } from "next/navigation";

/**
 * `/login` was never a page here, but it is the address people and old links guess, and the
 * calevate.tech redirect keeps the path, so `app.calevate.tech/login` landed on a 404. Every
 * query parameter rides along to the real sign-in page.
 */
export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(await searchParams)) {
    if (value === undefined) continue;
    for (const item of Array.isArray(value) ? value : [value]) query.append(key, item);
  }
  const suffix = query.size > 0 ? `?${query.toString()}` : "";
  permanentRedirect(`/auth/sign-in${suffix}`);
}
