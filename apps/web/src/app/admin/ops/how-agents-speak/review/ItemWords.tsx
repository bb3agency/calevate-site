import clsx from "clsx";

import type { Review, ReviewItem } from "@/lib/api/speaking";

import { isInstruction } from "../describe";

/** The kinds written as English instructions to the agents; the rest are in the language itself. */
const INSTRUCTIONS: ReadonlySet<ReviewItem["kind"]> = new Set(["register", "number_rule", "punctuation"]);

/**
 * The size the words are read at: a word is a poster, a sentence a headline, a rule a paragraph.
 * The leading stays open at every size, because Telugu stacks its vowel signs above and below
 * the line and a tight one cuts them.
 */
function sizeOf(words: string): string {
  if (words.length <= 22) return "text-[2.25rem] leading-[1.55] sm:text-[3rem]";
  if (words.length <= 90) return "text-[1.625rem] leading-[1.6] sm:text-[2rem]";
  return "text-[1.25rem] leading-[1.65]";
}

const WORDS = "text-ink font-medium [overflow-wrap:anywhere] [text-wrap:pretty]";

/** A sentence with the everyday word marked where it stands. */
function Marked({ sentence, word }: { sentence: string; word: string }) {
  const at = sentence.indexOf(word);
  if (at < 0) return <>{sentence}</>;
  return (
    <>
      {sentence.slice(0, at)}
      <mark className="rounded-sm bg-brand/15 px-0.5 text-ink">{word}</mark>
      {sentence.slice(at + word.length)}
    </>
  );
}

/** What is being judged, set large in the language's own letters. */
export function ItemWords({ item, language, name }: { item: ReviewItem; language: string; name: string }) {
  const value = item.value ?? item.before;
  if (!value) return null;
  if (item.kind === "swap") {
    const instruction = isInstruction(value.spoken);
    const spoken = instruction ? (value.spoken ?? "").replace(/^\(|\)$/g, "") : (value.spoken ?? "");
    return (
      <div className="space-y-4">
        <p className="text-[1.25rem] leading-[1.65] text-ink-muted [overflow-wrap:anywhere]">
          <span className="text-body">Instead of </span>
          <span lang={language}>{value.formal}</span>
          <span className="text-body">{instruction ? ", agents" : ", agents say"}</span>
        </p>
        <p lang={language} className={clsx(WORDS, instruction ? "text-[1.625rem] leading-[1.6]" : sizeOf(spoken))}>
          {spoken}
        </p>
        {item.example ? (
          <p lang={language} className="max-w-prose text-[1.125rem] leading-[1.7] text-ink-muted [overflow-wrap:anywhere]">
            <Marked sentence={item.example} word={spoken} />
          </p>
        ) : null}
      </div>
    );
  }
  if (item.kind === "example") {
    return (
      <dl className="max-w-prose space-y-3 text-[1.125rem] leading-[1.7]">
        {(value.turns ?? []).map((turn, at) => (
          <div key={at} className="sm:grid sm:grid-cols-[4.5rem_minmax(0,1fr)] sm:gap-3">
            <dt className="text-meta text-ink-muted sm:pt-1">{turn.speaker === "agent" ? "Agent" : "Caller"}</dt>
            <dd
              lang={language}
              className={clsx("[overflow-wrap:anywhere]", turn.speaker === "agent" ? "font-medium text-ink" : "text-ink-muted")}
            >
              {turn.text}
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  const words = value.text ?? "";
  const english = INSTRUCTIONS.has(item.kind) || item.source === "missing";
  return (
    <div className="space-y-3">
      <p
        lang={english ? "en-IN" : language}
        className={clsx(WORDS, INSTRUCTIONS.has(item.kind) ? "max-w-prose text-[1.25rem] leading-[1.65]" : sizeOf(words))}
      >
        {words}
      </p>
      {item.source === "missing" ? (
        <p className="text-body text-ink-muted">Nobody has written this in {name}, so callers hear it in English.</p>
      ) : item.source === "draft" ? (
        <p className="text-body text-ink-muted">A machine wrote this. Callers hear it today.</p>
      ) : null}
    </div>
  );
}

/** The words of an item as they are typed, and back. */
export function editText(item: ReviewItem): string {
  if (item.kind === "line" && item.source === "missing") return item.draft ?? "";
  const value = item.value ?? item.before;
  if (!value) return "";
  if (item.kind === "swap") return value.spoken ?? "";
  if (item.kind === "example") {
    return (value.turns ?? []).map((t) => `${t.speaker === "agent" ? "Agent" : "Caller"}: ${t.text}`).join("\n");
  }
  return value.text ?? "";
}

/** The most an edit may hold, as the server does (`spoken_style.normalize_value`). */
export function longestEdit(item: ReviewItem, review: Pick<Review, "max_line_chars">): number {
  switch (item.kind) {
    case "line":
      return review.max_line_chars;
    case "swap":
    case "filler":
      return 120;
    case "opening":
      return 300;
    case "number_rule":
    case "punctuation":
      return 400;
    case "example":
      return 3000;
    default:
      return 600;
  }
}
