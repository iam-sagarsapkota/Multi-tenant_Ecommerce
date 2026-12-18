from rest_framework import serializers

from ..models import Role, Tenant, TenantMembership


class TenantSerializer(serializers.ModelSerializer[Tenant]):
    class Meta:
        model = Tenant
        fields: tuple[str, ...] = ("id", "name", "slug", "status", "pan_vat_no")
        read_only_fields: tuple[str, ...] = fields


class SignupSerializer(serializers.Serializer[None]):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    full_name = serializers.CharField(max_length=150)
    store_name = serializers.CharField(max_length=120)
    slug = serializers.CharField(max_length=30)


class SlugAvailabilitySerializer(serializers.Serializer[None]):
    slug = serializers.CharField()
    available = serializers.BooleanField()
    reason = serializers.CharField(allow_null=True)


class OnboardingStepSerializer(serializers.Serializer[None]):
    key = serializers.ChoiceField(choices=["store_details", "first_product", "shipping", "payment"])
    done = serializers.BooleanField()
    done_at = serializers.DateTimeField(allow_null=True)


class OnboardingSerializer(serializers.Serializer[None]):
    status = serializers.ChoiceField(choices=Tenant.Status.choices)
    steps = OnboardingStepSerializer(many=True)
    email_verified = serializers.BooleanField()
    blockers = serializers.ListField(child=serializers.CharField())
    can_publish = serializers.BooleanField()


class StoreDetailsSerializer(serializers.Serializer[None]):
    name = serializers.CharField(max_length=120)
    contact_email = serializers.EmailField()
    contact_phone = serializers.CharField(max_length=32)
    pan_vat_no = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    address = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class StoreInfoSerializer(serializers.Serializer[None]):
    name = serializers.CharField()
    slug = serializers.CharField()
    is_open = serializers.BooleanField()


class CurrentTenantSerializer(TenantSerializer):
    """The selected store plus what the caller may do in it (FR-RBAC-06: the UI hides the rest)."""

    role = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta(TenantSerializer.Meta):
        fields = (*TenantSerializer.Meta.fields, "role", "permissions")
        read_only_fields = fields

    def get_role(self, obj: Tenant) -> str:
        return self.context["membership"].role.name

    def get_permissions(self, obj: Tenant) -> list[str]:
        return sorted(self.context["membership"].permissions)


# --- staff and roles -------------------------------------------------------------------------


class PermissionSerializer(serializers.Serializer[None]):
    code = serializers.CharField()
    description = serializers.CharField()
    owner_only = serializers.BooleanField()


class RoleSerializer(serializers.ModelSerializer[Role]):
    is_system = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = ("id", "name", "key", "is_system", "permissions")
        read_only_fields = fields

    def get_is_system(self, obj: Role) -> bool:
        return obj.tenant_id is None

    def get_permissions(self, obj: Role) -> list[str]:
        return sorted(obj.permission_set)


class RoleInputSerializer(serializers.Serializer[None]):
    name = serializers.CharField(max_length=60)
    permissions = serializers.ListField(child=serializers.CharField(max_length=40), allow_empty=False)


class RoleRefSerializer(serializers.Serializer[None]):
    id = serializers.UUIDField()
    name = serializers.CharField()


class MemberSerializer(serializers.ModelSerializer[TenantMembership]):
    email = serializers.SerializerMethodField()
    full_name = serializers.SerializerMethodField()
    role = RoleRefSerializer()

    class Meta:
        model = TenantMembership
        fields = ("id", "email", "full_name", "role", "status", "invited_at")
        read_only_fields = fields

    def get_email(self, obj: TenantMembership) -> str:
        return obj.invite_email or (obj.user.email if obj.user else "")  # cleared once accepted

    def get_full_name(self, obj: TenantMembership) -> str:
        return obj.user.full_name if obj.user else ""


class MemberUpdateSerializer(serializers.Serializer[None]):
    role_id = serializers.UUIDField()


class InviteSerializer(serializers.Serializer[None]):
    email = serializers.EmailField()
    role_id = serializers.UUIDField()


class InviteTokenSerializer(serializers.Serializer[None]):
    token = serializers.CharField(max_length=500)


class InvitePreviewSerializer(serializers.Serializer[None]):
    store_name = serializers.CharField()
    role = serializers.CharField()
    email = serializers.EmailField()
    has_account = serializers.BooleanField()


class AcceptInviteSerializer(InviteTokenSerializer):
    """full_name and password only when the invited email has no account yet."""

    full_name = serializers.CharField(max_length=150, required=False)
    password = serializers.CharField(write_only=True, trim_whitespace=False, required=False)
