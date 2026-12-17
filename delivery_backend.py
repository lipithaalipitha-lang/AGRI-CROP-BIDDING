"""
delivery_backend.py
------------------------------------------------------------------
AgriCrop - Delivery status backend, matched to track_order.html's
exact field names: status, timeline, eta_days, courier, courier_agent,
delivery_id, buyer_name, buyer_address, buyer_phone.

Drop into your project root alongside main.py.

FIRESTORE SHAPE (collection: "deliveries", doc id = delivery_id)
------------------------------------------------------------------
{
    "delivery_id":   "DEL_ORD202506027370",
    "order_id":      "ORD202506027370",
    "status":        "Packed",              # current stage, matches all_stages in template
    "eta_days":      5,
    "courier":       "AgriCrop Logistics",
    "courier_agent": None,
    "buyer_name":    "...",
    "buyer_address": "...",
    "buyer_phone":   "...",
    "timeline": [
        {"status": "Pending",   "description": "Order placed", "timestamp": <datetime>},
        {"status": "Confirmed", "description": "Confirmed by admin", "timestamp": <datetime>},
    ]
}
------------------------------------------------------------------
"""

from datetime import datetime

# Must match the `all_stages` list/order in track_order.html
STAGES = [
    "Pending",
    "Confirmed",
    "Packed",
    "Dispatched",
    "In Transit",
    "Out for Delivery",
    "Delivered",
]

DEFAULT_DESCRIPTIONS = {
    "Pending": "Order placed and awaiting confirmation",
    "Confirmed": "Order confirmed by AgriCrop",
    "Packed": "Crop packed and ready for dispatch",
    "Dispatched": "Handed over to courier",
    "In Transit": "On the way to your location",
    "Out for Delivery": "Out for delivery today",
    "Delivered": "Delivered successfully",
}


def create_delivery(db, order_id, buyer_name, buyer_address, buyer_phone,
                     courier="AgriCrop Logistics", eta_days=5):
    """Call this once, right after payment is confirmed."""
    delivery_id = f"DEL_{order_id}"
    now = datetime.now()
    doc = {
        "delivery_id": delivery_id,
        "order_id": order_id,
        "status": STAGES[0],
        "eta_days": eta_days,
        "courier": courier,
        "courier_agent": None,
        "buyer_name": buyer_name,
        "buyer_address": buyer_address,
        "buyer_phone": buyer_phone,
        "timeline": [
            {"status": STAGES[0], "description": DEFAULT_DESCRIPTIONS[STAGES[0]], "timestamp": now}
        ],
    }
    db.collection("deliveries").document(delivery_id).set(doc)
    return doc


def advance_delivery_status(db, delivery_id, description=None, eta_days=None, courier_agent=None):
    """
    Moves a delivery to the NEXT stage. Call from a staff dashboard
    button ("Mark as Packed", "Mark as Dispatched", etc.).
    Returns the new status, or None if already Delivered / not found.
    """
    ref = db.collection("deliveries").document(delivery_id)
    snap = ref.get()
    if not snap.exists:
        return None

    data = snap.to_dict()
    current_status = data.get("status", STAGES[0])
    try:
        idx = STAGES.index(current_status)
    except ValueError:
        idx = 0

    if idx >= len(STAGES) - 1:
        return None  # already Delivered

    new_status = STAGES[idx + 1]
    now = datetime.now()

    timeline = data.get("timeline", [])
    timeline.append({
        "status": new_status,
        "description": description or DEFAULT_DESCRIPTIONS.get(new_status, new_status),
        "timestamp": now,
    })

    update = {"status": new_status, "timeline": timeline}
    if eta_days is not None:
        update["eta_days"] = eta_days
    if courier_agent is not None:
        update["courier_agent"] = courier_agent

    ref.update(update)
    return new_status


def cancel_delivery(db, delivery_id, reason="Order cancelled"):
    ref = db.collection("deliveries").document(delivery_id)
    snap = ref.get()
    if not snap.exists:
        return None
    data = snap.to_dict()
    timeline = data.get("timeline", [])
    now = datetime.now()
    timeline.append({"status": "Cancelled", "description": reason, "timestamp": now})
    ref.update({"status": "Cancelled", "timeline": timeline})
    return "Cancelled"


def get_delivery(db, delivery_id):
    """Fetch the raw delivery dict for rendering track_order.html directly."""
    snap = db.collection("deliveries").document(delivery_id).get()
    if not snap.exists:
        return None
    return snap.to_dict()
