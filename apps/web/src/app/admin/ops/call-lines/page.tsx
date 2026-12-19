import { redirect } from "next/navigation";

/** The lines callers hear are on How agents speak (D-1137); saved links and old emails still land there. */
export default function CallLinesPage(): never {
  redirect("/admin/ops/how-agents-speak#lines");
}
