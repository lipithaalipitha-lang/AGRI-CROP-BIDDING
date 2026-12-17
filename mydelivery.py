"""
mydelivery.py
-------------
Full delivery lifecycle: create -> dispatch -> out-for-delivery -> delivered.
Each status change is logged as a timeline event in Firestore.
"""

import os
import random
import datetime
from firebase_admin import firestore

COURIER_API_KEY = os.environ.get("COURIER_API_KEY", "")

VALID_STATUSES = [
    "Pending",
    "Confirmed",
    "Packed",
    "Dispatched",
    "In Transit",
    "Out for Delivery",
    "Delivered",
    "Cancelled",
]


def _db():
    """Return Firestore client lazily — safe to call after initialize_app()."""
    return firestore.client()


def generate_delivery_id() -> str:
    date_part = datetime.datetime.now().strftime("%Y%m%d")
    rand_part = str(random.randint(1000, 9999))
    return "DEL" + date_part + rand_part


def _eta_days(status: str) -> int:
    eta_map = {
        "Pending":           5,
        "Confirmed":         4,
        "Packed":            3,
        "Dispatched":        2,
        "In Transit":        1,
        "Out for Delivery":  0,
        "Delivered":         0,
        "Cancelled":        -1,
    }
    return eta_map.get(status, 3)


def create_delivery_order(
    order_code: str,
    user_id: str,
    items: list,
    buyer_address: str = "",
    buyer_name: str = "",
    buyer_phone: str = "",
) -> dict:
    """Creates a delivery record in Firestore and links it to the order."""
    db = _db()
    delivery_id = generate_delivery_id()
    now = datetime.datetime.now()

    timeline = [{
        "status":      "Pending",
        "label":       "Order placed",
        "description": "Your order has been received and is awaiting confirmation.",
        "timestamp":   now,
        "done":        True,
    }]

    delivery_data = {
        "delivery_id":   delivery_id,
        "order_code":    order_code,
        "user_id":       user_id,
        "items":         items,
        "buyer_address": buyer_address,
        "buyer_name":    buyer_name,
        "buyer_phone":   buyer_phone,
        "status":        "Pending",
        "timeline":      timeline,
        "created_at":    now,
        "updated_at":    now,
        "courier":       "AgriCrop Logistics",
        "courier_agent": "",
        "tracking_url":  "",
        "eta_days":      _eta_days("Pending"),
    }

    if COURIER_API_KEY:
        result = _call_courier_api(delivery_data)
        delivery_data["tracking_url"] = result.get("tracking_url", "")
        delivery_data["courier"]      = result.get("courier", "AgriCrop Logistics")

    db.collection("delivery").document(delivery_id).set(delivery_data)
    db.collection("orders").document(order_code).update({"delivery_id": delivery_id})

    print(f"[mydelivery] Created {delivery_id} for order {order_code}")
    return {"delivery_id": delivery_id, "status": "Pending"}


def update_delivery_status(
    delivery_id: str,
    status: str,
    description: str = "",
    agent_name: str = "",
) -> bool:
    """Advances delivery to the given status and appends a timeline event."""
    if status not in VALID_STATUSES:
        print(f"[mydelivery] Invalid status: {status}")
        return False

    db  = _db()
    now = datetime.datetime.now()

    default_labels = {
        "Confirmed":        "Order confirmed",
        "Packed":           "Order packed",
        "Dispatched":       "Dispatched from farm",
        "In Transit":       "In transit",
        "Out for Delivery": "Out for delivery",
        "Delivered":        "Delivered",
        "Cancelled":        "Cancelled",
    }
    default_descriptions = {
        "Confirmed":        "Your order has been confirmed by the farmer.",
        "Packed":           "Your crops have been packed and are ready for pickup.",
        "Dispatched":       "Your package has left the farm and is on its way.",
        "In Transit":       "Your package is moving through the logistics network.",
        "Out for Delivery": "Your delivery agent is on the way to your address.",
        "Delivered":        "Your order has been delivered successfully. Enjoy!",
        "Cancelled":        "This order has been cancelled.",
    }

    event = {
        "status":      status,
        "label":       default_labels.get(status, status),
        "description": description or default_descriptions.get(status, ""),
        "timestamp":   now,
        "done":        True,
    }

    update_data = {
        "status":     status,
        "updated_at": now,
        "eta_days":   _eta_days(status),
        "timeline":   firestore.ArrayUnion([event]),
    }
    if agent_name:
        update_data["courier_agent"] = agent_name

    db.collection("delivery").document(delivery_id).update(update_data)

    # Mirror status back onto the parent order
    del_doc = db.collection("delivery").document(delivery_id).get().to_dict()
    order_code = del_doc.get("order_code", "") if del_doc else ""
    if order_code:
        if status == "Delivered":
            order_status = "Delivered"
        elif status == "Cancelled":
            order_status = "Cancelled"
        else:
            order_status = "In Progress"
        db.collection("orders").document(order_code).update({"status": order_status})

    print(f"[mydelivery] {delivery_id} -> {status}")
    return True


def get_delivery(delivery_id: str) -> dict:
    """Returns the full delivery document."""
    doc = _db().collection("delivery").document(delivery_id).get()
    return doc.to_dict() if doc.exists else {}


def _call_courier_api(delivery_data: dict) -> dict:
    """Stub — replace with Shiprocket / Delhivery API call when ready."""
    return {"tracking_url": "", "courier": "AgriCrop Logistics"}
