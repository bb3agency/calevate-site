import { redirect } from "next/navigation";

/** The spoken-style review is on How agents speak (D-1137); saved links and old emails still land there. */
export default function SpokenStylePage(): never {
  redirect("/admin/ops/how-agents-speak#words");
}
