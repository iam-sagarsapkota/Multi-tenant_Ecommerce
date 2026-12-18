import uuid

from django.db import models


class AuditLog(models.Model):
    """Append-only (a DB trigger blocks UPDATE/DELETE, FR-AUD-03).

    tenant_id is a plain column, not a FK: entries outlive a deleted store (2-year retention).
    """

    class ActorType(models.TextChoices):
        USER = "user"
        CUSTOMER = "customer"
        SYSTEM = "system"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    tenant_id = models.UUIDField(null=True, blank=True)
    actor_type = models.CharField(max_length=16, choices=ActorType.choices)
    actor_id = models.UUIDField(null=True, blank=True)
    action = models.CharField(max_length=64)
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "audit_logs"
        indexes = [models.Index(fields=["tenant_id", "-created_at"], name="audit_tenant_created")]

    def __str__(self) -> str:
        return f"{self.action} by {self.actor_type}:{self.actor_id}"
