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

# SoundfileMixer

> SoundfileMixer combines real-time Pipecat audio with sound files for background audio and effects.

## Overview

`SoundfileMixer` is an audio mixer that combines incoming audio with audio from files. It supports multiple audio file formats through the soundfile library and can handle runtime volume adjustments and sound switching.

> [!WARNING]
>
> `SoundfileMixer` does not resample sound files. Each file must already match
> the output transport's sample rate.

## Installation

No additional dependencies are required — `soundfile` is included in the base Pipecat installation.

## Sample Rate Requirements

Sound files must match the output transport's sample rate and be mono (single channel). If a file's sample rate doesn't match, the mixer skips it at load time and logs a warning:

```
Sound file office_ambience.wav has incorrect sample rate 44100 (should be 24000)
```

The bot otherwise runs normally, so the only symptom is that background audio never plays. If that happens, check your logs for `has incorrect sample rate` and convert the file to the transport's sample rate.

## Constructor Parameters

**sound\_files** `Mapping[str, str]` *required*

Dictionary mapping sound names to file paths. Files must be mono (single channel), and each file's sample rate must match the output transport's sample rate.

**default\_sound** `str` *required*

Name of the default sound to play (must be a key in sound\_files).

**volume** `float` (default: 0.4)

Initial volume for the mixed sound. Values typically range from 0.0 to 1.0, but can go higher.

**mixing** `bool` (default: true)

Whether mixing starts enabled. Toggle it at runtime with `MixerEnableFrame`.

**loop** `bool` (default: true)

Whether to loop the sound file when it reaches the end.

## Control Frames

**MixerUpdateSettingsFrame** `Frame`

Updates mixer settings at runtime

**properties**

**sound** `str`

Changes the current playing sound (must be a key in sound\_files)

**volume** `float`

Updates the mixing volume

**loop** `bool`

Updates whether the sound should loop

**MixerEnableFrame** `Frame`

Enables or disables the mixer

**properties**

**enable** `bool`

Whether mixing should be enabled

## Usage Example

```python theme={null}
# Initialize mixer with sound files
from pipecat.audio.mixers.soundfile_mixer import SoundfileMixer
from pipecat.frames.frames import MixerEnableFrame, MixerUpdateSettingsFrame
from pipecat.transports.daily.transport import DailyParams, DailyTransport

mixer = SoundfileMixer(
    sound_files={"office": "office_ambience.wav"},
    default_sound="office",
    volume=2.0,
)

# Add to transport
transport = DailyTransport(
    room_url,
    token,
    "Audio Bot",
    DailyParams(
        audio_out_enabled=True,
        audio_out_mixer=mixer,
    ),
)

# Control mixer at runtime
await worker.queue_frame(MixerUpdateSettingsFrame({"volume": 0.5}))
await worker.queue_frame(MixerEnableFrame(False))  # Disable mixing
await worker.queue_frame(MixerEnableFrame(True))   # Enable mixing
```

## Notes

* Supports any audio format that soundfile can read
* Sound files must be mono and match the output transport's sample rate — they are not resampled (see [Sample Rate Requirements](#sample-rate-requirements))
* Thread-safe for pipeline processing
* Can dynamically switch between multiple sound files
* Volume can be adjusted in real-time
* Mixing can be enabled/disabled on demand


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.