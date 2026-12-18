from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.billing.models import SubscriptionInvoice
from apps.billing.services import mark_invoice_paid
from core.tenancy.context import tenant_context


class Command(BaseCommand):
    help = (
        "Mark a subscription invoice paid (FR-ADM-02), until gateways (step 12) and the platform console "
        "(step 16) exist. Run with the owner DB role: DATABASE_URL=$MIGRATE_DATABASE_URL."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("number", help="Invoice number, e.g. SUB-2026-000001")
        parser.add_argument("--reference", required=True, help="Bank or wallet transaction reference")

    def handle(self, *args: object, number: str, reference: str, **options: object) -> None:
        invoice = SubscriptionInvoice.all_tenants.select_related("tenant").filter(number=number).first()
        if invoice is None:
            raise CommandError(f"No invoice {number}")
        with tenant_context(invoice.tenant):
            invoice = mark_invoice_paid(invoice=invoice, payment_reference=reference)
        self.stdout.write(self.style.SUCCESS(f"{invoice.number} is {invoice.status}"))
