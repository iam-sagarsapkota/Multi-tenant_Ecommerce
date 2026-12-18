from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import IssuedRefreshToken
from apps.accounts.services import issue_session
from apps.accounts.tasks import purge_expired_refresh_tokens

from .factories import UserFactory

pytestmark = pytest.mark.django_db


def test_purge_removes_only_expired_refresh_tokens():
    user = UserFactory()
    issue_session(user=user)
    issue_session(user=user)
    IssuedRefreshToken.objects.filter(pk=IssuedRefreshToken.objects.first().pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert purge_expired_refresh_tokens() == 1
    assert IssuedRefreshToken.objects.count() == 1
