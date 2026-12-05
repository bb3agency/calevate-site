"""D-1092: no id, id marker or code word reaches a business owner in Pip's answer.

The model is stubbed at `chat.stream`, as `tests/assistant_vendor_identity_test.py` does, so
the loop, the identity filter and this filter are the real ones and the only fake is what
the model said. The answer below is the one an owner was shown on 2 Dec 2026.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence
from typing import Any, Final

import pytest

from apps.api.copilot import service
from apps.api.copilot.owner_egress import OwnerEgress, rewrite
from apps.api.copilot.schemas import CopilotAskIn, CopilotRealm
from apps.workers import chat

QUESTION: Final = (
    "Tell me about the campaign 'RytuKhata - Existing Customers app usage': why calls did "
    "not connect, what callers asked about, and who I should follow up."
)
SHIPPED: Final = (
    'Regarding follow-ups, you have two "hot" leads named Umesh '
    "([lead_id 01a1a686-e5b9-7b31-a8bd-801bd75548eb] and "
    "[lead_id 01a1d04b-9d80-7491-8fb7-62f3c5b047cf]) who have had multiple interactions, "
    "as well as several leads like Koneru Suresh babu, status call_back_booked."
)
_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def test_the_shipped_answer_loses_its_ids_and_keeps_its_sentence() -> None:
    out, count = rewrite(SHIPPED)
    assert not _UUID.search(out) and "lead_id" not in out and "[" not in out
    assert "named Umesh who have had multiple interactions" in out
    assert "call back booked" in out
    assert count == 3


@pytest.mark.parametrize("size", [1, 2, 5, 17, 64, 400])
def test_any_fragmenting_gives_the_same_answer(size: int) -> None:
    text = (SHIPPED + " Read [call_id 01a1d04b-9d80-7491-8fb7-62f3c5b047cf]; done. ") * 4
    egress = OwnerEgress()
    streamed = "".join(egress.feed(text[i : i + size]) for i in range(0, len(text), size))
    streamed += egress.close()
    assert streamed == rewrite(text)[0]
    assert egress.rewrites == rewrite(text)[1]


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("the lead (lead_id: 01a1a686-e5b9-7b31-a8bd-801bd75548eb).", "the lead."),
        ("campaign id 01a1a686-e5b9-7b31-a8bd-801bd75548eb is paused", "campaign is paused"),
        ("on [phone ••43] yesterday", "on (number ending 43) yesterday"),
        (
            'the line "Front desk" (inbound_line 01a1a686-e5b9-7b31-a8bd-801bd75548eb).',
            'the line "Front desk".',
        ),
        ("the question [question_key pricing_and_offers] again", "the question again"),
    ],
)
def test_each_marker_shape(said: str, shown: str) -> None:
    assert rewrite(said)[0] == shown


@pytest.mark.parametrize(
    "kept",
    [
        "Write to raju_k@example.com or open price_list.pdf.",
        "Your ID card and their Aadhaar are on file.",
        "Two leads are hot and one is interested.",
        "https://example.com/a_b/c",
    ],
)
def test_ordinary_owner_text_is_untouched(kept: str) -> None:
    assert rewrite(kept) == (kept, 0)


def _ask(realm: CopilotRealm) -> CopilotAskIn:
    route = "/c/sunrise/campaigns" if realm == "client" else "/admin/tenants"
    return CopilotAskIn.model_validate(
        {
            "screen": {"route": route, "title": "Campaigns", "realm": realm},
            "question": QUESTION,
            "fields": [],
        }
    )


@pytest.fixture
def azure_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "azure_openai_resource", "calevate-test", raising=False)
    monkeypatch.setattr(settings, "azure_openai_api_key", "k", raising=False)
    monkeypatch.setattr(settings, "azure_openai_deployment", "dep", raising=False)
    monkeypatch.setattr(settings, "sarvam_api_key", None, raising=False)


def _says(monkeypatch: pytest.MonkeyPatch, fragments: Sequence[str]) -> None:
    joined = "".join(fragments)

    def _stream(
        leg: chat.ChatLeg, messages: Sequence[Any], **kwargs: Any
    ) -> AsyncIterator[chat.StreamEvent]:
        async def _iterate() -> AsyncIterator[chat.StreamEvent]:
            for fragment in fragments:
                yield chat.StreamEvent(text=fragment)
            yield chat.StreamEvent(
                outcome=chat.ChatOutcome(
                    content=joined, tool_calls=(), finish_reason="stop", usage=None
                )
            )

        return _iterate()

    monkeypatch.setattr(chat, "stream", _stream)


async def _answer(realm: CopilotRealm) -> str:
    events = service.run_copilot(_ask(realm), realm=realm)
    return "".join([event.text async for event in events if event.text])


async def test_an_owner_never_sees_the_shipped_ids(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _says(monkeypatch, [SHIPPED[i : i + 9] for i in range(0, len(SHIPPED), 9)])
    shown = await _answer("client")
    assert not _UUID.search(shown) and "lead_id" not in shown
    assert 'two "hot" leads named Umesh who have had multiple interactions' in shown


async def test_the_admin_console_keeps_its_ids(
    azure_only: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _says(monkeypatch, [SHIPPED])
    assert "[lead_id 01a1a686-e5b9-7b31-a8bd-801bd75548eb]" in await _answer("admin")
