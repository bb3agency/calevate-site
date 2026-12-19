import { redirect } from "next/navigation";

/** The word lists are on How agents speak, under Advanced (D-1137); saved links and old emails still land there. */
export default function CallWordsPage(): never {
  redirect("/admin/ops/how-agents-speak#listening");
}
