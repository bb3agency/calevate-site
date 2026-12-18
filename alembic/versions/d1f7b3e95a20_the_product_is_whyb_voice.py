"""the product is WHYB Voice: the database objects that carried the old name (D-1127)

Revision ID: d1f7b3e95a20
Revises: b4e8d2a61c97
Create Date: 2026-12-12

The migrations before this one now create every object under the new name, so a fresh database
reaches here with nothing to do. A database migrated before the rename (production, every
developer's) still holds the old names, and this renames what it finds:

* the seven trigger functions behind the append-only ledgers, the slug lock and the erasure
  reference. A trigger holds its function by OID, so renaming leaves every trigger attached;
  dropping and re-creating them would leave the ledgers unguarded in between;
* `forwarded_lines.calevate_number_id` and its foreign key;
* the `origin` value on our own WhatsApp templates, with its CHECK.

THE APP ROLE IS NOT RENAMED HERE. A role belongs to the whole cluster and this database's
password travels with it, so `ALTER ROLE calevate_app RENAME TO whyb_app` is a step of the
cutover (`runbooks/whyb-cutover.md`), taken before this runs. Its absence is also how this tells
a host that has not been moved, and it refuses there: a push that the automatic deploy picks up
early then stops before any container is swapped.

Nothing is dropped: a rename is one catalogue change, so hard rule 8's two-release rule for
removing a column does not arise. The API must be stopped across this step all the same,
because its raw SQL names the column.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

from apps.api.db.migration_offline import is_offline, probe_skipped_offline

revision: str = "d1f7b3e95a20"
down_revision: str | Sequence[str] | None = "b4e8d2a61c97"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD, NEW = "calevate", "whyb"

#: Name without its prefix.
FUNCTIONS = (
    "credit_lot_terms_frozen",
    "deletion_request_subject_ref",
    "forbid_mutation",
    "forbid_slug_change",
    "forbid_truncate",
    "platform_ai_usage_append_only",
    "preference_scrub_append_only",
)


def _rename(old: str, new: str) -> None:
    # What to rename is read from the live catalogue, and a fresh chain has nothing to rename.
    if probe_skipped_offline("renames the objects a database migrated before D-1127 holds"):
        return
    bind = op.get_bind()
    for name in FUNCTIONS:
        if bind.scalar(sa.text("SELECT to_regproc(:fn)"), {"fn": f"public.{old}_{name}"}):
            op.execute(f"ALTER FUNCTION public.{old}_{name}() RENAME TO {new}_{name}")

    columns = {c["name"] for c in sa.inspect(bind).get_columns("forwarded_lines")}
    if f"{old}_number_id" in columns:
        op.alter_column(
            "forwarded_lines", f"{old}_number_id", new_column_name=f"{new}_number_id"
        )
        op.execute(
            "ALTER TABLE forwarded_lines RENAME CONSTRAINT "
            f"fk_forwarded_lines_{old}_number_id_phone_numbers "
            f"TO fk_forwarded_lines_{new}_number_id_phone_numbers"
        )

    check = bind.scalar(
        sa.text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'ck_whatsapp_templates_origin_enum'"
        )
    )
    if check is not None and f"'{old}'" in check:
        op.execute("ALTER TABLE whatsapp_templates DROP CONSTRAINT ck_whatsapp_templates_origin_enum")
        # FORCE RLS applies to the owner too, and no tenant is set here, so without this the
        # update would match no row and the new CHECK would then refuse the old ones.
        op.execute("ALTER TABLE whatsapp_templates NO FORCE ROW LEVEL SECURITY")
        op.execute(
            sa.text("UPDATE whatsapp_templates SET origin = :new WHERE origin = :old").bindparams(
                new=new, old=old
            )
        )
        op.execute("ALTER TABLE whatsapp_templates FORCE ROW LEVEL SECURITY")
        op.execute(
            "ALTER TABLE whatsapp_templates ADD CONSTRAINT ck_whatsapp_templates_origin_enum "
            f"CHECK (origin IN ('{new}', 'client'))"
        )


def upgrade() -> None:
    if not is_offline():
        # Roles belong to the cluster, not the database, so `whyb_app` existing alone does not
        # prove this database moved: a fresh database elsewhere on the same server creates it.
        # What does is the app role holding this database's grants, and the database itself
        # no longer carrying its old name.
        moved = op.get_bind().scalar(
            sa.text(
                "SELECT CASE WHEN current_database() = 'calevate' THEN false "
                "WHEN NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'whyb_app') THEN false "
                "WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'calevate_app') "
                "AND pg_has_role('whyb_app', 'calevate_app', 'MEMBER') THEN false "
                "ELSE has_table_privilege('whyb_app', 'public.organizations', 'SELECT') END"
            )
        )
        if not moved:
            raise RuntimeError(
                "This database still uses the role calevate_app, so the host has not been moved "
                "to the new names. Nothing was changed. Follow runbooks/whyb-cutover.md from "
                "step 0."
            )
    _rename(OLD, NEW)


def downgrade() -> None:
    """Back to the names the release before the rename uses, for running that release again.

    Going further down is for that release's own migrations: the ones in this tree name the
    new objects. The roles are renamed back by hand, as they were renamed forward.
    """
    _rename(NEW, OLD)
