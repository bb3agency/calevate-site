"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Download, Pause, Play } from "lucide-react";

import { ActionButton, useActionFeedback, useAsyncAction } from "@/components/arc/feedback";
import { PageColumns } from "@/components/console/panel";
import { FoldPanel } from "@/components/console/foldPanel";
import { Section } from "@/components/console/section";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  ProblemNotice,
  SECONDARY_BUTTON,
  ScrollRegion,
  Skeleton,
  formatIST,
} from "@/components/ui";
import { AGENT_LANGUAGES, LANGUAGE_NAMES, baseOf, languageLabel } from "@/lib/languageNames";
import { lookup } from "@/lib/lookup";
import { formatMs } from "@/lib/api/replyTimes";
import {
  MAX_PAIRS,
  MAX_SENTENCES,
  MAX_SENTENCE_CHARS,
  MAX_VOICES_PER_PROVIDER,
  downloadRoundCsv,
  pairCount,
  sentenceLines,
  useComparisonClip,
  useComparisonRound,
  useComparisonRounds,
  useComparisonSentences,
  useComparisonSetup,
  useComparisonSummary,
  useComparisonVoices,
  useFinishRound,
  useRateTrial,
  useStartRound,
  type ComparisonCandidate,
  type ComparisonVoices,
  type ComparisonRound,
  type ComparisonTrial,
} from "@/lib/api/opsVoiceComparison";

const PROVIDER_NAME: Record<string, string> = {
  cartesia: "Cartesia",
  sarvam: "Sarvam",
  gnani: "Gnani",
};
const providerName = (provider: string) =>
  lookup(PROVIDER_NAME, provider) ?? provider;
const SCORES = [1, 2, 3, 4, 5] as const;

export function VoiceComparisonScreen({ enabled }: { enabled: boolean }) {
  const [roundId, setRoundId] = useState<string | null>(null);
  const first = useComparisonRounds(enabled).data?.rounds.length === 0;
  return (
    // The set-up is three yes-or-no lines: it stands beside the work, not above it.
    <PageColumns side={<SetupCard enabled={enabled} />}>
      {roundId ? (
        <RoundPanel roundId={roundId} onClose={() => setRoundId(null)} />
      ) : (
        <>
          {/* A round in hand comes before starting another. */}
          <RoundsCard enabled={enabled} onOpen={setRoundId} />
          <NewRoundCard
            // Keyed, so it opens by itself once the list arrives with no round in it.
            key={first ? "first" : "another"}
            enabled={enabled}
            defaultOpen={first}
            onStarted={setRoundId}
          />
        </>
      )}
    </PageColumns>
  );
}

// --- set-up ---------------------------------------------------------------------------

function SetupCard({ enabled }: { enabled: boolean }) {
  const setup = useComparisonSetup(enabled);
  const data = setup.data;
  return (
    <Section panel title="Set-up">
      {setup.error ? (
        <ProblemNotice
          error={setup.error}
          onRetry={() => void setup.refetch()}
        />
      ) : !data ? (
        <Skeleton rows={2} label="Checking the set-up" />
      ) : (
        <div className="space-y-3 text-body">
          <ul className="space-y-1">
            <li>Sarvam voices ready: {data.sarvam_ready ? "yes" : "no"}</li>
            <li>Cartesia voices ready: {data.cartesia_ready ? "yes" : "no"}</li>
            <li>Gnani voices ready: {data.gnani_ready ? "yes" : "no"}</li>
          </ul>
          {data.steps.length > 0 && (
            <ol className="list-decimal space-y-1 pl-5 text-ink-muted">
              {data.steps.map((step) => (
                <li key={step}>{step}</li>
              ))}
            </ol>
          )}
        </div>
      )}
    </Section>
  );
}

// --- a new round ----------------------------------------------------------------------

function VoicePicks({
  legend,
  voices,
  picked,
  onChange,
}: {
  legend: string;
  voices: ComparisonCandidate[];
  picked: string[];
  onChange: (next: string[]) => void;
}) {
  return (
    <fieldset className="min-w-0">
      <legend className={FIELD_LABEL}>{legend}</legend>
      <span className={FIELD_HINT}>Up to {MAX_VOICES_PER_PROVIDER}.</span>
      {voices.length === 0 ? (
        <p className="mt-2 text-body text-ink-muted">None listed yet.</p>
      ) : (
        <ul className="mt-2 max-h-56 space-y-1 overflow-y-auto">
          {voices.map((voice) => {
            const checked = picked.includes(voice.vendor_id);
            const full = !checked && picked.length >= MAX_VOICES_PER_PROVIDER;
            return (
              <li key={voice.vendor_id}>
                <label className="flex items-center gap-2 text-body touch:min-h-11">
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={full}
                    onChange={() =>
                      onChange(
                        checked
                          ? picked.filter((id) => id !== voice.vendor_id)
                          : [...picked, voice.vendor_id],
                      )
                    }
                  />
                  <span className="min-w-0 break-words">
                    {voice.label}
                    {voice.gender ? (
                      <span className="text-ink-faint"> · {voice.gender}</span>
                    ) : null}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
    </fieldset>
  );
}

function NewRoundCard({
  enabled,
  defaultOpen,
  onStarted,
}: {
  enabled: boolean;
  defaultOpen: boolean;
  onStarted: (id: string) => void;
}) {
  const voices = useComparisonVoices(enabled);
  // Any language an agent can be stored in, staged ones included: an operator compares
  // voices for a language before any client is offered it. No admin route lists them, so
  // they are the generated union's, named from the one table.
  const [language, setLanguage] = useState<string>(AGENT_LANGUAGES[0] ?? "te-IN");
  const defaults = useComparisonSentences(enabled, language);

  return (
    <FoldPanel title="New round" defaultOpen={defaultOpen}>
      <label className="mb-5 block max-w-xs">
        <span className={FIELD_LABEL}>Language</span>
        <select className={FIELD} value={language} onChange={(event) => setLanguage(event.target.value)}>
          {AGENT_LANGUAGES.map((tag) => (
            <option key={tag} value={tag}>
              {LANGUAGE_NAMES[tag]}
            </option>
          ))}
        </select>
      </label>
      {voices.isError ? (
        <ProblemNotice
          error={voices.error}
          onRetry={() => void voices.refetch()}
        />
      ) : defaults.isError ? (
        <ProblemNotice
          error={defaults.error}
          onRetry={() => void defaults.refetch()}
        />
      ) : voices.isPending || defaults.isPending ? (
        <Skeleton rows={4} label="Loading the voices" />
      ) : (
        <NewRoundForm
          // A new language fills the sentence box afresh with its own default lines.
          key={language}
          language={language}
          voices={voices.data}
          defaultSentences={defaults.data.sentences}
          onStarted={onStarted}
        />
      )}
    </FoldPanel>
  );
}

function NewRoundForm({
  language,
  voices,
  defaultSentences,
  onStarted,
}: {
  language: string;
  voices: ComparisonVoices;
  defaultSentences: string[];
  onStarted: (id: string) => void;
}) {
  const start = useStartRound();
  const startFeedback = useActionFeedback(start, { errorDisplay: "inline" });
  const [title, setTitle] = useState("");
  const [cartesia, setCartesia] = useState<string[]>([]);
  const [sarvam, setSarvam] = useState<string[]>([]);
  const [gnani, setGnani] = useState<string[]>([]);
  // The default sentences fill the box once; after that it is the listener's.
  const [sentences, setSentences] = useState(() => defaultSentences.join("\n"));

  const lines = sentenceLines(sentences);
  const pairs = pairCount([cartesia.length, sarvam.length, gnani.length], lines.length);
  const tooMany = pairs > MAX_PAIRS;
  // Code points, which is what the server counts.
  const tooLong = lines.filter((line) => [...line].length > MAX_SENTENCE_CHARS).length;
  const sentenceProblem =
    lines.length > MAX_SENTENCES
      ? `Keep to ${MAX_SENTENCES} sentences: there are ${lines.length}.`
      : tooLong > 0
        ? `${tooLong} ${tooLong === 1 ? "sentence is" : "sentences are"} over ${MAX_SENTENCE_CHARS} characters.`
        : null;
  const canStart =
    sentenceProblem === null &&
    pairs > 0 && !tooMany;

  return (
        <form
          noValidate
          className="space-y-5"
          onSubmit={(event) => {
            event.preventDefault();
            if (!canStart) return;
            start.mutate(
              {
                title,
                language,
                cartesia_voice_ids: cartesia,
                sarvam_voice_ids: sarvam,
                gnani_voice_ids: gnani,
                sentences: lines,
              },
              { onSuccess: (round) => onStarted(round.id) },
            );
          }}
        >
          <label className="block">
            <span className={FIELD_LABEL}>Name (optional)</span>
            <input
              className={FIELD}
              value={title}
              maxLength={80}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-3">
            <VoicePicks
              legend="Cartesia voices"
              voices={voices.cartesia}
              picked={cartesia}
              onChange={setCartesia}
            />
            <VoicePicks
              legend="Sarvam voices"
              voices={voices.sarvam}
              picked={sarvam}
              onChange={setSarvam}
            />
            <VoicePicks
              legend="Gnani voices"
              voices={voices.gnani}
              picked={gnani}
              onChange={setGnani}
            />
          </div>
          <label className="block">
            <span className={FIELD_LABEL}>Sentences, one per line</span>
            <span className={FIELD_HINT}>
              From our spoken style for {languageLabel(language)}. Up to {MAX_SENTENCES}, each at
              most {MAX_SENTENCE_CHARS} characters.
            </span>
            <textarea
              className={`${FIELD} min-h-48 resize-y`}
              value={sentences}
              onChange={(event) => setSentences(event.target.value)}
            />
          </label>
          <p className="text-body text-ink-muted" aria-live="polite">
            {pairs} pair{pairs === 1 ? "" : "s"} to rate
            {tooMany
              ? ` — at most ${MAX_PAIRS}. Choose fewer voices or sentences.`
              : "."}
          </p>
          {start.error && <ProblemNotice error={start.error} />}
          {/* In a box of its own: the button's reason line and its spoken status are siblings, and
              the form's spacing gave the reason a 20px margin under it, a deeper foot than any panel's. */}
          <div className="flex flex-col items-start gap-1.5">
          <ActionButton
            type="submit"
            status={startFeedback.status}
            pendingLabel="Starting…"
            successLabel="Started"
            waitingFor={
              canStart || tooMany
                ? null
                : (sentenceProblem ?? "Choose voices of two providers and at least one sentence.")
            }
            disabled={tooMany}
          >
            Start the round
          </ActionButton>
          </div>
        </form>
  );
}

function RoundsCard({
  enabled,
  onOpen,
}: {
  enabled: boolean;
  onOpen: (id: string) => void;
}) {
  const rounds = useComparisonRounds(enabled);
  return (
    <Section panel title="Rounds">
      {rounds.error ? (
        <ProblemNotice
          error={rounds.error}
          onRetry={() => void rounds.refetch()}
        />
      ) : !rounds.data ? (
        <Skeleton rows={2} label="Loading the rounds" />
      ) : rounds.data.rounds.length === 0 ? (
        <p className="text-body text-ink-muted">No rounds yet.</p>
      ) : (
        <ul className="divide-y divide-line">
          {rounds.data.rounds.map((round) => (
            <li
              key={round.id}
              className="flex flex-wrap items-center justify-between gap-2 py-2"
            >
              <span className="min-w-0 break-words text-body">
                {round.title}{" "}
                <span className="text-ink-faint">
                  · {formatIST(round.created_at)} · {round.rated} of{" "}
                  {round.pairs} rated
                  {round.finished_at ? " · finished" : ""}
                </span>
              </span>
              <button
                type="button"
                className={SECONDARY_BUTTON}
                onClick={() => onOpen(round.id)}
              >
                Open
              </button>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

// --- listening --------------------------------------------------------------------------

/** The one clip playing: pressing play on the other side pauses the first. */
let playing: HTMLAudioElement | null = null;

function ClipButton({ trialId, side }: { trialId: string; side: "a" | "b" }) {
  const name = side === "a" ? "Voice A" : "Voice B";
  const [requested, setRequested] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [src, setSrc] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const clip = useComparisonClip(trialId, side, requested);

  useEffect(() => {
    if (!clip.data) return;
    const url = URL.createObjectURL(clip.data);
    setSrc(url);
    return () => {
      URL.revokeObjectURL(url);
      setSrc(null);
    };
  }, [clip.data]);

  useEffect(() => {
    const element = audio.current;
    if (src && element && requested) {
      if (playing && playing !== element) playing.pause();
      playing = element;
      void element.play().catch(() => setIsPlaying(false));
    }
  }, [src, requested]);

  function toggle() {
    const element = audio.current;
    if (!requested) {
      setRequested(true);
      return;
    }
    // A failed load leaves the element with no source, so play() would reject silently.
    if (clip.error) {
      void clip.refetch();
      return;
    }
    if (!element) return;
    if (element.paused) {
      if (playing && playing !== element) playing.pause();
      playing = element;
      void element.play().catch(() => setIsPlaying(false));
    } else {
      element.pause();
    }
  }

  return (
    <div className="flex items-center gap-2">
      <ActionButton
        variant="secondary"
        aria-label={`${isPlaying ? "Pause" : "Play"} ${name}`}
        onClick={toggle}
        status={clip.isFetching ? "pending" : "idle"}
        pendingLabel={name}
      >
        {isPlaying ? <Pause aria-hidden className="h-4 w-4" /> : <Play aria-hidden className="h-4 w-4" />}
        {name}
      </ActionButton>
      {clip.error && (
        <span className="text-meta text-danger" role="alert">
          Could not load {name}. Press it to try again.
        </span>
      )}
      {/* eslint-disable-next-line jsx-a11y/media-has-caption -- The clip exists to be HEARD:
          how the voice sounds is a sensory experience no caption carries (WCAG 1.2.1's
          sensory exception); the words spoken are printed above it. */}
      <audio
        ref={audio}
        src={src ?? undefined}
        onPlay={() => setIsPlaying(true)}
        onPause={() => setIsPlaying(false)}
        onEnded={() => setIsPlaying(false)}
      />
    </div>
  );
}

function ScoreChoice({
  name,
  legend,
  value,
  onChange,
}: {
  name: string;
  legend: string;
  value: number | null;
  onChange: (score: number) => void;
}) {
  return (
    <fieldset className="min-w-0">
      <legend className={FIELD_LABEL}>{legend}</legend>
      {/* Radios drawn as five buttons: the chosen one green, and still one radio group. */}
      <div className="mt-1 flex flex-wrap gap-2">
        {SCORES.map((score) => (
          <label key={score} className="relative">
            <input
              type="radio"
              name={name}
              checked={value === score}
              onChange={() => onChange(score)}
              className="peer absolute inset-0 cursor-pointer opacity-0"
            />
            <span
              className="flex h-9 min-w-10 items-center justify-center rounded-md border border-line bg-surface px-3 text-body font-semibold tabular-nums text-ink peer-hover:bg-ink/[0.04] peer-checked:border-brand-strong peer-checked:bg-brand-soft peer-checked:text-brand-strong peer-focus-visible:ring-2 peer-focus-visible:ring-brand touch:h-11 touch:min-w-11"
            >
              {score}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function PairCard({
  roundId,
  language,
  trial,
  total,
  onSaved,
}: {
  roundId: string;
  /** The round's language (BCP-47), for the sentence's `lang` and so its script's font. */
  language: string;
  trial: ComparisonTrial;
  total: number;
  onSaved: () => void;
}) {
  const rate = useRateTrial(roundId);
  const rateFeedback = useActionFeedback(rate, { errorDisplay: "inline" });
  const [a, setA] = useState<number | null>(trial.rating_a);
  const [b, setB] = useState<number | null>(trial.rating_b);
  const [preference, setPreference] = useState<"a" | "b" | "none" | null>(
    trial.preference,
  );
  const complete = a !== null && b !== null && preference !== null;

  return (
    <section aria-labelledby={`pair-${trial.id}`} className="space-y-4">
      <h3 id={`pair-${trial.id}`} className="text-body font-semibold text-ink">
        Pair {trial.position} of {total}
      </h3>
      <p
        lang={baseOf(language) || undefined}
        className="break-words rounded-md bg-ink/[0.03] p-3 text-transcript"
      >
        {trial.sentence}
      </p>
      <div className="flex flex-col gap-4 sm:flex-row sm:gap-8">
        <div className="space-y-2">
          <ClipButton trialId={trial.id} side="a" />
          <ScoreChoice
            name={`a-${trial.id}`}
            legend="Voice A: how natural?"
            value={a}
            onChange={setA}
          />
        </div>
        <div className="space-y-2">
          <ClipButton trialId={trial.id} side="b" />
          <ScoreChoice
            name={`b-${trial.id}`}
            legend="Voice B: how natural?"
            value={b}
            onChange={setB}
          />
        </div>
      </div>
      <fieldset className="min-w-0">
        <legend className={FIELD_LABEL}>
          Which would you rather a caller heard?
        </legend>
        <div className="mt-1 flex flex-wrap gap-4">
          {(
            [
              ["a", "Voice A"],
              ["b", "Voice B"],
              ["none", "No preference"],
            ] as const
          ).map(([value, label]) => (
            <label
              key={value}
              className="flex items-center gap-1 text-body touch:min-h-11"
            >
              <input
                type="radio"
                name={`pref-${trial.id}`}
                checked={preference === value}
                onChange={() => setPreference(value)}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <span className={FIELD_HINT}>1 is robotic, 5 sounds like a person.</span>
      {rate.error && <ProblemNotice error={rate.error} />}
      <ActionButton
        status={rateFeedback.status}
        pendingLabel="Saving…"
        successLabel="Saved"
        waitingFor={complete ? null : "Score both voices and choose one first."}
        onClick={() => {
          if (a === null || b === null || preference === null) return;
          rate.mutate(
            {
              trialId: trial.id,
              body: { rating_a: a, rating_b: b, preference },
            },
            { onSuccess: onSaved },
          );
        }}
      >
        Save and next
      </ActionButton>
    </section>
  );
}

/** How many voices of each provider a round holds: "2 Cartesia and 1 Gnani voices". */
function inRound(round: ComparisonRound): string {
  const held = [
    [round.cartesia_voices, "Cartesia"],
    [round.sarvam_voices, "Sarvam"],
    [round.gnani_voices, "Gnani"],
  ].filter(([count]) => Number(count) > 0);
  return `${held.map(([count, name]) => `${count} ${name}`).join(" and ")} voices`;
}

function RoundPanel({
  roundId,
  onClose,
}: {
  roundId: string;
  onClose: () => void;
}) {
  const round = useComparisonRound(roundId);
  const finish = useFinishRound(roundId);
  const finishFeedback = useActionFeedback(finish, { errorDisplay: "inline" });
  const [index, setIndex] = useState<number | null>(null);
  const data = round.data;

  // Open on the first pair not yet rated.
  const firstOpen = useMemo(
    () =>
      data
        ? Math.max(
            0,
            data.trials.findIndex((t) => !t.rated),
          )
        : 0,
    [data],
  );
  const current = data?.trials[index ?? firstOpen];

  return (
    <Section
      panel
      title={data?.title ?? "Round"}
      action={
        <button type="button" className={SECONDARY_BUTTON} onClick={onClose}>
          Back to rounds
        </button>
      }
    >
      {round.error ? (
        <ProblemNotice
          error={round.error}
          onRetry={() => void round.refetch()}
        />
      ) : !data ? (
        <Skeleton rows={4} label="Loading the round" />
      ) : data.finished_at ? (
        <Reveal round={data} />
      ) : (
        <div className="space-y-6">
          <p className="text-body text-ink-muted" aria-live="polite">
            {data.rated} of {data.pairs} rated. {inRound(data)}; which is which stays hidden until
            you finish.
          </p>
          {current && (
            <PairCard
              key={current.id}
              roundId={roundId}
              language={data.language}
              trial={current}
              total={data.pairs}
              onSaved={() => {
                const next = (index ?? firstOpen) + 1;
                setIndex(next < data.pairs ? next : (index ?? firstOpen));
              }}
            />
          )}
          <nav aria-label="Pairs" className="flex flex-wrap gap-2">
            {data.trials.map((trial, i) => (
              <button
                key={trial.id}
                type="button"
                aria-current={trial.id === current?.id ? "true" : undefined}
                aria-label={`Pair ${trial.position}${trial.rated ? ", rated" : ""}`}
                className={`h-9 min-w-9 rounded-md border px-2 text-meta touch:h-11 touch:min-w-11 ${
                  trial.id === current?.id
                    ? "border-brand text-ink"
                    : trial.rated
                      ? "border-line bg-ink/[0.05] text-ink-muted"
                      : "border-line text-ink"
                }`}
                onClick={() => setIndex(i)}
              >
                {trial.position}
              </button>
            ))}
          </nav>
          {finish.error && <ProblemNotice error={finish.error} />}
          <ActionButton
            status={finishFeedback.status}
            pendingLabel="Finishing…"
            successLabel="Finished"
            waitingFor={data.rated < data.pairs ? "Rate every pair first." : null}
            onClick={() => finishFeedback.run()}
          >
            Finish and show providers
          </ActionButton>
        </div>
      )}
    </Section>
  );
}

// --- the reveal -----------------------------------------------------------------------

function score(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : value.toFixed(2);
}

function Reveal({ round }: { round: ComparisonRound }) {
  const summary = useComparisonSummary(round.id, true);
  const download = useAsyncAction(() => downloadRoundCsv(round.id), { errorDisplay: "inline" });
  const data = summary.data;
  if (summary.error) {
    return (
      <ProblemNotice
        error={summary.error}
        onRetry={() => void summary.refetch()}
      />
    );
  }
  if (!data) return <Skeleton rows={4} label="Loading the results" />;
  return (
    <div className="space-y-6 text-body">
      <ul className="space-y-2">
        {data.providers.map((p) => (
          <li key={p.provider}>
            <strong>{providerName(p.provider)}</strong>: naturalness{" "}
            {score(p.mean_naturalness)} of 5, preferred in {p.preferred} of{" "}
            {data.pairs} pairs · {p.characters} characters spoken
          </li>
        ))}
        <li>No preference: {data.no_preference}</li>
      </ul>
      <ScrollRegion label="Each voice, revealed">
        <table className="w-full text-left">
          <caption className="sr-only">Each voice, revealed</caption>
          <thead>
            <tr className="text-meta text-ink-muted">
              <th scope="col" className="py-1 pr-3">
                Voice
              </th>
              <th scope="col" className="py-1 pr-3">
                Provider
              </th>
              <th scope="col" className="py-1 pr-3">
                Naturalness
              </th>
              <th scope="col" className="py-1 pr-3">
                Preferred
              </th>
              <th scope="col" className="py-1">
                Made in
              </th>
            </tr>
          </thead>
          <tbody>
            {data.voices.map((v) => (
              <tr
                key={`${v.provider}-${v.vendor_id}`}
                className="border-t border-line"
              >
                <td className="py-1 pr-3 break-words">{v.label}</td>
                <td className="py-1 pr-3">{providerName(v.provider)}</td>
                <td className="py-1 pr-3">{score(v.mean_naturalness)}</td>
                <td className="py-1 pr-3">
                  {v.preferred} of {v.heard}
                </td>
                <td className="whitespace-nowrap py-1 tabular-nums">
                  {formatMs(v.made_ms)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollRegion>
      <p className="text-ink-muted">
        Made in: the whole clip, from this server. How soon a caller hears a voice is measured where
        the call loop runs.
      </p>
      <p className="text-ink-muted">{data.cost_note}</p>
      {download.error ? <ProblemNotice error={download.error} /> : null}
      <ActionButton
        variant="secondary"
        status={download.status}
        pendingLabel="Downloading…"
        successLabel="Downloaded"
        onClick={() => download.run()}
      >
        <Download aria-hidden className="h-4 w-4" />
        Download CSV
      </ActionButton>
    </div>
  );
}
