import uuid
from typing import Any

from django.db import models

from core.tenancy.context import get_current_tenant_or_none

from .models import AuditLog


def record(
    *,
    action: str,
    actor: models.Model | None = None,
    actor_id: uuid.UUID | str | None = None,
    actor_type: str = AuditLog.ActorType.USER,
    target: models.Model | None = None,
    changes: dict[str, Any] | None = None,
    ip: str | None = None,
    user_agent: str = "",
) -> AuditLog:
    """Write one audit entry for a sensitive change (FR-AUD-01/02).

    The tenant comes from the current context (none for platform-level events like login).
    Pass `actor` or `actor_id`; with neither the entry is attributed to the system.
    `changes` is a before/after diff: {"price": [old, new]}.
    """
    tenant = get_current_tenant_or_none()
    if actor is not None:
        actor_id = actor.pk
    return AuditLog.objects.create(
        tenant_id=tenant.pk if tenant else None,
        actor_type=actor_type if actor_id else AuditLog.ActorType.SYSTEM,
        actor_id=actor_id,
        action=action,
        target_type=target._meta.label_lower if target is not None else "",
        target_id=str(target.pk) if target is not None else "",
        changes=changes or {},
        ip=ip,
        user_agent=user_agent[:255],
    )
