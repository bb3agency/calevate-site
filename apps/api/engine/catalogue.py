"""The voices an engine speaks, in our vocabulary (D-687).

`VoiceEngine.list_voices` answers a different question: which voices of OUR catalogue the
engine accepts. The reads and writes here are kept off that Protocol, so its contract is
unchanged for every adapter.

Nothing vendor-shaped crosses: ids and labels are opaque data.

Two kinds of voice an engine may host (D-687):

* `engine` — the engine's own voices, including the ones our account cloned on it;
* `byok` — the voices of the voice provider whose key we installed on the engine
  (bring-your-own-key, voice only). Each agent says whether it speaks on that key (D-688).
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from calevate_shared.engine import ByokVoiceTuning
from pydantic import BaseModel, ConfigDict, Field

HostedVoiceSource = Literal["engine", "byok"]

#: The price band an engine files each of its own voices under, cheapest first. Every band is
#: stored so an operator sees the whole platform.
HostedVoiceBand = Literal["standard", "premium", "studio"]


class HostedVoice(BaseModel):
    """One voice an engine hosts, as its listing describes it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The engine's own id for the voice: what an agent is set to.
    voice_id: str
    label: str
    source: HostedVoiceSource
    #: Cloned by our account rather than taken from a shared catalogue.
    is_custom: bool = False
    #: The language or accent the listing names, as a tag (`hi`, `en-IN`), when it names one.
    language: str | None = None
    description: str | None = None
    #: A sample clip the listing links to, when it has one. Fetched server-side only.
    sample_url: str | None = None
    #: The engine's price band for one of its own voices; None for a `byok` voice, which is
    #: priced by its own source.
    band: HostedVoiceBand | None = None
    #: The provider's word for the voice's gender, when its listing gives one (an own-key
    #: listing does; the engine's own does not). Shown to an operator as written.
    gender: str | None = None


class HostedVoiceListing(BaseModel):
    voices: list[HostedVoice] = Field(default_factory=list)
    #: The voice provider behind a `byok` listing (`cartesia`), None for `engine` voices.
    provider: str | None = None
    #: Voices the engine listed in a band we do not read, counted by the engine's own word.
    #: They cannot be priced, so they are not in `voices`, but the operator is told they
    #: exist rather than having them vanish (a renamed or newly added band would otherwise
    #: read as the engine listing nothing in it).
    unread_bands: dict[str, int] = Field(default_factory=dict)
    #: False when the engine says the listing may be short (a provider slow to answer). A
    #: short listing names fewer voices than exist, so nothing it leaves out may be withdrawn.
    complete: bool = True


class VoiceCloneSample(BaseModel):
    """What a clone is made from. `consent_*` are the operator's attestations, sent as the
    engine's two required promises."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    filename: str
    content_type: str
    data: bytes
    name: str
    description: str | None = None
    language: str | None = None
    remove_noise: bool = True
    consent_own_voice: bool
    consent_no_impersonation: bool


class VoiceClone(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    clone_id: str
    voice_id: str
    label: str
    language: str | None = None
    #: A short-lived link to the clone's preview, or None.
    preview_url: str | None = None
    usable_on_agents: bool


class PreviewAudio(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    data: bytes
    content_type: str


class OwnVoiceKeyState(BaseModel):
    """A sub-account's own-keys (BYOK) state, as the engine reports it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool
    #: What the sub-account brings: `all`, `voice`, or None.
    scope: str | None
    #: The keys for `scope` are added and checked.
    complete: bool
    #: Whose keys calls run on: `own`, `developer` or `none`.
    using: str
    #: The voice provider installed, when there is one.
    voice_provider: str | None = None
    #: The language-model provider installed (`kind: llm`), when there is one (D-764).
    llm_provider: str | None = None
    #: The model that key runs by default, when one is set.
    llm_model: str | None = None
    #: The provider checked that key (`verifiedAt` present).
    llm_verified: bool = False

    @property
    def speaks_on_own_voice(self) -> bool:
        """Calls in this sub-account speak on its own voice key, and only the voice is ours."""
        return self.enabled and self.scope == "voice" and self.complete and self.using == "own"


@runtime_checkable
class HostsVoices(Protocol):
    """An adapter whose engine speaks voices it hosts, which an operator curates (D-687), and
    whose agents each say whether they speak on the account's own voice key (D-688)."""

    name: str

    async def list_hosted_voices(self) -> HostedVoiceListing: ...

    async def list_own_key_voices(self) -> HostedVoiceListing: ...

    async def preview_own_key_voice(
        self,
        *,
        voice_id: str,
        text: str | None,
        language: str | None,
        tuning: ByokVoiceTuning | None = None,
    ) -> PreviewAudio: ...

    async def create_voice_clone(self, sample: VoiceCloneSample) -> VoiceClone: ...

    async def find_voice_clone(self, voice_id: str) -> VoiceClone | None: ...

    async def delete_voice_clone(self, clone_id: str) -> int: ...

    async def own_key_state(self) -> OwnVoiceKeyState: ...

    async def install_own_voice_key(
        self, *, provider: str, api_key: str, model: str | None
    ) -> None: ...

    async def enable_own_voice_key(self) -> OwnVoiceKeyState: ...

    async def agent_own_voice_key(self, ref: str) -> bool | None: ...

    async def set_agent_own_voice_key(self, ref: str, *, on: bool) -> None: ...


__all__ = [
    "HostedVoice",
    "HostedVoiceBand",
    "HostedVoiceListing",
    "HostedVoiceSource",
    "HostsVoices",
    "OwnVoiceKeyState",
    "PreviewAudio",
    "VoiceClone",
    "VoiceCloneSample",
]
