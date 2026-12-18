from celery import shared_task
from django.core.mail import send_mail
from django.utils import timezone


# shortcut: plain-text mail sent directly; step 17 moves this to the notifications module.
@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=5)
def send_email(*, to: str, subject: str, body: str) -> None:
    send_mail(subject, body, None, [to])


@shared_task
def purge_expired_refresh_tokens() -> int:
    """Expired refresh tokens can never be used again; drop them (daily, Celery beat)."""
    from .models import IssuedRefreshToken

    deleted, _ = IssuedRefreshToken.objects.filter(expires_at__lt=timezone.now()).delete()
    return deleted
