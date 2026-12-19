"use client";

import { useState } from "react";
import { ChevronDown, Plus, RefreshCw } from "lucide-react";

import { sentenceCase } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { FilterToolbar, type ActiveFilter } from "@/components/arc/filter-toolbar";
import { SearchField } from "@/components/arc/search-field";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageStack } from "@/components/console/panel";
import { Section, TEXT_ACTION } from "@/components/console/section";
import {
  NoticeBox,
  PRIMARY_BUTTON,
  PRIMARY_BUTTON_SM,
  ProblemNotice,
  formatCount,
} from "@/components/ui";
import type { HostedVoices } from "@/lib/api/opsHostedVoices";
import { useRefreshVoiceCatalogue } from "@/lib/api/opsVoices";

import { AddVoicesDrawer } from "./AddVoicesDrawer";
import { GnaniVoicesCard } from "./GnaniVoicesCard";
import { FILTER_SELECT, HostedVoiceList, TierChips } from "./HostedVoiceList";
import { StudioVoicesCard } from "./StudioVoicesCard";
import { VoiceDrawer } from "./VoiceDrawer";
import {
  NO_FILTERS,
  accentOf,
  genderOf,
  applyFilters,
  choices,
  isFiltered,
  type PreviewFilter,
  type StateFilter,
  type TierFilter,
  type VoiceFilters,
} from "./voiceFilters";

const STATE_OPTIONS: { value: StateFilter; label: string }[] = [
  { value: "active", label: "Not archived" },
  { value: "offered", label: "Offered" },
  { value: "not_offered", label: "Not offered" },
  { value: "archived", label: "Archived" },
  { value: "any", label: "Any state" },
];
const PREVIEW_OPTIONS: { value: PreviewFilter; label: string }[] = [
  { value: "any", label: "Any preview" },
  { value: "with", label: "Has a preview" },
  { value: "without", label: "No preview" },
];

/**
 * The Voices page: the Clear voices of our Sarvam and Gnani keys and the Studio voices of our
 * Cartesia key (D-1097), as the engine in use lists them.
 *
 * Task first: which voices clients can pick (one compact row each, filterable), adding more
 * from the platform's full list (its own flow), and getting Studio ready. Everything about one
 * voice — its ids, preview, name, agents and, for a cloned person's voice, their consent — is
 * in its detail drawer, so the list stays scannable at hundreds of rows.
 *
 * `added` is the page's probe query, so the list costs no second request; the full platform
 * list is read only when "Add voices" opens.
 */
export function HostedVoicesScreen({ added }: { added: HostedVoices }) {
  const [adding, setAdding] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [filters, setFilters] = useState<VoiceFilters>(NO_FILTERS);
  const [more, setMore] = useState(false);
  const refresh = useRefreshVoiceCatalogue();
  const refreshFeedback = useActionFeedback(refresh, { errorDisplay: "inline" });

  const voices = added.voices;
  const filtered = applyFilters(voices, filters);
  const accents = choices(voices, accentOf);
  const genders = choices(voices, genderOf);
  const tierCount = (tier: TierFilter) =>
    applyFilters(voices, { ...filters, tier }).length;
  const open = openId ? voices.find((v) => v.voice_id === openId) : undefined;
  const set = (patch: Partial<VoiceFilters>) => setFilters((f) => ({ ...f, ...patch }));
  const openAdd = () => setAdding(true);
  const silent = voices.filter((v) => v.state !== "archived" && !v.preview_available).length;

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            Clients can choose{" "}
            <b>
              {formatCount(added.offered)} {added.offered === 1 ? "voice" : "voices"}
            </b>
            .{" "}
            {silent > 0 ? (
              <>
                <b>{formatCount(silent)} added</b> {silent === 1 ? "voice has" : "voices have"} no preview.{" "}
              </>
            ) : null}
            Clients choose only from the voices offered here, and can listen to each one first.
          </>
        }
        actions={
          <>
            <div className="flex items-center gap-0.5">
              <ActionButton
                variant="secondary"
                status={refreshFeedback.status}
                pendingLabel="Reading…"
                successLabel="Refreshed"
                onClick={() => refreshFeedback.run()}
              >
                <RefreshCw aria-hidden className="h-4 w-4" />
                Refresh
              </ActionButton>
              <InfoTip label="Refresh">
                Re-reads the Clear voices of Sarvam and Gnani and the Studio voices of our Cartesia
                key. Clone a voice in Cartesia, then refresh: it appears here, not added yet.
                Nothing here changes an agent or a call.
              </InfoTip>
            </div>
            <button type="button" className={PRIMARY_BUTTON} onClick={openAdd}>
              <Plus aria-hidden className="h-4 w-4" />
              Add voices
            </button>
          </>
        }
      />

      {refresh.data && (
        <NoticeBox tone="neutral" title="The voice platform was re-read">
          <p className="mt-1">{refresh.data.note}</p>
        </NoticeBox>
      )}
      {refresh.error != null && <ProblemNotice error={refresh.error} />}

      {/* Studio's steps lead while one is left to do, and follow the list once it is ready. */}
      {added.studio_ready ? null : <StudioVoicesCard />}

      <Section
        panel
        title="Offered voices"
        action={
          <p className="text-meta tabular-nums text-ink-muted">
            {formatCount(added.offered)} offered{" · "}
            {formatCount(voices.length)} added{" · "}
            {formatCount(added.cached)} on the platform
          </p>
        }
      >
        <div className="space-y-3">
        {voices.length > 0 && (
          <FilterToolbar
            search={
              <SearchField
                label="Search offered voices by name"
                hideLabel
                placeholder="Search by name"
                value={filters.query}
                onValueChange={(query) => set({ query })}
                className="sm:w-72"
              />
            }
            active={activeFilters(filters, set)}
            onClearAll={() => setFilters(NO_FILTERS)}
            count={{ shown: filtered.length, total: voices.length, noun: "voice" }}
            filters={
              <>
              <TierChips value={filters.tier} onChange={(tier) => set({ tier })} countOf={tierCount} />
              {/* The rarer four stay one press away; one in use still shows as a chip below. A
                  phone already folds every filter behind "Filters", so there they all open at once. */}
              <button
                type="button"
                className={`${TEXT_ACTION} max-sm:hidden sm:mx-0`}
                aria-expanded={more}
                aria-controls="voices-more-filters"
                onClick={() => setMore((was) => !was)}
              >
                More filters
                <ChevronDown aria-hidden className={`h-4 w-4 motion-safe:transition-transform ${more ? "rotate-180" : ""}`} />
              </button>
              <div id="voices-more-filters" className={more ? "contents" : "contents sm:hidden"}>
              <FilterSelect
                label="State"
                value={filters.state}
                options={STATE_OPTIONS}
                onChange={(state) => set({ state })}
              />
              <FilterSelect
                label="Preview"
                value={filters.preview}
                options={PREVIEW_OPTIONS}
                onChange={(preview) => set({ preview })}
              />
              {accents.length > 1 && (
                <FilterSelect
                  label="Accent or language"
                  value={filters.accent}
                  options={[{ value: "", label: "Any accent" }, ...accents.map((a) => ({ value: a, label: a }))]}
                  onChange={(accent) => set({ accent })}
                />
              )}
              {genders.length > 0 && (
                <FilterSelect
                  label="Gender"
                  value={filters.gender}
                  options={[{ value: "", label: "Any gender" }, ...genders.map((g) => ({ value: g, label: sentenceCase(g) }))]}
                  onChange={(gender) => set({ gender })}
                />
              )}
              </div>
              </>
            }
          />
        )}

        <HostedVoiceList
          key={JSON.stringify(filters)}
          voices={filtered}
          onOpen={setOpenId}
          empty={
            voices.length === 0
              ? "No voice is added yet. Add Clear or Studio voices from the platform's list."
              : "No voice matches these filters."
          }
          onClearFilters={isFiltered(filters) ? () => setFilters(NO_FILTERS) : undefined}
          emptyAction={
            voices.length === 0 ? (
              <button type="button" className={PRIMARY_BUTTON_SM} onClick={openAdd}>
                <Plus aria-hidden className="h-4 w-4" />
                Add voices
              </button>
            ) : undefined
          }
        />
        </div>
      </Section>

      {added.studio_ready ? <StudioVoicesCard /> : null}
      <GnaniVoicesCard />

      {adding && <AddVoicesDrawer onClose={() => setAdding(false)} />}
      {open && (
        <VoiceDrawer voice={open} onClose={() => setOpenId(null)} />
      )}
    </PageStack>
  );
}

/** Each filter that differs from the default, as a removable chip under the toolbar. */
function activeFilters(filters: VoiceFilters, set: (patch: Partial<VoiceFilters>) => void): ActiveFilter[] {
  const optionLabel = <T extends string>(options: { value: T; label: string }[], value: T) =>
    options.find((option) => option.value === value)?.label ?? value;
  const active: ActiveFilter[] = [];
  if (filters.query.trim())
    active.push({ id: "query", label: `“${filters.query.trim()}”`, onRemove: () => set({ query: "" }) });
  if (filters.tier !== NO_FILTERS.tier)
    active.push({ id: "tier", label: filters.tier === "clear" ? "Clear" : "Studio", onRemove: () => set({ tier: NO_FILTERS.tier }) });
  if (filters.state !== NO_FILTERS.state)
    active.push({ id: "state", label: optionLabel(STATE_OPTIONS, filters.state), onRemove: () => set({ state: NO_FILTERS.state }) });
  if (filters.preview !== NO_FILTERS.preview)
    active.push({ id: "preview", label: optionLabel(PREVIEW_OPTIONS, filters.preview), onRemove: () => set({ preview: NO_FILTERS.preview }) });
  if (filters.accent) active.push({ id: "accent", label: filters.accent, onRemove: () => set({ accent: "" }) });
  if (filters.gender) active.push({ id: "gender", label: sentenceCase(filters.gender), onRemove: () => set({ gender: "" }) });
  return active;
}

function FilterSelect<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}) {
  return (
    <select
      aria-label={label}
      className={FILTER_SELECT}
      value={value}
      onChange={(event) => onChange(event.target.value as T)}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  );
}
