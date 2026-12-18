from django.db import connection, transaction

from apps.accounts.models import User

from .models import Tenant, TenantMembership


def stores_for_user(*, user: User) -> list[Tenant]:
    """Stores where `user` is an active member, for the store switcher (FR-DSH-03).

    This crosses tenants, so it sets app.user_id, which the `membership_self_read` RLS policy
    allows to read the user's own membership rows (and nothing else).
    """
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.user_id', %s, true)", [str(user.pk)])
        tenant_ids = list(
            TenantMembership.all_tenants.filter(user=user, status=TenantMembership.Status.ACTIVE).values_list(
                "tenant_id", flat=True
            )
        )
        cursor.execute("SELECT set_config('app.user_id', '', true)")
    return list(Tenant.objects.filter(pk__in=tenant_ids).order_by("name"))
