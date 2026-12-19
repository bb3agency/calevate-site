"use client";

import { useEffect, useRef, useState } from "react";
import { Pause, Play, Sparkles } from "lucide-react";

import { ActionButton, useActionFeedback, useAsyncAction } from "@/components/arc/feedback";
import { SECONDARY_BUTTON } from "@/components/ui";
import { hearLine, useSuggest, type Review, type ReviewItem } from "@/lib/api/speaking";

import { HEAR_MAX, isInstruction, smallPrice, wordsToHear } from "../describe";

/** Clips already paid for in this visit, by language and words. */
const clips = new Map<string, Blob>();

/**
 * The two paid helps, each run only when pressed, with its price said first: hear the words in a
 * voice agents use, and ask our AI for other ways to say them. A suggestion opens in the editing
 * box as if it had been typed; nothing is saved until the reviewer saves it. Either is simply
 * not here when its key is not set up, or when there is nothing an agent would say.
 */
export function Helps({
  review,
  item,
  words,
  onPick,
}: {
  review: Review;
  item: ReviewItem;
  /** What is being typed, heard in place of the item's own words; null while nothing is. */
  words: string | null;
  onPick: (words: string) => void;
}) {
  const suggest = useSuggest(review.language);
  const asking = useActionFeedback(suggest, { errorTitle: "No suggestions this time" });
  const text = words ?? wordsToHear(item);
  const canHear = review.hear !== null && item.kind !== "register" && text !== null && text !== "" && !isInstruction(text) && text.length <= HEAR_MAX;
  const value = item.value ?? item.before;
  const canSuggest =
    review.suggest !== null &&
    (item.kind === "line" || item.kind === "opening" || item.kind === "filler" || (item.kind === "swap" && !isInstruction(value?.spoken)));
  if (!canHear && !canSuggest) return null;
  const offers = suggest.data?.suggestions;
  const prices = [
    canHear && review.hear ? `Hear it: ${smallPrice(Number(review.hear.inr_per_character) * (text ?? "").length)} once` : null,
    canSuggest && review.suggest ? `Suggest: ${smallPrice(Number(review.suggest.about_inr))}` : null,
  ].filter(Boolean);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {canHear && text ? <HearButton language={review.language} text={text} /> : null}
        {canSuggest ? (
          <ActionButton
            variant="secondary"
            status={asking.status === "success" ? "idle" : asking.status}
            pendingLabel="Thinking…"
            onClick={() => asking.run({ kind: item.kind, key: item.key })}
          >
            <Sparkles aria-hidden className="size-4" /> Suggest
          </ActionButton>
        ) : null}
        <p className="text-meta text-ink-muted">{prices.join(". ")}.</p>
      </div>
      {offers ? (
        <div className="space-y-2" role="status">
          <p className="text-meta text-ink-muted">
            {offers.length > 0
              ? "From AI. Pick one to edit it; nothing is saved yet."
              : "AI found no better way to say it."}
          </p>
          {offers.length > 0 ? (
            <div className="flex flex-col items-start gap-2">
              {offers.map((offer) => (
                <button
                  key={offer}
                  type="button"
                  lang={review.language}
                  onClick={() => onPick(offer)}
                  className={`${SECONDARY_BUTTON} justify-start! text-left text-[1.125rem]! leading-[1.6] [overflow-wrap:anywhere]`}
                >
                  {offer}
                </button>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function HearButton({ language, text }: { language: string; text: string }) {
  const [playing, setPlaying] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  const stop = () => {
    audio.current?.pause();
    if (audio.current) URL.revokeObjectURL(audio.current.src);
    audio.current = null;
    setPlaying(false);
  };
  // Silent when the words change or the item goes: the sound is of what is on screen.
  useEffect(() => stop, [text]);

  const hear = useAsyncAction(
    async () => {
      const key = `${language}\n${text}`;
      const clip = clips.get(key) ?? (await hearLine(language, text));
      clips.set(key, clip);
      const sound = new Audio(URL.createObjectURL(clip));
      audio.current = sound;
      sound.addEventListener("ended", stop);
      await sound.play();
      setPlaying(true);
    },
    { errorTitle: "Could not play it" },
  );
  return (
    <ActionButton
      variant="secondary"
      status={hear.status === "success" ? "idle" : hear.status}
      onClick={() => (playing ? stop() : hear.run())}
    >
      {playing ? <Pause aria-hidden className="size-4" /> : <Play aria-hidden className="size-4" />}
      {playing ? "Stop" : "Hear it"}
    </ActionButton>
  );
}
