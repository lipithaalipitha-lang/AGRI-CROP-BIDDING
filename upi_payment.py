"""
upi_payment.py
--------------
Dynamic UPI QR code generation per user per transaction.
Each QR encodes: UPI ID + exact amount + unique txn_ref
So every payment is matchable back to the exact order.
"""

import os
import uuid
import datetime
import qrcode
import qrcode.image.svg
import io
import base64
from firebase_admin import firestore

UPI_ID   = os.environ.get("UPI_ID", "9742461655@ptsbi")   # your UPI ID
UPI_NAME = os.environ.get("UPI_NAME", "AgriCrop")


def _db():
    return firestore.client()


def generate_txn_ref(user_id: str) -> str:
    """Unique transaction reference — encodes user + timestamp."""
    ts   = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    uid4 = str(uuid.uuid4())[:8].upper()
    return f"AGC{ts}{uid4}"


def build_upi_url(amount: float, txn_ref: str, note: str = "Crop Payment") -> str:
    """
    Builds a UPI deep link URI.
    Format: upi://pay?pa=UPI_ID&pn=NAME&am=AMOUNT&cu=INR&tn=NOTE&tr=TXN_REF
    """
    from urllib.parse import quote
    return (
        f"upi://pay"
        f"?pa={UPI_ID}"
        f"&pn={quote(UPI_NAME)}"
        f"&am={amount:.2f}"
        f"&cu=INR"
        f"&tn={quote(note)}"
        f"&tr={txn_ref}"
    )


def generate_qr_svg(upi_url: str) -> str:
    """Returns an inline SVG string of the QR code."""
    factory = qrcode.image.svg.SvgPathImage
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(upi_url)
    qr.make(fit=True)
    img    = qr.make_image(image_factory=factory)
    buffer = io.BytesIO()
    img.save(buffer)
    return buffer.getvalue().decode("utf-8")


def generate_qr_base64_png(upi_url: str) -> str:
    """Returns a base64-encoded PNG for <img src='data:...'> embedding."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(upi_url)
    qr.make(fit=True)
    img    = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def create_upi_payment_session(
    user_id: str,
    order_code: str,
    amount: float,
    items: list,
) -> dict:
    """
    Creates a pending UPI payment session in Firestore.
    Returns everything needed to render the QR page.
    """
    db      = _db()
    txn_ref = generate_txn_ref(user_id)
    note    = f"Order {order_code}"
    upi_url = build_upi_url(amount, txn_ref, note)

    # Store pending session — webhook will mark it paid
    db.collection("upi_sessions").document(txn_ref).set({
        "txn_ref":    txn_ref,
        "user_id":    user_id,
        "order_code": order_code,
        "amount":     amount,
        "upi_url":    upi_url,
        "status":     "pending",
        "created_at": datetime.datetime.now(),
        "expires_at": datetime.datetime.now() + datetime.timedelta(minutes=15),
    })

    qr_b64 = generate_qr_base64_png(upi_url)
    return {
        "txn_ref":    txn_ref,
        "upi_url":    upi_url,
        "qr_b64":     qr_b64,
        "amount":     amount,
        "order_code": order_code,
        "expires_in": 15,   # minutes
    }


def check_upi_payment_status(txn_ref: str) -> dict:
    """
    Polls Firestore for the payment status.
    Called by the frontend JS every few seconds while user scans QR.
    """
    db  = _db()
    doc = db.collection("upi_sessions").document(txn_ref).get()
    if not doc.exists:
        return {"status": "not_found"}
    return {"status": doc.to_dict().get("status", "pending")}


def handle_upi_webhook(payload: dict) -> bool:
    """
    Razorpay sends a webhook when a UPI payment is captured.
    Matches it to the pending session via txn_ref and confirms the order.

    payload: the full Razorpay webhook JSON body (event = payment.captured)
    """
    from mydelivery import create_delivery_order
    from firebase_admin import firestore as fs

    db      = _db()
    payment = payload.get("payload", {}).get("payment", {}).get("entity", {})
    txn_ref = payment.get("description", "") or payment.get("notes", {}).get("txn_ref", "")
    status  = payment.get("status", "")
    paid_amt = payment.get("amount", 0) / 100  # paise → rupees

    if not txn_ref or status != "captured":
        return False

    session_doc = db.collection("upi_sessions").document(txn_ref).get()
    if not session_doc.exists:
        print(f"[upi] No session for txn_ref {txn_ref}")
        return False

    session    = session_doc.to_dict()
    order_code = session["order_code"]
    user_id    = session["user_id"]
    expected   = session["amount"]

    # Verify amount matches (within 1 rupee tolerance for rounding)
    if abs(paid_amt - expected) > 1:
        print(f"[upi] Amount mismatch: paid {paid_amt} expected {expected}")
        db.collection("upi_sessions").document(txn_ref).update({"status": "amount_mismatch"})
        return False

    # Mark session paid
    db.collection("upi_sessions").document(txn_ref).update({
        "status":     "paid",
        "paid_at":    datetime.datetime.now(),
        "payment_id": payment.get("id", ""),
    })

    # Confirm the order
    db.collection("orders").document(order_code).update({
        "status":     "Placed",
        "paid_via":   "UPI",
        "payment_id": payment.get("id", ""),
        "paid_at":    datetime.datetime.now(),
    })

    # Fetch user and create delivery
    user_doc = db.collection("newuser").document(user_id).get()
    user     = user_doc.to_dict() if user_doc.exists else {}
    order_doc = db.collection("orders").document(order_code).get()
    order     = order_doc.to_dict() if order_doc.exists else {}

    create_delivery_order(
        order_code    = order_code,
        user_id       = user_id,
        items         = order.get("items", []),
        buyer_address = user.get("Address", ""),
        buyer_name    = user.get("FirstName", "") + " " + user.get("LastName", ""),
        buyer_phone   = user.get("PhoneNumber", ""),
    )

    print(f"[upi] Payment confirmed: {txn_ref} → {order_code}")
    return True
