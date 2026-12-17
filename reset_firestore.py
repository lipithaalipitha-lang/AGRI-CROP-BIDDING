import firebase_admin
from firebase_admin import credentials, firestore

# ── Init ──────────────────────────────────────────────────────────────────────
cred = credentials.Certificate("key.json/key.json")  # adjust path if needed
firebase_admin.initialize_app(cred)
db = firestore.client()

# ── Collections to FULLY delete ───────────────────────────────────────────────
FULL_DELETE = [
    "newcrop",
    "bidding",
    "orders",
    "userviewaddtocart",
    "upi_sessions",
    "delivery",
    "crop_reviews",
    "ratings",
    "staff_logs",
    "autobids",
    "farmer_bank",
    "farmer_payouts",
]

# ── Collections where only NON-ADMIN docs are deleted ────────────────────────
# Format: "collection_name": ("field", "value_that_means_admin")
KEEP_ADMIN = {
    "users": ("role", "admin"),   # change "role" / "admin" to match your Firestore field
}

print("=" * 50)
print("AgriCrop Firestore Reset")
print("=" * 50)

# 1. Full deletes
for col in FULL_DELETE:
    docs = list(db.collection(col).stream())
    if not docs:
        print(f"  [SKIP]    {col}  (already empty)")
        continue
    for doc in docs:
        doc.reference.delete()
    print(f"  [DELETED] {col}  ({len(docs)} docs)")

# 2. Partial delete — keep admin, remove everyone else
for col, (field, admin_value) in KEEP_ADMIN.items():
    docs = list(db.collection(col).stream())
    deleted = 0
    kept = 0
    for doc in docs:
        data = doc.to_dict()
        if data.get(field) == admin_value:
            kept += 1
        else:
            doc.reference.delete()
            deleted += 1
    print(f"  [PARTIAL] {col}  — deleted {deleted}, kept {kept} admin(s)")

print("=" * 50)
print("Reset complete. Only admin login(s) remain.")
print("=" * 50)
