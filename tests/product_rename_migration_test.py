"""`d1f7b3e95a20`: a database from before D-1127 gets the new names, keeps its guards, and can
go back, under an owner role that row-level security binds the way it binds production's."""

from __future__ import annotations

import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, text
from tests.call_notices_repair_migration_test import load_revision, rls_bound_owner
from tests.conftest import create_org_with_receptionist

pytestmark = pytest.mark.anyio

REVISION = load_revision("d1f7b3e95a20_the_product_is_whyb_voice")


def _run(connection: Connection, step: str) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        getattr(REVISION, step)()


def _names(connection: Connection) -> tuple[set[str], str, str]:
    functions = connection.scalars(
        text("SELECT proname FROM pg_proc WHERE proname LIKE 'calevate%' OR proname LIKE 'whyb%'")
    )
    column = connection.scalar(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'forwarded_lines' AND column_name LIKE '%\\_number_id'"
        )
    )
    check = connection.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_whatsapp_templates_origin_enum'"
        )
    )
    return {str(f) for f in functions}, str(column), str(check)


async def test_the_rename_goes_both_ways_and_carries_the_rows() -> None:
    """FAILS IF: an object is missed, a stored template row is left behind by RLS, or the
    append-only trigger comes loose."""
    tenant = await create_org_with_receptionist(
        name="Rename Traders",
        slug=f"rename-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    account, template = uuid.uuid4(), uuid.uuid4()
    with rls_bound_owner() as (connection, bind_rls):
        connection.execute(
            text(
                "INSERT INTO whatsapp_accounts (id, tenant_id, waba_id, onboarding) "
                "VALUES (:acc, :tid, :waba, 'new')"
            ),
            {"acc": account, "tid": tenant["id"], "waba": str(account.int % 10**15)},
        )
        connection.execute(
            text(
                "INSERT INTO whatsapp_templates (id, tenant_id, account_id, name, language, "
                "category, body, origin) VALUES (:id, :tid, :acc, 'x', 'en', 'UTILITY', 'x', "
                "'whyb')"
            ),
            {"id": template, "tid": tenant["id"], "acc": account},
        )
        bind_rls()

        for step, prefix, gone in (
            ("downgrade", "calevate", "whyb"),
            ("upgrade", "whyb", "calevate"),
        ):
            _run(connection, step)
            functions, column, check = _names(connection)
            assert functions == {f"{prefix}_{name}" for name in REVISION.FUNCTIONS}
            assert column == f"{prefix}_number_id"
            assert f"'{prefix}'" in check and f"'{gone}'" not in check
            guards = connection.scalars(
                text(
                    "SELECT DISTINCT p.proname FROM pg_trigger t JOIN pg_proc p "
                    "ON p.oid = t.tgfoid WHERE t.tgrelid = 'audit_log'::regclass"
                )
            )
            assert f"{prefix}_forbid_mutation" in set(guards)
            connection.execute(text("ALTER TABLE whatsapp_templates NO FORCE ROW LEVEL SECURITY"))
            origin = connection.scalar(
                text("SELECT origin FROM whatsapp_templates WHERE id = :id"), {"id": template}
            )
            connection.execute(text("ALTER TABLE whatsapp_templates FORCE ROW LEVEL SECURITY"))
            assert origin == prefix


@pytest.mark.parametrize("answer", [None, False])
def test_a_host_still_on_the_old_names_is_refused(
    monkeypatch: pytest.MonkeyPatch, answer: bool | None
) -> None:
    """FAILS IF: an early automatic deploy could rename the database under the live release.

    `False` is the server where another database already created `whyb_app` while this one's
    grants still belong to `calevate_app`.
    """

    class _NoRole:
        def scalar(self, *_: object) -> bool | None:
            return answer

    monkeypatch.setattr(REVISION, "is_offline", lambda: False)
    monkeypatch.setattr(REVISION.op, "get_bind", lambda: _NoRole())
    with pytest.raises(RuntimeError, match="whyb-cutover"):
        REVISION.upgrade()
