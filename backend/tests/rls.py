from collections.abc import Iterator
from contextlib import contextmanager

from django.db import connection, transaction
from django.db.backends.utils import CursorWrapper


@contextmanager
def rls_enforced() -> Iterator[CursorWrapper]:
    """Run as a role with no RLS bypass (tests connect as the owner, which bypasses RLS).

    Everything, the role included, is rolled back with the test transaction.
    """
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "DO $$ BEGIN CREATE ROLE rls_probe NOLOGIN NOBYPASSRLS; "
            "EXCEPTION WHEN duplicate_object THEN NULL; END $$"
        )
        cursor.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO rls_probe")
        cursor.execute("SET LOCAL ROLE rls_probe")
        yield cursor
        cursor.execute("RESET ROLE")
