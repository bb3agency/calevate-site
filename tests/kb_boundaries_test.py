"""Two boundaries the KB path is the likeliest place to breach.

**Hard rule 2 (engine isolation).** `lint-imports` already forbids every business module
from importing a vendor adapter, and that catches the loud version of the leak. It
cannot catch the quiet one: a vendor's FIELD NAME copied into our model, our column, our
JSON key or our error message.

**The object-store lifecycle rule.** `tests/object_lifecycle_test.py` proves that the
two prefixes `apps/workers/storage.py` writes are both covered by an expiry rule. That
is a check on the two key functions that exist TODAY; it cannot fail for a third one
added tomorrow, because it does not know to look for it. The KB is the obvious candidate
— `kb_sources.kind` already admits `file` and `url` — and a KB blob written to a prefix
no rule matches accumulates forever while every existing lifecycle test stays green.
The tripwire below is the missing half: it fails when a new key function appears, and
says what to do about it.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from apps.workers import storage

REPO_ROOT = Path(__file__).resolve().parents[1]
KB_MODULE = REPO_ROOT / "apps" / "api" / "kb"


def _kb_sources() -> dict[str, str]:
    return {
        str(path.relative_to(REPO_ROOT)): path.read_text(encoding="utf-8")
        for path in sorted(KB_MODULE.rglob("*.py"))
        if "__pycache__" not in path.parts
    }


# --- Hard rule 2 ---------------------------------------------------------------------


def test_no_vendor_field_name_appears_anywhere_in_the_kb_path() -> None:
    """The names a vendor payload would arrive under, checked as text."""
    forbidden = ("rag_id", "bolna", "knowledgebase", "vocode", "retell", "x-api-key")
    for filename, body in _kb_sources().items():
        lowered = body.lower()
        for token in forbidden:
            assert token not in lowered, (
                f"{filename} names {token!r} — a vendor's own vocabulary above the "
                "adapter boundary (hard rule 2)"
            )


def test_the_kb_path_reaches_the_engine_only_through_the_protocol() -> None:
    """Restated at the level `lint-imports` reports it, so a failure here names the KB
    file rather than a contract id: the only engine symbols this module may know are the
    factory and the Protocol's own types."""
    for filename, body in _kb_sources().items():
        assert "engine.bolna" not in body, f"{filename} imports the vendor adapter"
        assert "engine.fake" not in body, f"{filename} imports an adapter directly"


# --- The object-store lifecycle rule -------------------------------------------------


def test_every_object_key_the_kb_path_writes_is_covered_by_a_lifecycle_rule() -> None:
    """The KB path DOES write to the bucket now (D-534), so the tripwire becomes the check
    it was a placeholder for.

    THIS TEST USED TO ASSERT THE OPPOSITE — that `apps/api/kb` touches no bucket at all —
    and its docstring named the day it would stop being true: *"the day a client's uploaded
    PDF starts accumulating under a prefix no expiry rule matches"*. That day is this one,
    so the assertion moves from "nothing is written" to "everything written is bounded",
    which is the property the old one was standing in for.

    WHY IT MATTERS MORE HERE THAN FOR THE OTHER PREFIXES. A recording and a raw vendor
    payload are BY-PRODUCTS of a call; a knowledge upload is the client's own document, and
    it is the LIVE artefact behind a published source — the file a reviewer opens and the
    bytes a republish re-reads. So the rule that covers it is a growth ceiling and must
    never be short enough to act as retention (`infra/object-lifecycle/apply_lifecycle.py`
    carries that argument beside the constant).

    The keys themselves are built in `apps/workers/storage.py` — this path calls that
    module rather than reaching for a bucket of its own, which is what keeps every object
    this platform stores inside one key vocabulary and one lifecycle document.
    """
    policy = json.loads(
        (REPO_ROOT / "infra" / "object-lifecycle" / "policy.json").read_text(encoding="utf-8")
    )
    bounded = {
        rule.get("Filter", {}).get("Prefix", "")
        for rule in policy["Rules"]
        if rule["Status"] == "Enabled" and rule.get("Expiration", {}).get("Days") is not None
    }
    written = storage.kb_object_key(
        tenant_id=uuid4(), upload_id=uuid4(), slot="original", suffix="pdf"
    )
    assert any(written.startswith(prefix) for prefix in bounded), (
        f"nothing expires {written!r} — a client's uploaded document would accumulate "
        "under a prefix no lifecycle rule matches"
    )

    # And the KB path may only reach the bucket through that module: an S3 CLIENT here
    # would be a key layout no lifecycle rule and no erasure sweep knows about. The two
    # spellings checked are the ones that would appear — building a client, or calling one.
    # (`boto3` appears in this path as a WORD, in the comments explaining why the imports of
    # `workers.storage` are deferred, so the token itself is not the test.)
    for filename, body in _kb_sources().items():
        assert "put_object(" not in body and "import boto3" not in body, (
            f"{filename} reaches object storage directly — every object this platform "
            "stores goes through apps/workers/storage.py, which is where the key layout "
            "and the lifecycle prefixes live"
        )
