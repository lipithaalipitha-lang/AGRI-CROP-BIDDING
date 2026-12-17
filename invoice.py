"""
invoice.py
------------------------------------------------------------------
AgriCrop - PDF Invoice Generator

Drop this file into your project root (same folder as main.py).

USAGE
------------------------------------------------------------------
from invoice import generate_invoice

pdf_path = generate_invoice(order_data)
# pdf_path -> e.g. "invoices/INV-ORD12345.pdf"

`order_data` is a plain dict. Only "order_id" is required — every
other field falls back to a safe default so a missing Firestore
field will never crash invoice generation.

Recommended fields to pass (matches your existing Firestore naming):
{
    "order_id":        order_doc.id,
    "order_date":      order.get("OrderDate"),          # datetime or str
    "payment_id":      order.get("PaymentId") or order.get("razorpay_payment_id"),
    "payment_method":  order.get("PaymentMethod"),       # "Card" / "UPI"
    "buyer_name":      buyer.get("Name"),
    "buyer_email":     buyer.get("Email"),
    "buyer_phone":     buyer.get("Phone"),
    "delivery_address":order.get("DeliveryAddress"),
    "items": [
        {
            "crop_name": item.get("CropName"),
            "farmer_name": item.get("FarmerName"),
            "quantity": item.get("Quantity"),
            "unit": item.get("Unit", "kg"),
            "price_per_unit": item.get("PricePerUnit"),
            "amount": item.get("Amount"),
        },
        ...
    ],
    "subtotal": order.get("Subtotal"),
    "delivery_fee": order.get("DeliveryFee", 0),
    "total_amount": order.get("TotalAmount"),
}
------------------------------------------------------------------
"""

import os
from datetime import datetime

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
)
from reportlab.lib.enums import TA_RIGHT, TA_LEFT, TA_CENTER

INVOICE_DIR = "invoices"
ACCENT = colors.HexColor("#2E7D32")
ACCENT_DARK = colors.HexColor("#1B4D1F")
GREY = colors.HexColor("#666666")
LIGHT_BG = colors.HexColor("#F1F8F1")


def _fmt_currency(value):
    try:
        return f"Rs. {float(value):,.2f}"
    except (TypeError, ValueError):
        return "Rs. 0.00"


def _fmt_date(value):
    if isinstance(value, datetime):
        return value.strftime("%d %b %Y, %I:%M %p")
    if value in (None, ""):
        return datetime.now().strftime("%d %b %Y, %I:%M %p")
    return str(value)


def generate_invoice(order_data: dict, output_dir: str = INVOICE_DIR) -> str:
    """
    Generates a PDF invoice for a confirmed order and returns the file path.

    order_data: dict describing the order (see module docstring for shape).
    output_dir: folder to write the PDF into (created if missing).

    Raises ValueError if order_data has no "order_id".
    """
    order_id = order_data.get("order_id")
    if not order_id:
        raise ValueError("generate_invoice: order_data['order_id'] is required")

    os.makedirs(output_dir, exist_ok=True)
    filename = f"INV-{order_id}.pdf"
    filepath = os.path.join(output_dir, filename)

    doc = SimpleDocTemplate(
        filepath,
        pagesize=A4,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        title=f"Invoice {order_id}",
    )

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        "BrandTitle", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=22, textColor=ACCENT_DARK,
    ))
    styles.add(ParagraphStyle(
        "Tagline", parent=styles["Normal"],
        fontName="Helvetica-Oblique", fontSize=9, textColor=GREY,
    ))
    styles.add(ParagraphStyle(
        "InvoiceLabel", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=16, textColor=ACCENT_DARK,
        alignment=TA_RIGHT,
    ))
    styles.add(ParagraphStyle(
        "SmallGrey", parent=styles["Normal"],
        fontName="Helvetica", fontSize=9, textColor=GREY, alignment=TA_RIGHT,
    ))
    styles.add(ParagraphStyle(
        "SectionHead", parent=styles["Normal"],
        fontName="Helvetica-Bold", fontSize=10, textColor=ACCENT_DARK,
        spaceBefore=10, spaceAfter=4,
    ))
    styles.add(ParagraphStyle(
        "BodySmall", parent=styles["Normal"],
        fontName="Helvetica", fontSize=9.5, textColor=colors.black, leading=13,
    ))

    story = []

    # ---------- Header ----------
    header_table = Table(
        [[
            Paragraph("AgriCrop", styles["BrandTitle"]),
            Paragraph("INVOICE", styles["InvoiceLabel"]),
        ], [
            Paragraph("Agricultural Marketplace Platform", styles["Tagline"]),
            Paragraph(f"Invoice #: {order_id}<br/>Date: {_fmt_date(order_data.get('order_date'))}",
                       styles["SmallGrey"]),
        ]],
        colWidths=[95 * mm, 77 * mm],
    )
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 6))
    story.append(HRFlowable(width="100%", thickness=1.2, color=ACCENT))
    story.append(Spacer(1, 14))

    # ---------- Billed To / Payment Info ----------
    buyer_block = (
        f"<b>Billed To</b><br/>"
        f"{order_data.get('buyer_name', 'N/A')}<br/>"
        f"{order_data.get('buyer_email', '')}<br/>"
        f"{order_data.get('buyer_phone', '')}<br/>"
        f"{order_data.get('delivery_address', '')}"
    )
    payment_block = (
        f"<b>Payment Details</b><br/>"
        f"Method: {order_data.get('payment_method', 'N/A')}<br/>"
        f"Payment ID: {order_data.get('payment_id', 'N/A')}<br/>"
        f"Status: <font color='#2E7D32'><b>PAID</b></font>"
    )
    info_table = Table(
        [[Paragraph(buyer_block, styles["BodySmall"]),
          Paragraph(payment_block, styles["BodySmall"])]],
        colWidths=[95 * mm, 77 * mm],
    )
    info_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 16))

    # ---------- Items table ----------
    items = order_data.get("items") or []
    if not items:
        # fall back to a single-line item if only totals were passed
        items = [{
            "crop_name": order_data.get("crop_name", "Crop"),
            "farmer_name": order_data.get("farmer_name", ""),
            "quantity": order_data.get("quantity", 1),
            "unit": order_data.get("unit", ""),
            "price_per_unit": order_data.get("price_per_unit", order_data.get("total_amount", 0)),
            "amount": order_data.get("total_amount", 0),
        }]

    table_data = [["Crop", "Farmer", "Qty", "Unit Price", "Amount"]]
    for it in items:
        qty = it.get("quantity", "")
        unit = it.get("unit", "")
        qty_str = f"{qty} {unit}".strip()
        table_data.append([
            it.get("crop_name", "-"),
            it.get("farmer_name", "-"),
            qty_str,
            _fmt_currency(it.get("price_per_unit", 0)),
            _fmt_currency(it.get("amount", 0)),
        ])

    items_table = Table(
        table_data,
        colWidths=[48 * mm, 42 * mm, 24 * mm, 30 * mm, 28 * mm],
        repeatRows=1,
    )
    items_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("ALIGN", (0, 0), (1, -1), "LEFT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#DDDDDD")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(items_table)
    story.append(Spacer(1, 12))

    # ---------- Totals ----------
    subtotal = order_data.get("subtotal")
    if subtotal is None:
        subtotal = sum(float(it.get("amount", 0) or 0) for it in items)
    delivery_fee = order_data.get("delivery_fee", 0) or 0
    total_amount = order_data.get("total_amount")
    if total_amount is None:
        total_amount = float(subtotal) + float(delivery_fee)

    totals_data = [
        ["Subtotal", _fmt_currency(subtotal)],
        ["Delivery Fee", _fmt_currency(delivery_fee)],
        ["Total Paid", _fmt_currency(total_amount)],
    ]
    totals_table = Table(totals_data, colWidths=[142 * mm, 30 * mm], hAlign="RIGHT")
    totals_table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -2), "Helvetica"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
        ("LINEABOVE", (0, -1), (-1, -1), 0.8, ACCENT_DARK),
        ("TOPPADDING", (0, -1), (-1, -1), 6),
        ("TEXTCOLOR", (0, -1), (-1, -1), ACCENT_DARK),
    ]))
    story.append(totals_table)
    story.append(Spacer(1, 24))

    # ---------- Footer ----------
    story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CCCCCC")))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "This is a system-generated invoice from AgriCrop and does not require a signature.",
        ParagraphStyle("Footer", parent=styles["Normal"], fontSize=8, textColor=GREY, alignment=TA_CENTER),
    ))

    doc.build(story)
    return filepath


if __name__ == "__main__":
    # Quick self-test
    sample_order = {
        "order_id": "TEST12345",
        "order_date": datetime.now(),
        "payment_id": "pay_ABC123XYZ",
        "payment_method": "UPI",
        "buyer_name": "Ravi Kumar",
        "buyer_email": "ravi@example.com",
        "buyer_phone": "+91 98765 43210",
        "delivery_address": "123 MG Road, Bengaluru, Karnataka - 560001",
        "items": [
            {"crop_name": "Basmati Rice", "farmer_name": "Suresh Patil",
             "quantity": 50, "unit": "kg", "price_per_unit": 65, "amount": 3250},
            {"crop_name": "Organic Tomatoes", "farmer_name": "Lakshmi Devi",
             "quantity": 20, "unit": "kg", "price_per_unit": 30, "amount": 600},
        ],
        "subtotal": 3850,
        "delivery_fee": 50,
        "total_amount": 3900,
    }
    path = generate_invoice(sample_order)
    print(f"Invoice generated at: {path}")
