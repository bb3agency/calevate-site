# AI accuracy: knowledge understanding and retrieval (29 Nov 2026, D-1083)

Area: reading uploads and photos, chunking, the English gloss, embeddings and pgvector hybrid
retrieval, the T0 compiled facts, hot facts, the teach-box sort and the suggested-question
drafts. Branch `ai/knowledge-retrieval`.

## 1. Inventory: where a model writes or judges something a client relies on

| # | What | Code | Model leg | Inputs | Output and schema | Validation | Stored / shown |
|---|---|---|---|---|---|---|---|
| 1 | Photo / scanned page read (OCR) | `apps/workers/document_ocr.py` (`_PROMPT`, `_legibility_reason`) | `engine.DOCUMENT_OCR_MODEL` on our Google key, temperature 0 unless the model keeps its default (`keeps_default_temperature`) | the image | plain text, sentinel for "no text" | truncation, empty or sentinel, too short, garbled characters; then the knowledge gate's invisible-character refusal | `kb_documents` chunks; shown on the source preview |
| 2 | PDF / page words read for agents | `apps/workers/kb_read.py`, `kb.service.store_read_copy` | none for text PDFs (text layer); OCR (row 1) for scanned pages | file bytes | chunks per page | lossless chunker | `kb_documents` with `meta.page` |
| 3 | English gloss of a native-script chunk | `apps/workers/kb_gloss.py` (`_SYSTEM_PROMPT`), `kb/gloss.py` | background leg: our Gemini, Azure only where configured, never Sarvam (`background_leg.py`) | one chunk | plain English | **new:** `kb.gloss.gloss_key` appends every number the English dropped and cuts on a word; refused 3x -> `not_needed` | `kb_documents.gloss`; a retrieval key only, never said |
| 4 | Embeddings | `apps/workers/kb_embeddings.py`, `retrieval/embedding.py` | `gemini-embedding-2`, 1536 dims, task prefixes (D-952) | chunk text with source name as title; question with search prefix | vector | width check, model/dim filter on the dense arm | `kb_chunks.embedding` |
| 5 | T3 hybrid retrieval | `retrieval/pgvector.py` | none at query time except the question embedding | question | ranked passages, RRF k=60 | **new:** sparse arm ranks on the question's content words first, widened by `retrieval/query_terms` | Pip `search_knowledge`, store search |
| 6 | T0 compiled-facts ranker | `retrieval/compiled_facts.py`, `agents/t0.py` | none | question, live agents' compiled blocks, glosses | ranked lines | whole sources only in the block; **new:** Indic words kept whole, widening as a tie-break | Pip, `retrieval.service.look_up` |
| 7 | Hot facts (known facts) | `agents/hot_facts.py` | none (deterministic) | profile lines, live chunks, caller lines + English translation, knowledge gaps, script | whole items into the prompt | headings and lead-ins excluded (`_states_something`, 0.7.1); whole items cut from the least-asked end | `agent_hot_facts`; Training tab "Knows by heart" |
| 8 | Teach-box sort | `apps/workers/kb_teach.py` (`SYSTEM_PROMPT`, strict `json_schema`) | dashboard ladder: account Gemini, Azure where configured, Sarvam standby (masked per D-127) | the owner's words | `{"items":[{"kind":"fact","text"}]}` | **new:** an item with a number the owner never said is dropped and its line restored; a number the owner said that no item kept brings its line back; long items split on sentences/words, never cut | review list, then `kb_facts` |
| 9 | Suggested-question drafts | `apps/workers/teach_questions.py`, `teach/questions.draft_sources` | Gemini only (`gemini_only=True`) | profile, facts, past answers, best-matching file excerpts | `{"answer","source"}` strict schema | cited source must exist; numbers in the answer must be in the cited source (`kb.figures.figures`) | `teach_questions` draft |
| 10 | Chunking | `kb.service.chunk_text`, `chunk_groups`, `kb/structured_text.py` | none | text | chunks <= 700 (+ fold) | lossless; **new:** a heading paragraph travels with its body | `kb_documents` |

## 2. What changed

1. **Indic words are words** (`retrieval/query_terms.WORD`). Python's `\w` cut a Telugu or
   Hindi word at every vowel sign, and the T0 ranker then dropped the one-letter fragments,
   so a native-script question matched on whatever two-letter pieces survived. The ranker,
   hot facts' demand matching (`compiled_facts.tokens`) and the store's word match now split
   as a reader does.
2. **Query expansion and filler words** (`retrieval/query_terms.py`, `call_words.json`
   entries `query_terms.EXPANSIONS` and `query_terms.FILLER`). A romanised or native-script
   question word adds the English a business's knowledge uses ("entha" -> price, cost, rate,
   charge, fee; "mangalvar" -> tuesday); filler ("ko", "hai", "kya") is left out of what is
   ranked. The question's own content words rank first and the widening orders ties and
   finds what they miss, so "zip entha" is not outranked by every price list. Wired into
   the T3 sparse arm, the T0 ranker, Pip's store search and the suggested-question source
   search. Words are founder-owned data, editable on Ops > Call words.
3. **A heading stays with its body** (`kb.service.chunk_text`, `_titled`). Typed text and
   Word files arrive as paragraphs; packing in order put a heading at the end of one chunk
   and its body in the next. Still lossless.
4. **Numbers are guarded deterministically** (`kb/figures.py`): the gloss key restores
   dropped numbers (also making a Telugu-digit price findable by an ASCII question); the
   teach sort drops invented numbers and restores lost ones; the draft check moved here.
5. **Gloss temperature** follows the repo's `keeps_default_temperature` trap like OCR and
   the assist ladder.
6. **A Hindi, Tamil or other non-Telugu script source now publishes on a text-only
   knowledge base** (`kb.service._document_of`). A text-only engine takes our text, never the
   PDF (`EngineCapabilities.kb_text_only`), yet every typed source was rendered to a PDF whose
   embedded font covers only Telugu and Latin, so a Devanagari source was refused at publish
   in production. On a text-only engine an unrenderable script now sends the words alone;
   every renderable source keeps its PDF and digest (no re-upload).
7. **Suggested-question drafts search the gloss too**, so an English question finds a
   passage the business wrote in its own script.

## 3. How accuracy is measured now

`tests/kb_retrieval_eval_test.py` over `tests/fixtures/kb_retrieval_multilingual.json`:
three neutral businesses (tailor, two-wheeler service, yoga studio), 48 labelled questions in
English, romanised Telugu, romanised Hindi, Telugu script and Devanagari, through the shipped
`retrieval.service.look_up` with the dense arm off (no network, no model). Labels are
substrings only the answering passage holds, so no judge model is needed.

| business | r@1 | r@5 | MRR | expansion off: r@1 | r@5 | MRR |
|---|---|---|---|---|---|---|
| tailor | 0.875 | 1.000 | 0.938 | 0.812 | 0.875 | 0.844 |
| bike_service | 0.867 | 1.000 | 0.933 | 0.667 | 0.733 | 0.700 |
| yoga_studio | 0.824 | 1.000 | 0.902 | 0.647 | 0.765 | 0.691 |

recall@5 by form with expansion off: en 1.000, te_roman 1.000, hi_roman 0.833, te 0.333,
hi 0.333; with it, every form 1.000. Floors are pinned one question below the measurement
for r@1 and MRR (ties between equal passages can swap by publish order). A degradation test
switches expansion off and requires the Indian-language MRR to fall.

T0 ranker alone on the 24-fact Telugu corpus (`tests/kb_gloss_retrieval_test.py`): a
Telugu-script question's recall@1 went from 0.417 to 0.875 with whole-word splitting
(floor 0.83 now pinned); Tenglish with gloss 0.542 and English with gloss 0.875 unchanged.

Also: `tests/kb_accuracy_guards_test.py` (figures, gloss key, teach-sort guard, word split,
expansion, filler, console edit), heading cases in `tests/kb_workflow_test.py`, and the
existing `tests/kb_retrieval_quality_test.py` (46 questions) and
`tests/kb_gloss_retrieval_test.py`.

## 4. Sources read this session (29 Nov 2026)

- Gemini structured output: https://aistudio.google.com/docs/structured-output (redirected
  from ai.google.dev). Output is constrained to the schema's structure; the page warns of
  "schema-compliant but semantically incorrect outputs" and says to validate values in the
  application. Basis for the number guards in rows 3, 8, 9.
- Gemini thinking: https://aistudio.google.com/docs/thinking. 2.5 Flash-Lite thinks "Off" by
  default; Gemini 3.x models have no off level, only `minimal`. The platform default
  (`gemini-2.5-flash-lite`) therefore needs no thinking config for these short jobs; every
  `gemini-3.*` stays `selectable=False`.
- Gemini embeddings: https://aistudio.google.com/docs/embeddings. `gemini-embedding-2` takes
  no `task_type`; task prefixes `task: search result | query: {content}` and
  `title: {title} | text: {content}`; auto-renormalised at 1536; over 100 languages. The
  shipped D-952 wiring matches.
- Gemini 3 temperature: the developer guide and Vertex prompting guide read today do not
  restate a temperature rule (UNKNOWN on today's pages); the repo's existing
  `TEMPERATURE_KEEP_DEFAULT` trap (D-786) carries its own citation and is followed.
- Azure OpenAI structured outputs:
  https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/structured-outputs
  (updated 24 Aug 2026): `response_format` `json_schema` with `strict: true`, every field
  required, `additionalProperties: false`; gpt-4o-mini 2024-07-18 supported. The teach sort
  and draft schemas comply.
- Anthropic, Contextual Retrieval:
  https://www.anthropic.com/engineering/contextual-retrieval. Context prepended to a chunk
  before embedding and BM25 cut top-20 failures 35% / 49%, reranking to 67%; "chunk size,
  chunk boundary, and chunk overlap can affect retrieval performance"; metric 1 - recall@20.
  Basis for keeping a heading with its body and the source name in the key.
- Elastic, hybrid retrieval and RRF:
  https://www.elastic.co/search-labs/blog/improving-information-retrieval-elastic-stack-hybrid
  (via search). k=60 is the RRF paper's suggestion; tuning moved results ~5%; tune on
  labelled queries. RRF k=60 stays; the eval set is where a change would be measured.
- Retrieval eval practice (recall@k, MRR, labelled set, freeze the corpus): RAGalyst
  https://arxiv.org/pdf/2511.04502 and practitioner guides found by search.
- LLM-as-judge biases (position, verbosity, self-preference): https://arxiv.org/pdf/2410.02736,
  https://arxiv.org/pdf/2410.21819. Reason the eval labels are substrings, not a judge.
- Indic retrieval benchmarks: Hindi-BEIR https://arxiv.org/pdf/2408.09437; no benchmark for
  romanised Telugu or Hindi queries was found, so this lane built its own labelled set.
- Sarvam: not used by this area's changes; `sarvam.ai` is egress-blocked here (UNKNOWN).

## 5. Not done, and why

- **Reranking** (a cross-encoder) would add a model call on a request path or a new
  deployable; neither is allowed here. The eval set is in place to measure one if added in
  a worker-side path.
- **A Devanagari (and other script) font for the PDF** an engine that ingests files would
  need: adding a font binary is a download a human must approve. Only text-only engines
  (production) are fixed.
- **Transliteration** of native-script English loanwords to Latin is not attempted; the
  expansion lists carry the common ones.
- Words in `call_words.json` were written by an engineer and are `needs_native_review`.
