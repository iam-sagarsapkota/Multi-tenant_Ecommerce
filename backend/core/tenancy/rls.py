"""Migration helper for Postgres Row-Level Security on tenant tables (PRD §4.1)."""

from django.db import migrations

# NULLIF + missing_ok: no tenant set => NULL => no rows, instead of a cast error.
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def enable_rls(table: str) -> migrations.RunSQL:
    """Use in the migration that creates `table`: operations = [..., enable_rls("orders")].

    FORCE makes the table owner obey the policy too; only roles with BYPASSRLS skip it.
    """
    return migrations.RunSQL(
        sql=[
            f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY',
            f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY',
            f'CREATE POLICY tenant_isolation ON "{table}" '
            f"USING (tenant_id = {CURRENT_TENANT}) WITH CHECK (tenant_id = {CURRENT_TENANT})",
        ],
        reverse_sql=[
            f'DROP POLICY tenant_isolation ON "{table}"',
            f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY',
            f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY',
        ],
    )
