---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# Supported Services

> The full catalog of AI services integrated with Pipecat: STT, TTS, LLM, transports, and more, with setup requirements.

Services marked **Pipecat** in the *Maintainer* column ship in the `pipecat-ai`
package and are maintained by the Pipecat team. Services marked **Community** are
[community-maintained integrations](https://docs.pipecat.ai/api-reference/server/services/community-integrations.md)
distributed as separate packages — install them individually and report issues on
their source repositories.

Categories are listed in alphabetical order.

## Agents

Services that drive an external agent from a pipeline.

| Agent | Setup | Maintainer |
| - | - | - |
| [OpenClaw Gateway](https://docs.pipecat.ai/api-reference/server/services/agents/openclaw.md) | No dependencies required | Pipecat |

## Analytics & Monitoring

Analytics services help you better understand how your service operates.

| Service | Setup | Maintainer |
| - | - | - |
| [Agnost AI](https://docs.pipecat.ai/pipecat/evals/platforms/agnost.md) | `uv add "pipecat-ai[tracing]" opentelemetry-exporter-otlp-proto-http` | Community |
| [ai-coustics Tyto](https://docs.pipecat.ai/api-reference/server/utilities/observers/aic-tyto-observer.md) | `uv add "pipecat-ai[aic]"` | Pipecat |
| [Arize](https://docs.pipecat.ai/pipecat/evals/platforms/arize.md) | `uv add openinference-instrumentation-pipecat arize-otel` | Community |
| [Finchvox](https://docs.pipecat.ai/api-reference/server/services/analytics/finchvox.md) | `uv add finchvox` | Community |
| [floe-guard](https://docs.pipecat.ai/api-reference/server/services/analytics/floe.md) | `uv add "floe-guard[pipecat]"` | Community |
| [Future AGI](https://docs.pipecat.ai/api-reference/server/services/analytics/future-agi.md) | `uv add traceAI-pipecat` | Community |
| [MLflow](https://docs.pipecat.ai/api-reference/server/services/analytics/mlflow.md) | `uv add "pipecat-ai[tracing]" mlflow` | Community |
| [Noveum Trace](https://docs.pipecat.ai/api-reference/server/services/analytics/noveum-trace.md) | `uv add "noveum-trace[pipecat]"` | Community |
| [OpenInference](https://docs.pipecat.ai/api-reference/server/services/analytics/openinference.md) | `uv add openinference-instrumentation-pipecat` | Community |
| [Roark](https://docs.pipecat.ai/api-reference/server/services/analytics/roark.md) | `uv add pipecat-roark` | Community |
| [Sentry](https://docs.pipecat.ai/api-reference/server/services/analytics/sentry.md) | `uv add "pipecat-ai[sentry]"` | Pipecat |

## Audio Filters

Audio filters reduce background noise and isolate the speaker's voice in the input audio stream.

| Service | Setup | Maintainer |
| - | - | - |
| [ai-coustics](https://docs.pipecat.ai/api-reference/server/services/audio-filters/aic-filter.md) | `uv add "pipecat-ai[aic]"` | Pipecat |
| [Alkove](https://docs.pipecat.ai/api-reference/server/services/audio-filters/alkove.md) | `uv add pipecat-alkove` | Community |
| [Arctan](https://docs.pipecat.ai/api-reference/server/services/audio-filters/arctan.md) | `uv add "arctan-vi[pipecat]"` | Community |
| [Hecttor](https://docs.pipecat.ai/api-reference/server/services/audio-filters/hecttor.md) | `uv add pipecat-hecttor` | Community |
| [Koala](https://docs.pipecat.ai/api-reference/server/services/audio-filters/koala-filter.md) | `uv add "pipecat-ai[koala]"` | Pipecat |
| [Krisp VIVA](https://docs.pipecat.ai/api-reference/server/services/audio-filters/krisp-viva-filter.md) | [Install the Krisp SDK](https://docs.pipecat.ai/pipecat/features/krisp-viva.md) | Pipecat |
| [pipecat-effects](https://docs.pipecat.ai/api-reference/server/services/audio-filters/pipecat-effects.md) | `uv add pipecat-effects` | Community |
| [RNNoise](https://docs.pipecat.ai/api-reference/server/services/audio-filters/rnnoise-filter.md) | `uv add "pipecat-ai[rnnoise]"` | Pipecat |
| [VoxLock](https://docs.pipecat.ai/api-reference/server/services/audio-filters/voxlock.md) | `uv add "voxlock[pipecat]"` | Community |

## Classifiers

Classifiers answer typed questions about some state, such as whether a call reached voicemail or which element on screen the user means. See [Pipecat Classifiers](https://docs.pipecat.ai/pipecat/learn/classifiers.md).

| Classifier | Setup | Maintainer |
| - | - | - |
| [Clef](https://docs.pipecat.ai/api-reference/server/classifiers/clef.md) | `uv add "pipecat-ai[cloudflare]"` | Pipecat |
| [Google Decisions](https://docs.pipecat.ai/api-reference/server/classifiers/google.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Hume Audio](https://docs.pipecat.ai/api-reference/server/classifiers/hume-audio.md) | `uv add "pipecat-ai[hume]"` | Pipecat |
| [Jev](https://docs.pipecat.ai/api-reference/server/classifiers/jev.md) | `uv add "pipecat-ai[typesafe]"` | Pipecat |
| [LLM](https://docs.pipecat.ai/api-reference/server/classifiers/llm.md) | Built in | Pipecat |
| [Zoom Decisions](https://docs.pipecat.ai/api-reference/server/classifiers/zoom-decisions.md) | `uv add "pipecat-ai[zoom-ai]"` | Pipecat |

## Composite Services

Composite services hold one or more services and stand in a pipeline where a single service would.

| Composite Service | Setup | Maintainer |
| - | - | - |
| [LLMSwitcher](https://docs.pipecat.ai/api-reference/server/composite-services/llm-switcher.md) | Built in | Pipecat |
| [LLMWithBackend](https://docs.pipecat.ai/api-reference/server/composite-services/llm-with-backend.md) | Built in | Pipecat |
| [ServiceSwitcher](https://docs.pipecat.ai/api-reference/server/composite-services/service-switcher.md) | Built in | Pipecat |

## Extensions

Extensions add conversational behavior to a pipeline. They are built from frame processors rather than wrapping a third-party API.

| Extension | Setup | Maintainer |
| - | - | - |
| [DuplexJev Turn Analyzer](https://docs.pipecat.ai/api-reference/server/extensions/pipecat-duplexjev.md) | `uv add pipecat-duplexjev` | Community |
| [IVRNavigator](https://docs.pipecat.ai/api-reference/server/extensions/ivr.md) | Built in | Pipecat |
| [Pipecat Backchannel](https://docs.pipecat.ai/api-reference/server/extensions/pipecat-backchannel.md) | `uv add pipecat-backchannel` | Community |
| [Pipecat Guardrails](https://docs.pipecat.ai/api-reference/server/extensions/pipecat-guardrails.md) | `uv add pipecat-guardrails` | Community |
| [Rabel Bell](https://docs.pipecat.ai/api-reference/server/extensions/pipecat-rabel.md) | `uv add pipecat-rabel` | Community |
| [Turn Blend](https://docs.pipecat.ai/api-reference/server/extensions/pipecat-turn-blend.md) | `uv pip install git+https://github.com/adhiraj4802/pipecat-turn-blend.git` | Community |
| [VoicemailDetector](https://docs.pipecat.ai/api-reference/server/extensions/voicemail.md) | Built in | Pipecat |

## Image Generation

Image generation services receive text inputs and output images.

| Service | Setup | Maintainer |
| - | - | - |
| [Azure](https://docs.pipecat.ai/api-reference/server/services/image-generation/azure.md) | `uv add "pipecat-ai[azure]"` | Pipecat |
| [fal](https://docs.pipecat.ai/api-reference/server/services/image-generation/fal.md) | `uv add "pipecat-ai[fal]"` | Pipecat |
| [Google](https://docs.pipecat.ai/api-reference/server/services/image-generation/google.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [OpenAI](https://docs.pipecat.ai/api-reference/server/services/image-generation/openai.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [Replicate](https://docs.pipecat.ai/api-reference/server/services/image-generation/replicate.md) | `uv add pipecat-replicate` | Community |

## Knowledge Retrieval

Knowledge retrieval services enable context-aware search and retrieval of relevant information.

| Service | Setup | Maintainer |
| - | - | - |
| [Keenable](https://docs.pipecat.ai/api-reference/server/services/knowledge-retrieval/keenable.md) | `uv add "pipecat-ai[keenable]"` | Pipecat |
| [Moss](https://docs.pipecat.ai/api-reference/server/services/knowledge-retrieval/moss.md) | `uv add pipecat-moss` | Community |

## Large Language Models

LLMs receive text or audio based input and output a streaming text response.

| Service | Setup | Maintainer |
| - | - | - |
| [Anannas AI](https://docs.pipecat.ai/api-reference/server/services/llm/anannas.md) | `uv add pipecat-anannas` | Community |
| [Anthropic](https://docs.pipecat.ai/api-reference/server/services/llm/anthropic.md) | `uv add "pipecat-ai[anthropic]"` | Pipecat |
| [AWS Bedrock](https://docs.pipecat.ai/api-reference/server/services/llm/aws.md) | `uv add "pipecat-ai[aws]"` | Pipecat |
| [Azure](https://docs.pipecat.ai/api-reference/server/services/llm/azure.md) | `uv add "pipecat-ai[azure]"` | Pipecat |
| [Baseten](https://docs.pipecat.ai/api-reference/server/services/llm/baseten.md) | `uv add "pipecat-ai[baseten]"` | Pipecat |
| [Cerebras](https://docs.pipecat.ai/api-reference/server/services/llm/cerebras.md) | `uv add "pipecat-ai[cerebras]"` | Pipecat |
| [Crusoe](https://docs.pipecat.ai/api-reference/server/services/llm/crusoe.md) | `uv add "pipecat-ai[crusoe]"` | Pipecat |
| [deAPI](https://docs.pipecat.ai/api-reference/server/services/llm/deapi.md) | `uv add pipecat-deapi` | Community |
| [Deepgram](https://docs.pipecat.ai/api-reference/server/services/llm/deepgram.md) | `uv add "pipecat-ai[deepgram]"` | Pipecat |
| [DeepSeek](https://docs.pipecat.ai/api-reference/server/services/llm/deepseek.md) | `uv add "pipecat-ai[deepseek]"` | Pipecat |
| [Fireworks AI](https://docs.pipecat.ai/api-reference/server/services/llm/fireworks.md) | `uv add "pipecat-ai[fireworks]"` | Pipecat |
| [Floe](https://docs.pipecat.ai/api-reference/server/services/llm/floe.md) | `uv add pipecat-floe` | Community |
| [Google Gemini](https://docs.pipecat.ai/api-reference/server/services/llm/google.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Google Gemini Interactions](https://docs.pipecat.ai/api-reference/server/services/llm/google-interactions.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Google Vertex AI](https://docs.pipecat.ai/api-reference/server/services/llm/google-vertex.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [GMI Cloud](https://docs.pipecat.ai/api-reference/server/services/llm/gmicloud.md) | `uv add pipecat-gmicloud-llm` | Community |
| [Grok](https://docs.pipecat.ai/api-reference/server/services/llm/grok.md) | `uv add "pipecat-ai[grok]"` | Pipecat |
| [Groq](https://docs.pipecat.ai/api-reference/server/services/llm/groq.md) | `uv add "pipecat-ai[groq]"` | Pipecat |
| [Inception](https://docs.pipecat.ai/api-reference/server/services/llm/inception.md) | `uv add "pipecat-ai[inception]"` | Pipecat |
| [Mistral](https://docs.pipecat.ai/api-reference/server/services/llm/mistral.md) | `uv add "pipecat-ai[mistral]"` | Pipecat |
| [Nebius](https://docs.pipecat.ai/api-reference/server/services/llm/nebius.md) | `uv add "pipecat-ai[nebius]"` | Pipecat |
| [Novita AI](https://docs.pipecat.ai/api-reference/server/services/llm/novita.md) | `uv add "pipecat-ai[novita]"` | Pipecat |
| [NVIDIA](https://docs.pipecat.ai/api-reference/server/services/llm/nvidia.md) | `uv add "pipecat-ai[nvidia]"` | Pipecat |
| [NVIDIA Omni](https://docs.pipecat.ai/api-reference/server/services/llm/nvidia-omni.md) | `uv add "pipecat-ai[nvidia]"` | Pipecat |
| [Ollama](https://docs.pipecat.ai/api-reference/server/services/llm/ollama.md) | No dependencies required | Pipecat |
| [OpenAI](https://docs.pipecat.ai/api-reference/server/services/llm/openai.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [OpenAI Responses](https://docs.pipecat.ai/api-reference/server/services/llm/openai-responses.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [OpenRouter](https://docs.pipecat.ai/api-reference/server/services/llm/openrouter.md) | `uv add "pipecat-ai[openrouter]"` | Pipecat |
| [Perplexity](https://docs.pipecat.ai/api-reference/server/services/llm/perplexity.md) | `uv add "pipecat-ai[perplexity]"` | Pipecat |
| [Qwen](https://docs.pipecat.ai/api-reference/server/services/llm/qwen.md) | `uv add "pipecat-ai[qwen]"` | Pipecat |
| [SambaNova](https://docs.pipecat.ai/api-reference/server/services/llm/sambanova.md) | `uv add "pipecat-ai[sambanova]"` | Pipecat |
| [Sarvam](https://docs.pipecat.ai/api-reference/server/services/llm/sarvam.md) | `uv add "pipecat-ai[sarvam]"` | Pipecat |
| [Simplismart](https://docs.pipecat.ai/api-reference/server/services/llm/simplismart.md) | `uv add pipecat-simplismart` | Community |
| [Smallest AI](https://docs.pipecat.ai/api-reference/server/services/llm/smallest.md) | `uv add "pipecat-ai[smallest]"` | Pipecat |
| [Sprag](https://docs.pipecat.ai/api-reference/server/services/llm/sprag.md) | `uv add pipecat-sprag` | Community |
| [Together AI](https://docs.pipecat.ai/api-reference/server/services/llm/together.md) | `uv add "pipecat-ai[together]"` | Pipecat |

## Memory

Memory services can be used to store and retrieve conversations.

| Service | Setup | Maintainer |
| - | - | - |
| [mem0](https://docs.pipecat.ai/api-reference/server/services/memory/mem0.md) | `uv add "pipecat-ai[mem0]"` | Pipecat |
| [Harny](https://docs.pipecat.ai/api-reference/server/services/memory/harny.md) | `uv add pipecat-harny` | Community |
| [Memcode](https://docs.pipecat.ai/api-reference/server/services/memory/memcode.md) | `uv add pipecat-memcode` | Community |
| [MemorySync](https://docs.pipecat.ai/api-reference/server/services/memory/memorysync.md) | `uv add pipecat-memorysync` | Community |
| [Ormem](https://docs.pipecat.ai/api-reference/server/services/memory/ormem.md) | `uv add pipecat-ormem` | Community |
| [Synap](https://docs.pipecat.ai/api-reference/server/services/memory/synap.md) | `uv add maximem-synap-pipecat` | Community |

## Perception

Perception producers read how the user spoke each turn, such as their emotion or hesitation, and pass it to the LLM with their words. They are part of [expressive conversation](https://docs.pipecat.ai/api-reference/server/expressive/overview.md). A [`PerceptionReader`](https://docs.pipecat.ai/api-reference/server/expressive/overview#perceptionreader) can also use any [classifier](#classifiers) that hears audio, such as Hume Audio, as a source.

| Service | Reads | Setup | Maintainer |
| - | - | - | - |
| [Behavioral Signals](https://docs.pipecat.ai/api-reference/server/expressive/behavioral-signals.md) | Audio | `uv add pipecat-behavioralsignals` | Community |
| [Pipecat Tone](https://docs.pipecat.ai/api-reference/server/expressive/pipecat-tone.md) | Words | `uv add "pipecat-ai[expressivity]"` | Pipecat |
| [Pipecat Voice Reader](https://docs.pipecat.ai/api-reference/server/expressive/pipecat-voice.md) | Audio | `uv add "pipecat-ai[expressivity]"` | Pipecat |

## Realtime LLM

Realtime LLMs (speech-to-speech) are multi-modal models that take in audio, video, or text and output audio or text in real time.

| Service | Setup | Maintainer |
| - | - | - |
| [AGI One Realtime](https://docs.pipecat.ai/api-reference/server/services/s2s/agione-realtime.md) | `uv add "pipecat-ai[openai]"` | Community |
| [AWS Nova Sonic](https://docs.pipecat.ai/api-reference/server/services/s2s/aws.md) | `uv add "pipecat-ai[aws-nova-sonic]"` | Pipecat |
| [Azure Voice Live](https://docs.pipecat.ai/api-reference/server/services/s2s/azure-voice-live.md) | `uv add "pipecat-ai[azure]"` | Pipecat |
| [Boson Higgs Realtime](https://docs.pipecat.ai/api-reference/server/services/s2s/boson.md) | `uv add pipecat-boson` | Community |
| [Gemini Live](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Gemini Live Vertex AI](https://docs.pipecat.ai/api-reference/server/services/s2s/gemini-live-vertex.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Grok Voice Agent](https://docs.pipecat.ai/api-reference/server/services/s2s/grok.md) | `uv add "pipecat-ai[grok]"` | Pipecat |
| [Inworld Realtime](https://docs.pipecat.ai/api-reference/server/services/s2s/inworld.md) | `uv add "pipecat-ai[inworld]"` | Pipecat |
| [OpenAI GPT-Live](https://docs.pipecat.ai/api-reference/server/services/s2s/openai-live.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [OpenAI Realtime](https://docs.pipecat.ai/api-reference/server/services/s2s/openai.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [PolyAI Dialog-RSN-1](https://docs.pipecat.ai/api-reference/server/services/s2s/polyai.md) | `uv add "pipecat-ai[openai]"` | Community |
| [Rime Realtime](https://docs.pipecat.ai/api-reference/server/services/s2s/rime.md) | `uv add "pipecat-ai[rime]"` | Pipecat |
| [Sophon-Realtime](https://docs.pipecat.ai/api-reference/server/services/s2s/sophon-realtime.md) | `uv add "pipecat-ai[openai]"` | Community |
| [ThunderPhone](https://docs.pipecat.ai/api-reference/server/services/s2s/thunderphone.md) | `uv add pipecat-thunderphone` | Community |
| [Ultravox](https://docs.pipecat.ai/api-reference/server/services/s2s/ultravox.md) | `uv add "pipecat-ai[ultravox]"` | Pipecat |
| [Zoom AI Voice Agent](https://docs.pipecat.ai/api-reference/server/services/s2s/zoom-ai.md) | `uv add "pipecat-ai[zoom-ai]"` | Pipecat |

## Serializers

Serializers convert between frames and media streams, enabling real-time communication over a websocket.

| Service | Setup | Maintainer |
| - | - | - |
| [Acefone](https://docs.pipecat.ai/api-reference/server/services/serializers/acefone.md) | `uv add pipecat-acefone` | Community |
| [Asterisk](https://docs.pipecat.ai/api-reference/server/services/serializers/asterisk.md) | `uv add pipecat-asterisk` | Community |
| [AwaazAI](https://docs.pipecat.ai/api-reference/server/services/serializers/awaazai.md) | `uv add pipecat-awaazai` | Community |
| [Bandwidth](https://docs.pipecat.ai/api-reference/server/services/serializers/bandwidth.md) | `uv add pipecat-bandwidth` | Community |
| [didlogic](https://docs.pipecat.ai/api-reference/server/services/serializers/didlogic.md) | `uv add pipecat-didlogic` | Community |
| [Exotel](https://docs.pipecat.ai/api-reference/server/services/serializers/exotel.md) | Built in | Pipecat |
| [FreeSWITCH](https://docs.pipecat.ai/api-reference/server/services/serializers/freeswitch.md) | `uv add pipecat-freeswitch` | Community |
| [Genesys](https://docs.pipecat.ai/api-reference/server/services/serializers/genesys.md) | Built in | Pipecat |
| [jambonz](https://docs.pipecat.ai/api-reference/server/services/serializers/jambonz.md) | Built in | Pipecat |
| [Plivo](https://docs.pipecat.ai/api-reference/server/services/serializers/plivo.md) | Built in | Pipecat |
| [SIPhon](https://docs.pipecat.ai/api-reference/server/services/serializers/siphon.md) | `uv add pipecat-siphon` | Community |
| [Telnyx](https://docs.pipecat.ai/api-reference/server/services/serializers/telnyx.md) | Built in | Pipecat |
| [Twilio](https://docs.pipecat.ai/api-reference/server/services/serializers/twilio.md) | Built in | Pipecat |
| [Vobiz](https://docs.pipecat.ai/api-reference/server/services/serializers/vobiz.md) | `uv add pipecat-vobiz` | Community |
| [Vonage](https://docs.pipecat.ai/api-reference/server/services/serializers/vonage.md) | Built in | Pipecat |
| [Wavix](https://docs.pipecat.ai/api-reference/server/services/serializers/wavix.md) | `uv add pipecat-wavix` | Community |

## Speech-to-Text

Speech-to-Text services receive and audio input and output transcriptions.

| Service | Setup | Maintainer |
| - | - | - |
| [.wave](https://docs.pipecat.ai/api-reference/server/services/stt/dotwave.md) | `uv add pipecat-dotwave` | Community |
| [AirCaps AI](https://docs.pipecat.ai/api-reference/server/services/stt/aircaps.md) | `uv add pipecat-aircaps` | Community |
| [AssemblyAI](https://docs.pipecat.ai/api-reference/server/services/stt/assemblyai.md) | `uv add "pipecat-ai[assemblyai]"` | Pipecat |
| [Audrey (p99lab)](https://docs.pipecat.ai/api-reference/server/services/stt/p99lab.md) | `uv pip install git+https://github.com/P99Lab/pipecat-p99lab.git` | Community |
| [AWS Transcribe](https://docs.pipecat.ai/api-reference/server/services/stt/aws.md) | `uv add "pipecat-ai[aws]"` | Pipecat |
| [Azure](https://docs.pipecat.ai/api-reference/server/services/stt/azure.md) | `uv add "pipecat-ai[azure]"` | Pipecat |
| [Bodhan](https://docs.pipecat.ai/api-reference/server/services/stt/bodhan.md) | `uv add pipecat-bodhan-stt` | Community |
| [Cartesia](https://docs.pipecat.ai/api-reference/server/services/stt/cartesia.md) | `uv add "pipecat-ai[cartesia]"` | Pipecat |
| [Chariot](https://docs.pipecat.ai/api-reference/server/services/stt/chariot.md) | `uv add pipecat-chariot` | Community |
| [ConvoZen](https://docs.pipecat.ai/api-reference/server/services/stt/convozen.md) | `uv add pipecat-convozen` | Community |
| [Deepdub](https://docs.pipecat.ai/api-reference/server/services/stt/deepdub.md) | `uv add pipecat-deepdub` | Community |
| [deAPI](https://docs.pipecat.ai/api-reference/server/services/stt/deapi.md) | `uv add pipecat-deapi` | Community |
| [Deepgram](https://docs.pipecat.ai/api-reference/server/services/stt/deepgram.md) | `uv add "pipecat-ai[deepgram]"` | Pipecat |
| [ElevenLabs](https://docs.pipecat.ai/api-reference/server/services/stt/elevenlabs.md) | `uv add "pipecat-ai[elevenlabs]"` | Pipecat |
| [Fal Wizper](https://docs.pipecat.ai/api-reference/server/services/stt/fal.md) | `uv add "pipecat-ai[fal]"` | Pipecat |
| [Floe](https://docs.pipecat.ai/api-reference/server/services/stt/floe.md) | `uv add pipecat-floe` | Community |
| [FunASR](https://docs.pipecat.ai/api-reference/server/services/stt/funasr.md) | `uv add "pipecat-ai[funasr]"` | Pipecat |
| [Giggy](https://docs.pipecat.ai/api-reference/server/services/stt/giggy.md) | `uv add "pipecat-giggy>=0.2.0"` | Community |
| [Gladia](https://docs.pipecat.ai/api-reference/server/services/stt/gladia.md) | `uv add "pipecat-ai[gladia]"` | Pipecat |
| [Gnani](https://docs.pipecat.ai/api-reference/server/services/stt/gnani.md) | `uv add pipecat-gnani` | Community |
| [Google](https://docs.pipecat.ai/api-reference/server/services/stt/google.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Gradium](https://docs.pipecat.ai/api-reference/server/services/stt/gradium.md) | `uv add "pipecat-ai[gradium]"` | Pipecat |
| [Groq (Whisper)](https://docs.pipecat.ai/api-reference/server/services/stt/groq.md) | `uv add "pipecat-ai[groq]"` | Pipecat |
| [Hakim](https://docs.pipecat.ai/api-reference/server/services/stt/hakim.md) | `uv pip install git+https://github.com/tryHakimAI/hakim-pipecat.git` | Community |
| [Lokutor](https://docs.pipecat.ai/api-reference/server/services/stt/lokutor.md) | `uv add pipecat-lokutor` | Community |
| [Meta](https://docs.pipecat.ai/api-reference/server/services/stt/meta.md) | `uv add "pipecat-ai[meta]"` | Pipecat |
| [Mistral](https://docs.pipecat.ai/api-reference/server/services/stt/mistral.md) | `uv add "pipecat-ai[mistral]"` | Pipecat |
| [Moonshine](https://docs.pipecat.ai/api-reference/server/services/stt/moonshine.md) | `uv add "pipecat-ai[moonshine]"` | Pipecat |
| [NVIDIA](https://docs.pipecat.ai/api-reference/server/services/stt/nvidia.md) | `uv add "pipecat-ai[nvidia]"` | Pipecat |
| [OpenAI](https://docs.pipecat.ai/api-reference/server/services/stt/openai.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [Oruk](https://docs.pipecat.ai/api-reference/server/services/stt/oruk.md) | `uv add "pipecat-oruk==0.1.0rc1"` | Community |
| [PyAI Hear](https://docs.pipecat.ai/api-reference/server/services/stt/pyai.md) | `uv add pipecat-pyai==0.1.5` | Community |
| [Quickdial](https://docs.pipecat.ai/api-reference/server/services/stt/quickdial.md) | `uv add pipecat-quickdial` | Community |
| [Rime](https://docs.pipecat.ai/api-reference/server/services/stt/rime.md) | `uv add "pipecat-ai[rime]"` | Pipecat |
| [Ringg AI](https://docs.pipecat.ai/api-reference/server/services/stt/ringg.md) | `uv pip install git+https://github.com/Stonkr/pipecat-ringg.git` | Community |
| [RTZR](https://docs.pipecat.ai/api-reference/server/services/stt/rtzr.md) | `uv add pipecat-rtzr` | Community |
| [Saidwire](https://docs.pipecat.ai/api-reference/server/services/stt/saidwire.md) | `uv add pipecat-saidwire` | Community |
| [Sarvam](https://docs.pipecat.ai/api-reference/server/services/stt/sarvam.md) | `uv add "pipecat-ai[sarvam]"` | Pipecat |
| [Simplismart](https://docs.pipecat.ai/api-reference/server/services/stt/simplismart.md) | `uv add pipecat-simplismart` | Community |
| [SLNG](https://docs.pipecat.ai/api-reference/server/services/stt/slng.md) | `uv add pipecat-slng` | Community |
| [Smallest](https://docs.pipecat.ai/api-reference/server/services/stt/smallest.md) | `uv add "pipecat-ai[smallest]"` | Pipecat |
| [Soniox](https://docs.pipecat.ai/api-reference/server/services/stt/soniox.md) | `uv add "pipecat-ai[soniox]"` | Pipecat |
| [Speechmatics](https://docs.pipecat.ai/api-reference/server/services/stt/speechmatics.md) | `uv add "pipecat-ai[speechmatics]"` | Pipecat |
| [Sprag](https://docs.pipecat.ai/api-reference/server/services/stt/sprag.md) | `uv add pipecat-sprag` | Community |
| [Together AI](https://docs.pipecat.ai/api-reference/server/services/stt/together.md) | `uv add "pipecat-ai[together]"` | Pipecat |
| [Uplift AI](https://docs.pipecat.ai/api-reference/server/services/stt/upliftai.md) | `uv pip install git+https://github.com/havkerboi123/pipecat-upliftai-stt.git` | Community |
| [Whisper](https://docs.pipecat.ai/api-reference/server/services/stt/whisper.md) | `uv add "pipecat-ai[whisper]"` | Pipecat |
| [xAI](https://docs.pipecat.ai/api-reference/server/services/stt/xai.md) | `uv add "pipecat-ai[xai]"` | Pipecat |
| [Zoom AI](https://docs.pipecat.ai/api-reference/server/services/stt/zoom-ai.md) | `uv add "pipecat-ai[zoom-ai]"` | Pipecat |

## Text-to-Speech

Text-to-Speech services receive text input and output audio streams or chunks.

For the services and models that perform expression tags, such as laughter or a warm delivery, see [Expressive TTS Services](https://docs.pipecat.ai/api-reference/server/expressive/tts-services.md).

| Service | Setup | Maintainer |
| - | - | - |
| [AssemblyAI](https://docs.pipecat.ai/api-reference/server/services/tts/assemblyai.md) | `uv add "pipecat-ai[assemblyai]"` | Pipecat |
| [Async](https://docs.pipecat.ai/api-reference/server/services/tts/asyncai.md) | `uv add "pipecat-ai[asyncai]"` | Pipecat |
| [AWS Polly](https://docs.pipecat.ai/api-reference/server/services/tts/aws.md) | `uv add "pipecat-ai[aws]"` | Pipecat |
| [Azure](https://docs.pipecat.ai/api-reference/server/services/tts/azure.md) | `uv add "pipecat-ai[azure]"` | Pipecat |
| [Bland](https://docs.pipecat.ai/api-reference/server/services/tts/bland.md) | `uv add "pipecat-ai[bland]"` | Pipecat |
| [Bodhan](https://docs.pipecat.ai/api-reference/server/services/tts/bodhan.md) | `uv add pipecat-bodhan-tts` | Community |
| [Camb AI](https://docs.pipecat.ai/api-reference/server/services/tts/camb.md) | `uv add "pipecat-ai[camb]"` | Pipecat |
| [Cartesia](https://docs.pipecat.ai/api-reference/server/services/tts/cartesia.md) | `uv add "pipecat-ai[cartesia]"` | Pipecat |
| [Chariot](https://docs.pipecat.ai/api-reference/server/services/tts/chariot.md) | `uv add pipecat-chariot` | Community |
| [ConvoZen](https://docs.pipecat.ai/api-reference/server/services/tts/convozen.md) | `uv add pipecat-convozen` | Community |
| [Deepdub](https://docs.pipecat.ai/api-reference/server/services/tts/deepdub.md) | `uv add pipecat-deepdub` | Community |
| [deAPI](https://docs.pipecat.ai/api-reference/server/services/tts/deapi.md) | `uv add pipecat-deapi` | Community |
| [Deepgram](https://docs.pipecat.ai/api-reference/server/services/tts/deepgram.md) | `uv add "pipecat-ai[deepgram]"` | Pipecat |
| [ElevenLabs](https://docs.pipecat.ai/api-reference/server/services/tts/elevenlabs.md) | `uv add "pipecat-ai[elevenlabs]"` | Pipecat |
| [Fish](https://docs.pipecat.ai/api-reference/server/services/tts/fish.md) | `uv add "pipecat-ai[fish]"` | Pipecat |
| [Floe](https://docs.pipecat.ai/api-reference/server/services/tts/floe.md) | `uv add pipecat-floe` | Community |
| [Gandr](https://docs.pipecat.ai/api-reference/server/services/tts/gandr.md) | `uv add pipecat-gandr` | Community |
| [Gnani](https://docs.pipecat.ai/api-reference/server/services/tts/gnani.md) | `uv add pipecat-gnani` | Community |
| [Giggy](https://docs.pipecat.ai/api-reference/server/services/tts/giggy.md) | `uv add pipecat-giggy` | Community |
| [GMI Cloud](https://docs.pipecat.ai/api-reference/server/services/tts/gmicloud.md) | `uv add pipecat-gmicloud` | Community |
| [Google](https://docs.pipecat.ai/api-reference/server/services/tts/google.md) | `uv add "pipecat-ai[google]"` | Pipecat |
| [Gradium](https://docs.pipecat.ai/api-reference/server/services/tts/gradium.md) | `uv add "pipecat-ai[gradium]"` | Pipecat |
| [Groq](https://docs.pipecat.ai/api-reference/server/services/tts/groq.md) | `uv add "pipecat-ai[groq]"` | Pipecat |
| [Hakim](https://docs.pipecat.ai/api-reference/server/services/tts/hakim.md) | `uv pip install git+https://github.com/tryHakimAI/hakim-pipecat.git` | Community |
| [HeyGen](https://docs.pipecat.ai/api-reference/server/services/tts/heygen.md) | No dependencies required | Pipecat |
| [Inworld](https://docs.pipecat.ai/api-reference/server/services/tts/inworld.md) | `uv add "pipecat-ai[inworld]"` | Pipecat |
| [Kalpa](https://docs.pipecat.ai/api-reference/server/services/tts/kalpa.md) | `uv add pipecat-kalpa` | Community |
| [Kokoro](https://docs.pipecat.ai/api-reference/server/services/tts/kokoro.md) | `uv add "pipecat-ai[kokoro]"` | Pipecat |
| [Lokutor](https://docs.pipecat.ai/api-reference/server/services/tts/lokutor.md) | `uv add pipecat-lokutor` | Community |
| [Maya](https://docs.pipecat.ai/api-reference/server/services/tts/maya.md) | `uv add "pipecat-maya @ git+https://github.com/MayaResearch/pipecat-maya.git@v0.1.0"` | Community |
| [MiniMax](https://docs.pipecat.ai/api-reference/server/services/tts/minimax.md) | No dependencies required | Pipecat |
| [Mirai](https://docs.pipecat.ai/api-reference/server/services/tts/mirai.md) | `uv add pipecat-mirai` | Community |
| [Mistral](https://docs.pipecat.ai/api-reference/server/services/tts/mistral.md) | `uv add "pipecat-ai[mistral]"` | Pipecat |
| [Murf AI](https://docs.pipecat.ai/api-reference/server/services/tts/murf.md) | `uv add pipecat-murf-tts` | Community |
| [Neuphonic](https://docs.pipecat.ai/api-reference/server/services/tts/neuphonic.md) | `uv add "pipecat-ai[neuphonic]"` | Pipecat |
| [NVIDIA](https://docs.pipecat.ai/api-reference/server/services/tts/nvidia.md) | `uv add "pipecat-ai[nvidia]"` | Pipecat |
| [OpenAI](https://docs.pipecat.ai/api-reference/server/services/tts/openai.md) | `uv add "pipecat-ai[openai]"` | Pipecat |
| [Pipecat TTS Cache](https://docs.pipecat.ai/api-reference/server/services/tts/tts-cache.md) | `uv add pipecat-tts-cache` | Community |
| [Piper](https://docs.pipecat.ai/api-reference/server/services/tts/piper.md) | `uv add "pipecat-ai[piper]"` | Pipecat |
| [Plivo](https://docs.pipecat.ai/api-reference/server/services/tts/plivo.md) | `uv add "pipecat-ai[plivo]"` | Pipecat |
| [Pocket TTS](https://docs.pipecat.ai/api-reference/server/services/tts/pocket-tts.md) | `uv add "pipecat-ai[pocket-tts]"` | Pipecat |
| [ReadAloud](https://docs.pipecat.ai/api-reference/server/services/tts/readaloud.md) | `uv add pipecat-readaloud` | Community |
| [ResembleAI](https://docs.pipecat.ai/api-reference/server/services/tts/resembleai.md) | `uv add "pipecat-ai[resembleai]"` | Pipecat |
| [Respeecher](https://docs.pipecat.ai/api-reference/server/services/tts/respeecher.md) | `uv add pipecat-respeecher` | Community |
| [PyAI Speak](https://docs.pipecat.ai/api-reference/server/services/tts/pyai.md) | `uv add pipecat-pyai==0.1.5` | Community |
| [Quickdial](https://docs.pipecat.ai/api-reference/server/services/tts/quickdial.md) | `uv add pipecat-quickdial` | Community |
| [Rime](https://docs.pipecat.ai/api-reference/server/services/tts/rime.md) | `uv add "pipecat-ai[rime]"` | Pipecat |
| [Rumik AI](https://docs.pipecat.ai/api-reference/server/services/tts/rumik.md) | `uv add pipecat-rumik` | Community |
| [Sarvam](https://docs.pipecat.ai/api-reference/server/services/tts/sarvam.md) | `uv add "pipecat-ai[sarvam]"` | Pipecat |
| [SILMA AI](https://docs.pipecat.ai/api-reference/server/services/tts/silma.md) | `uv add pipecat-silma` | Community |
| [Simplismart](https://docs.pipecat.ai/api-reference/server/services/tts/simplismart.md) | `uv add pipecat-simplismart` | Community |
| [SLNG](https://docs.pipecat.ai/api-reference/server/services/tts/slng.md) | `uv add pipecat-slng` | Community |
| [Smallest AI](https://docs.pipecat.ai/api-reference/server/services/tts/smallest.md) | `uv add "pipecat-ai[smallest]"` | Pipecat |
| [SonexLabs](https://docs.pipecat.ai/api-reference/server/services/tts/sonex.md) | `uv add pipecat-sonex` | Community |
| [Soniox](https://docs.pipecat.ai/api-reference/server/services/tts/soniox.md) | `uv add "pipecat-ai[soniox]"` | Pipecat |
| [Speechify](https://docs.pipecat.ai/api-reference/server/services/tts/speechify.md) | `uv add "pipecat-ai[speechify]"` | Pipecat |
| [Speechmatics](https://docs.pipecat.ai/api-reference/server/services/tts/speechmatics.md) | `uv add "pipecat-ai[speechmatics]"` | Pipecat |
| [Sprag](https://docs.pipecat.ai/api-reference/server/services/tts/sprag.md) | `uv add pipecat-sprag` | Community |
| [Supertonic](https://docs.pipecat.ai/api-reference/server/services/tts/supertonic.md) | `uv add pipecat-supertonic` | Community |
| [Together AI](https://docs.pipecat.ai/api-reference/server/services/tts/together.md) | `uv add "pipecat-ai[together]"` | Pipecat |
| [Typecast](https://docs.pipecat.ai/api-reference/server/services/tts/typecast.md) | `uv add pipecat-ai-typecast` | Community |
| [Uplift AI](https://docs.pipecat.ai/api-reference/server/services/tts/upliftai.md) | `uv pip install git+https://github.com/havkerboi123/pipecat-upliftai-tts.git` | Community |
| [Vakyam AI](https://docs.pipecat.ai/api-reference/server/services/tts/vakyam.md) | `uv add pipecat-vakyam` | Community |
| [Vartaloop](https://docs.pipecat.ai/api-reference/server/services/tts/vartaloop.md) | `uv add "pipecat-vartaloop @ git+https://github.com/vartalaap-si/pipecat-vartaloop.git@v0.1.0"` | Community |
| [Voice.ai](https://docs.pipecat.ai/api-reference/server/services/tts/voiceai.md) | `uv pip install git+https://github.com/voice-ai/voice-ai-pipecat-tts.git` | Community |
| [xAI](https://docs.pipecat.ai/api-reference/server/services/tts/xai.md) | `uv add "pipecat-ai[xai]"` | Pipecat |
| [XTTS](https://docs.pipecat.ai/api-reference/server/services/tts/xtts.md) (deprecated) | No dependencies required | Pipecat |
| [XTTS-vLLM](https://docs.pipecat.ai/api-reference/server/services/tts/xtts-vllm.md) | `uv add pipecat-xtts-vllm` | Community |
| [Zoom AI](https://docs.pipecat.ai/api-reference/server/services/tts/zoom-ai.md) | `uv add "pipecat-ai[zoom-ai]"` | Pipecat |

## Translation

Translation services enable real-time speech-to-speech and speech-to-text translation.

| Service | Setup | Maintainer |
| - | - | - |
| [Pinch](https://docs.pipecat.ai/api-reference/server/services/translation/pinch.md) | `uv add pipecat-plugins-pinch` | Community |

## Transports

Transports exchange audio and video streams between the user and bot.

| Service | Setup | Maintainer |
| - | - | - |
| [Beyond Presence](https://docs.pipecat.ai/api-reference/server/services/transport/beyond-presence.md) | `uv add pipecat-ai-bey` | Community |
| [Daily](https://docs.pipecat.ai/api-reference/server/services/transport/daily.md) | `uv add "pipecat-ai[daily]"` | Pipecat |
| [FastAPI WebSocket](https://docs.pipecat.ai/api-reference/server/services/transport/fastapi-websocket.md) | `uv add "pipecat-ai[websocket]"` | Pipecat |
| [HeyGen](https://docs.pipecat.ai/api-reference/server/services/transport/heygen.md) | `uv add "pipecat-ai[heygen]"` | Pipecat |
| [LemonSlice](https://docs.pipecat.ai/api-reference/server/services/transport/lemonslice.md) | `uv add "pipecat-ai[lemonslice]"` | Pipecat |
| [LiveKit](https://docs.pipecat.ai/api-reference/server/services/transport/livekit.md) | `uv add "pipecat-ai[livekit]"` | Pipecat |
| [MCP](https://docs.pipecat.ai/api-reference/server/services/transport/mcp.md) | `uv add pipecat-mcp-transport` | Community |
| [SIP](https://docs.pipecat.ai/api-reference/server/services/transport/sip.md) | `uv add "pipecat-ai[sip]"` | Pipecat |
| [SmallWebRTC](https://docs.pipecat.ai/api-reference/server/services/transport/small-webrtc.md) | `uv add "pipecat-ai[webrtc]"` | Pipecat |
| [Tavus](https://docs.pipecat.ai/api-reference/server/services/transport/tavus.md) | `uv add "pipecat-ai[tavus]"` | Pipecat |
| [Vonage Video Connector](https://docs.pipecat.ai/api-reference/server/services/transport/vonage.md) | `uv add "pipecat-ai[vonage-video-connector]"` | Pipecat |
| [WebSocket](https://docs.pipecat.ai/api-reference/server/services/transport/websocket-server.md) | `uv add "pipecat-ai[websocket]"` | Pipecat |
| [WhatsApp](https://docs.pipecat.ai/api-reference/server/services/transport/whatsapp.md) | `uv add "pipecat-ai[webrtc]"` | Pipecat |

## Turn Detection

Turn detection models decide when the user has finished speaking.

| Service | Setup | Maintainer |
| - | - | - |
| [Alkove](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/alkove-turn.md) | `uv add pipecat-alkove` | Community |
| [Krisp VIVA Turn](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/krisp-viva-turn.md) | [Install the Krisp SDK](https://docs.pipecat.ai/pipecat/features/krisp-viva.md) | Pipecat |
| [Marimba](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/marimba-turn.md) | `uv add "marimba-audio[pipecat]"` | Community |
| [Smart Turn](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/smart-turn-overview.md) | Built in | Pipecat |
| [turn-1-mini](https://docs.pipecat.ai/api-reference/server/utilities/turn-detection/turn-1-mini.md) | `uv pip install git+https://github.com/P99Lab/pipecat-p99lab` | Community |

## VAD

VAD services analyze audio input to detect when a user starts and stops speaking.

| Service | Setup | Maintainer |
| - | - | - |
| [ai-coustics Quail](https://docs.pipecat.ai/api-reference/server/services/vad/aic-quail-vad-analyzer.md) | `uv add "pipecat-ai[aic]"` | Pipecat |
| [Alkove](https://docs.pipecat.ai/api-reference/server/services/vad/alkove-vad.md) | `uv add pipecat-alkove` | Community |
| [FIRE RED VAD](https://docs.pipecat.ai/api-reference/server/services/vad/fire-vad.md) | `uv add pipecat-firered-vad` | Community |
| [Krisp VIVA](https://docs.pipecat.ai/api-reference/server/services/vad/krisp-viva-vad-analyzer.md) | [Install the Krisp SDK](https://docs.pipecat.ai/pipecat/features/krisp-viva.md) | Pipecat |
| [Silero](https://docs.pipecat.ai/api-reference/server/services/vad/silero-vad-analyzer.md) | Built in | Pipecat |
| [TEN VAD](https://docs.pipecat.ai/api-reference/server/services/vad/ten-vad.md) | `uv add pipecat-ten-vad` | Community |

## Video

Video services enable you to build an avatar where audio and video are synchronized.

| Service | Setup | Maintainer |
| - | - | - |
| [Akapulu Labs](https://docs.pipecat.ai/api-reference/server/services/video/akapulu.md) | `uv add pipecat-akapulu` | Community |
| [Anam](https://docs.pipecat.ai/api-reference/server/services/video/anam.md) | `uv add pipecat-anam` | Community |
| [bitHuman](https://docs.pipecat.ai/api-reference/server/services/video/bithuman.md) | `uv add pipecat-bithuman` | Community |
| [ChatFX Avatar](https://docs.pipecat.ai/api-reference/server/services/video/chatfx.md) | `uv add pipecat-chatfx` | Community |
| [HeyGen](https://docs.pipecat.ai/api-reference/server/services/video/heygen.md) | `uv add "pipecat-ai[heygen]"` | Pipecat |
| [MeshLite](https://docs.pipecat.ai/api-reference/server/services/video/meshlite.md) | `uv add pipecat-meshlite` | Community |
| [Ojin](https://docs.pipecat.ai/api-reference/server/services/video/ojin.md) | `uv add pipecat-ojin` | Community |
| [Protoface](https://docs.pipecat.ai/api-reference/server/services/video/protoface.md) | `uv add pipecat-protoface` | Community |
| [Simli](https://docs.pipecat.ai/api-reference/server/services/video/simli.md) | `uv add "pipecat-ai[simli]"` | Pipecat |
| [SpatialReal](https://docs.pipecat.ai/api-reference/server/services/video/spatialreal.md) | `uv add pipecat-spatialreal` | Community |
| [Stork Live](https://docs.pipecat.ai/api-reference/server/services/video/stork.md) | `uv add pipecat-stork` | Community |
| [Talksign](https://docs.pipecat.ai/api-reference/server/services/video/talksign.md) | `uv add pipecat-talksign` | Community |
| [Tavus](https://docs.pipecat.ai/api-reference/server/services/video/tavus.md) | `uv add "pipecat-ai[tavus]"` | Pipecat |

## Vision

Vision services receive a streaming video input and output text describing the video input.

| Service | Setup | Maintainer |
| - | - | - |
| [Moondream](https://docs.pipecat.ai/api-reference/server/services/vision/moondream.md) | `uv add "pipecat-ai[moondream]"` | Pipecat |
| [SmolVLM](https://docs.pipecat.ai/api-reference/server/services/vision/smolvlm.md) | `uv add pipecat-smolvlm` | Community |


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.