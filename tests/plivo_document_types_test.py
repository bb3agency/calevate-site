"""Which certificate goes under which of the document types Plivo asks for (D-1117, D-1134): each by
what its name says it is, each held paper once, and a type we cannot meet refused before anything
is filed."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.engine.carriers import PlivoCarrier
from apps.api.engine.number_papers import BusinessPapers, Paper, PlivoPapers
from tests.number_papers_fakes import PLIVO_AUTH, PlivoAccount

pytestmark = pytest.mark.asyncio

PDF = b"%PDF-1.7 a certificate"


class Asks(PlivoAccount):
    """Plivo asking for the document types a test names."""

    def __init__(self, *names: str) -> None:
        super().__init__()
        self.types = {str(uuid.uuid4()): name for name in names}
        #: The type each filed document was sent under, by the file's name.
        self.sent: dict[str, str] = {}

    def _requirements(self) -> dict[str, Any]:
        return {
            "country_iso": "IN",
            "document_types": [
                {"document_type_id": ident, "name": name, "proof_required": True}
                for ident, name in self.types.items()
            ],
        }

    def _checked(self, request: httpx.Request) -> Any:
        checked = super()._checked(request)
        assert not isinstance(checked, httpx.Response)
        data, form = checked
        for index, document in enumerate(data["documents"]):
            filename, _ = form[f"documents[{index}].file"]
            assert str(filename) not in self.sent, "one file under two types is refused"
            self.sent[str(filename)] = self.types[document["document_type_id"]]
        return checked


def _desk(plivo: PlivoAccount, monkeypatch: pytest.MonkeyPatch) -> PlivoPapers:
    monkeypatch.setattr(get_settings(), "plivo_auth_id", PLIVO_AUTH)
    monkeypatch.setattr(get_settings(), "plivo_auth_token", "token")
    return PlivoPapers(PlivoCarrier(plivo.client()).request)


def _holding(*kinds: str) -> BusinessPapers:
    return BusinessPapers(
        legal_name="Walk Traders",
        owner_name="Asha Rao",
        gstin=None,
        papers=tuple(Paper(kind, f"{kind}.pdf", "application/pdf", PDF) for kind in kinds),
    )


SEPARATE = ("GST Certificate", "Certificate of Incorporation", "Udyam Registration Certificate")


@pytest.mark.parametrize(
    ("asked", "held", "sent"),
    [
        (SEPARATE, ("udyam",), {"udyam.pdf": SEPARATE[2]}),
        (SEPARATE, ("incorporation",), {"incorporation.pdf": SEPARATE[1]}),
        (SEPARATE, ("gst",), {"gst.pdf": SEPARATE[0]}),
        (
            SEPARATE,
            ("udyam", "gst"),
            {"udyam.pdf": SEPARATE[2], "gst.pdf": SEPARATE[0]},
        ),
        # One name for either certificate, as its request page spells it today.
        (("Registration Certificate",), ("udyam",), {"udyam.pdf": "Registration Certificate"}),
        (
            ("Business Registration Certificate",),
            ("incorporation",),
            {"incorporation.pdf": "Business Registration Certificate"},
        ),
        # A type that takes either does not use up the only paper another type can take.
        (
            ("Registration Certificate", "Udyam Certificate"),
            ("udyam", "incorporation"),
            {"udyam.pdf": "Udyam Certificate", "incorporation.pdf": "Registration Certificate"},
        ),
        (("GST, Incorporation or Udyam",), ("gst",), {"gst.pdf": "GST, Incorporation or Udyam"}),
        (("CIN certificate", "MSME certificate"), ("udyam",), {"udyam.pdf": "MSME certificate"}),
    ],
)
async def test_each_certificate_goes_once_under_the_type_it_is(
    monkeypatch: pytest.MonkeyPatch,
    asked: tuple[str, ...],
    held: tuple[str, ...],
    sent: dict[str, str],
) -> None:
    plivo = Asks(*asked)
    state = await _desk(plivo, monkeypatch).send(_holding(*held), marker="m-1", rejected_ref=None)
    assert state.status == "submitted" and plivo.sent == sent


async def test_what_the_operator_sees_is_asked_for_names_the_certificate_that_meets_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wanted = await _desk(Asks(*SEPARATE), monkeypatch).wanted()
    assert [(w.certificate, sorted(w.kinds)) for w in wanted] == [
        ("gst", ["gst"]),
        ("registration", ["incorporation"]),
        ("registration", ["udyam"]),
    ]


@pytest.mark.parametrize(
    ("asked", "held"),
    [
        (("GST Certificate", "Director's photograph"), ("gst",)),
        (("GST Certificate",), ("udyam",)),
    ],
)
async def test_a_type_we_cannot_meet_files_nothing(
    monkeypatch: pytest.MonkeyPatch, asked: tuple[str, ...], held: tuple[str, ...]
) -> None:
    plivo = Asks(*asked)
    with pytest.raises(ProblemError) as refused:
        await _desk(plivo, monkeypatch).send(_holding(*held), marker="m-1", rejected_ref=None)
    assert refused.value.code == "number_papers_refused"
    assert plivo.filed == []
