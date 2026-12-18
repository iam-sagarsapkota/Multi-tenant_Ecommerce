from django.db import migrations

# Permissive policies are OR-ed: rows stay writable only through tenant_isolation, but a user may
# read their own memberships across stores when app.user_id is set (see selectors.stores_for_user).
SQL = """
CREATE POLICY membership_self_read ON tenant_memberships FOR SELECT
    USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
"""


class Migration(migrations.Migration):
    dependencies = [("tenants", "0001_initial")]

    operations = [
        migrations.RunSQL(SQL, reverse_sql="DROP POLICY membership_self_read ON tenant_memberships;"),
    ]
