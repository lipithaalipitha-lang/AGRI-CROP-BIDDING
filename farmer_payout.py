"""
farmer_payout.py
----------------
Manual payout workflow for AgriCrop academic project.

Flow:
  1. Order confirmed (Razorpay or UPI)
  2. save_payout_record() writes a "Pending" payout to Firestore
  3. Admin sees all pending payouts at /admin_payouts
  4. Admin transfers money manually using saved bank/UPI details
  5. Admin clicks Mark as Paid, and the farmer sees the updated payout status.
"""

import datetime
import firebase_admin
from firebase_admin import firestore


def _db():
    return firestore.client()


# ── Bank Registration ──────────────────────────────────────────────────────────
def save_farmer_bank(
    farmer_id: str,
    account_holder_name: str,
    account_number: str,
    ifsc_code: str,
    account_type: str = "savings",
    upi_id: str = "",
) -> dict:
    """Save or update farmer bank details in Firestore."""
    db = _db()
    data = {
        "farmer_id":           farmer_id,
        "account_holder_name": account_holder_name,
        "account_number":      account_number,
        "ifsc_code":           ifsc_code.upper().strip(),
        "account_type":        account_type,
        "upi_id":              upi_id.strip(),
        "updated_at":          datetime.datetime.now(),
    }
    db.collection("farmer_bank").document(farmer_id).set(data, merge=True)
    return {"success": True}


# ── Save Payout Record ─────────────────────────────────────────────────────────
def save_payout_record(
    farmer_id: str,
    amount_inr: float,
    order_code: str,
    crop_name: str = "",
) -> dict:
    """
    Creates a payout record in Firestore with status Pending.
    Admin will manually transfer and then mark it as Paid.
    """
    db = _db()

    # Fetch farmer bank details
    bank_doc = db.collection("farmer_bank").document(farmer_id).get()
    bank     = bank_doc.to_dict() if bank_doc.exists else {}

    # Fetch farmer name
    user_doc    = db.collection("newuser").document(farmer_id).get()
    user        = user_doc.to_dict() if user_doc.exists else {}
    farmer_name = (user.get("FirstName", "") + " " + user.get("LastName", "")).strip()

    payout_data = {
        "farmer_id":      farmer_id,
        "farmer_name":    farmer_name,
        "order_code":     order_code,
        "crop_name":      crop_name,
        "amount_inr":     amount_inr,
        "status":         "Pending",
        "created_at":     datetime.datetime.now(),
        "paid_at":        None,
        "admin_note":     "",
        # Bank snapshot at time of payout
        "account_holder": bank.get("account_holder_name", ""),
        "account_number": bank.get("account_number", ""),
        "ifsc_code":      bank.get("ifsc_code", ""),
        "account_type":   bank.get("account_type", ""),
        "upi_id":         bank.get("upi_id", ""),
    }

    if not bank:
        print(f"[payout] Warning: No bank details for farmer {farmer_id}. Record saved without bank info.")

    _, ref = db.collection("payouts").add(payout_data)
    print(f"[payout] Saved payout {ref.id} for farmer {farmer_id}, order {order_code}, Rs.{amount_inr}")
    return {"success": True, "payout_id": ref.id}


# ── Farmer Payout History ──────────────────────────────────────────────────────
def get_farmer_payout_history(farmer_id: str) -> list:
    """Returns all payouts for a farmer, newest first. Sorted in Python — no composite index needed."""
    db   = _db()
    docs = db.collection("payouts").where("farmer_id", "==", farmer_id).stream()
    payouts = []
    for doc in docs:
        p = doc.to_dict()
        p["id"] = doc.id
        payouts.append(p)
    payouts.sort(
        key=lambda x: x.get("created_at") or datetime.datetime.min,
        reverse=True
    )
    return payouts


# ── Admin: All Payouts ─────────────────────────────────────────────────────────
def get_all_payouts(status_filter: str = "") -> list:
    """Returns all payouts, optionally filtered by status. Sorted in Python — no composite index needed."""
    db = _db()
    if status_filter:
        docs = db.collection("payouts").where("status", "==", status_filter).stream()
    else:
        docs = db.collection("payouts").stream()
    payouts = []
    for doc in docs:
        p = doc.to_dict()
        p["id"] = doc.id
        payouts.append(p)
    payouts.sort(
        key=lambda x: x.get("created_at") or datetime.datetime.min,
        reverse=True
    )
    return payouts


# ── Admin: Mark Payout as Paid ────────────────────────────────────────────────
def mark_payout_paid(payout_id: str, admin_note: str = "") -> dict:
    """Admin calls this after manually transferring money to the farmer."""
    db  = _db()
    ref = db.collection("payouts").document(payout_id)
    doc = ref.get()
    if not doc.exists:
        return {"error": "Payout not found."}
    ref.update({
        "status":     "Paid",
        "paid_at":    datetime.datetime.now(),
        "admin_note": admin_note,
    })
    print(f"[payout] Marked {payout_id} as Paid")
    return {"success": True}