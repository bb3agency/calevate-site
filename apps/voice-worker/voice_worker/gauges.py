"""What Pipecat measured of each provider, for the call's report beside the loop's own timings.

The services time themselves when `PipelineParams.enable_metrics` and `enable_usage_metrics` are
on (`pipecat/fundamentals/metrics.md`) and push the figures as `MetricsFrame`s, which nothing read
before. An observer (`api-reference/server/utilities/observers/observer-pattern.md`) sees each one
once, wherever it is in the pipeline, without a stage of its own.

`TurnTiming` says where a caller's wait went, from their last sound; these say how long each
provider took to answer a request it was sent. A slow turn with a quick provider is our own
handling; a slow provider is theirs. The usage is Pipecat's own count of what `CallSpend` counts, to
check one against the other: a gap is a count one of them missed.

Sarvam's realtime hearing reports no time to first byte without a local VAD analyzer, which the loop
does not run (`pipecat/services/sarvam/stt.py:1083-1089`), so the hearing has `processing` only.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Final

from calevate_shared.voice_session import CallSpend, ServiceTiming
from pipecat.frames.frames import MetricsFrame
from pipecat.metrics.metrics import (
    LLMUsageMetricsData,
    ProcessingMetricsData,
    STTUsageMetricsData,
    TTFBMetricsData,
    TTSUsageMetricsData,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed

from voice_worker.latency import figures
from voice_worker.ledger import STAND_IN_VOICE
from voice_worker.manners import ProviderPart

#: The most measurements of one kind a call keeps; a long call's first ones are enough to judge by.
_KEPT: Final = 2000


class Gauges(BaseObserver):
    """Reads every `MetricsFrame` once, by the name of the service that sent it."""

    def __init__(self, parts: Mapping[str, ProviderPart]) -> None:
        super().__init__(observe_every_push=False)
        self._parts = dict(parts)
        self._seconds: dict[tuple[ProviderPart, str], list[float]] = defaultdict(list)
        self._spend = CallSpend()
        self._counted = False

    async def on_push_frame(self, data: FramePushed) -> None:
        if not isinstance(data.frame, MetricsFrame):
            return
        for metric in data.frame.data:
            part = self._parts.get(metric.processor)
            if part is None:
                continue
            if isinstance(metric, TTFBMetricsData):
                self._time(part, "ttfb", metric.value)
            elif isinstance(metric, ProcessingMetricsData):
                self._time(part, "processing", metric.value)
            elif isinstance(metric, LLMUsageMetricsData):
                tokens = metric.value
                self._spend.input_tokens += tokens.prompt_tokens
                self._spend.cached_input_tokens += tokens.cache_read_input_tokens or 0
                self._spend.output_tokens += tokens.completion_tokens
                self._counted = True
            elif isinstance(metric, TTSUsageMetricsData):
                if metric.processor == STAND_IN_VOICE:
                    self._spend.stand_in_characters += metric.value
                else:
                    self._spend.spoken_characters += metric.value
                self._counted = True
            elif isinstance(metric, STTUsageMetricsData):
                self._spend.heard_seconds += metric.value.audio_seconds
                self._counted = True

    def _time(self, part: ProviderPart, measure: str, seconds: float) -> None:
        # A metric started and never stopped comes as nothing; it says nothing of the provider.
        kept = self._seconds[(part, measure)]
        if seconds > 0 and len(kept) < _KEPT:
            kept.append(seconds)

    def timings(self) -> list[ServiceTiming]:
        out = []
        for (part, measure), seconds in sorted(self._seconds.items()):
            got = figures(round(value * 1000) for value in seconds)
            if got is None:
                continue
            out.append(
                ServiceTiming(
                    part=part,
                    measure="ttfb" if measure == "ttfb" else "processing",
                    count=got.n,
                    median_ms=round(got.median_ms),
                    p90_ms=round(got.p90_ms),
                    max_ms=got.max_ms,
                )
            )
        return out

    def spend(self) -> CallSpend | None:
        return self._spend.model_copy() if self._counted else None


__all__ = ["Gauges"]
