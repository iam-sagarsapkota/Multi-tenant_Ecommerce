"""Subscription invoice PDF with the platform's PAN/VAT and a 13% VAT line (FR-BIL-07)."""

from datetime import datetime
from typing import Any

from django.conf import settings
from django.utils import timezone
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from rest_framework import status

from core.api.exceptions import ApiError
from core.money import format_npr

from .models import SubscriptionInvoice
from .services import NEPAL


def _date(value: datetime) -> str:
    return timezone.localtime(value, NEPAL).strftime("%d %b %Y")


def render_invoice_pdf(invoice: SubscriptionInvoice) -> bytes:
    seller = settings.PLATFORM_BILLING
    if not all(seller.get(k) for k in ("legal_name", "pan_vat_no", "address")):
        raise ApiError(
            "platform_details_missing",
            "Invoices are not available yet.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    tenant = invoice.tenant
    contact = tenant.settings.get("contact", {})

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    line: dict[str, Any] = {"new_x": XPos.LMARGIN, "new_y": YPos.NEXT}

    pdf.set_font("helvetica", "B", 18)
    pdf.cell(0, 10, "Tax Invoice", **line)
    pdf.set_font("helvetica", "", 10)
    pdf.cell(0, 6, seller["legal_name"], **line)
    pdf.cell(0, 6, f"PAN/VAT No: {seller['pan_vat_no']}", **line)
    pdf.cell(0, 6, seller["address"], **line)
    pdf.ln(4)

    for label, value in (
        ("Invoice No", invoice.number),
        ("Invoice date", _date(invoice.created_at)),
        ("Due date", _date(invoice.due_at)),
        ("Status", invoice.status.upper() + (f" ({_date(invoice.paid_at)})" if invoice.paid_at else "")),
    ):
        pdf.cell(35, 6, label)
        pdf.cell(0, 6, value, **line)
    pdf.ln(4)

    pdf.set_font("helvetica", "B", 10)
    pdf.cell(0, 6, "Bill to", **line)
    pdf.set_font("helvetica", "", 10)
    pdf.cell(0, 6, tenant.name, **line)
    if tenant.pan_vat_no:
        pdf.cell(0, 6, f"PAN/VAT No: {tenant.pan_vat_no}", **line)
    for value in (contact.get("address"), contact.get("email")):
        if value:
            pdf.cell(0, 6, value, **line)
    pdf.ln(6)

    pdf.set_font("helvetica", "B", 10)
    pdf.cell(130, 8, "Description", border="B")
    pdf.cell(0, 8, "Amount", border="B", align="R", **line)
    pdf.set_font("helvetica", "", 10)
    kind = "Upgrade (prorated)" if invoice.kind == SubscriptionInvoice.Kind.UPGRADE else "Subscription"
    desc = f"{invoice.plan.name} plan, {invoice.interval} - {kind}"
    pdf.cell(130, 7, desc)
    pdf.cell(0, 7, format_npr(invoice.amount), align="R", **line)
    pdf.cell(130, 6, f"Service period {_date(invoice.period_start)} - {_date(invoice.period_end)}", **line)
    pdf.ln(2)

    for label, amount, bold in (
        ("Taxable amount", invoice.amount, False),
        ("VAT 13%", invoice.vat, False),
        ("Total", invoice.total, True),
    ):
        pdf.set_font("helvetica", "B" if bold else "", 10)
        pdf.cell(130, 7, label, align="R")
        pdf.cell(0, 7, format_npr(amount), align="R", **line)
    return bytes(pdf.output())
