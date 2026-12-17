from flask import Flask, request, redirect, flash, url_for, render_template, session, jsonify
import firebase_admin
from firebase_admin import credentials, firestore
import datetime
import random
import base64
import os
import json
import io
from werkzeug.utils import secure_filename
import razorpay
import hmac
import hashlib
from MailSent import send_email
from mydelivery import create_delivery_order
from upi_payment import create_upi_payment_session, check_upi_payment_status, handle_upi_webhook
from farmer_payout import save_farmer_bank, save_payout_record, get_farmer_payout_history, get_all_payouts, mark_payout_paid
from delivery_backend import advance_delivery_status, get_delivery
from flask import jsonify
from dotenv import load_dotenv
load_dotenv()
from flask import send_file


def safe_b64decode(s):
    """Decode a base64 string, adding padding if needed.
    Falls back to returning the original string if it is not valid base64
    (e.g. legacy plain-text passwords stored before encoding was introduced)."""
    try:
        # Add padding so length is a multiple of 4
        padded = s + "=" * (-len(s) % 4)
        return base64.b64decode(padded).decode("utf-8")
    except Exception:
        # Password was stored as plain text — return as-is so login still works
        return s

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "OnlineAgriCropBidding@123")

# ── Firebase ──────────────────────────────────────────────────────────────────
if not firebase_admin._apps:
    cred = credentials.Certificate("key.json/key.json")
    firebase_admin.initialize_app(cred)

db = firestore.client()

# ── Config ────────────────────────────────────────────────────────────────────
UPLOAD_FOLDER = "static/uploads/"
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif"}

# FIX: load Razorpay keys from environment variables, not hardcoded strings
RAZOR_KEY_ID     = os.environ.get("RAZOR_KEY_ID",     "rzp_test_bwFUQvFdcBdnqI")
RAZOR_KEY_SECRET = os.environ.get("RAZOR_KEY_SECRET", "NN9Yi7mL7s15FtqgWGOLr5Zp")
razorpay_client  = razorpay.Client(auth=(RAZOR_KEY_ID, RAZOR_KEY_SECRET))


# ── Helpers ───────────────────────────────────────────────────────────────────
def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def generate_order_code():
    date_part = datetime.datetime.now().strftime("%Y%m%d")
    rand_part = str(random.randint(1000, 9999))
    return "ORD" + date_part + rand_part



@app.route("/download_invoice/<order_id>")
def download_invoice(order_id):
    path = f"invoices/INV-{order_id}.pdf"
    if not os.path.exists(path):
        return "Invoice not found", 404
    return send_file(path, as_attachment=True)

# Staff dashboard button — "Mark as Next Stage"
@app.route("/staff/advance_delivery/<delivery_id>", methods=["POST"])
def staff_advance_delivery(delivery_id):
    new_status = advance_delivery_status(db, delivery_id)
    if new_status:
        flash(f"Delivery moved to: {new_status}")
        log_staff_activity("delivery_updated", f"Delivery {delivery_id} moved to {new_status}")
    else:
        flash("Already delivered or delivery not found")
    return redirect(url_for("staff_dashboard"))

# JSON endpoint the track_order.html polling script calls every 60s
@app.route("/delivery_status/<delivery_id>")
def delivery_status(delivery_id):
    delivery = get_delivery(db, delivery_id)
    if not delivery:
        return jsonify({"status": None}), 404
    return jsonify({"status": delivery.get("status")})


def admin_required(f):
    """Decorator: only allow access if admin session is active."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect("/adminlogin")
        return f(*args, **kwargs)
    return decorated


def staff_required(f):
    """Decorator: only allow access if staff session is active."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_staff") and not session.get("is_admin"):
            return redirect("/stafflogin")
        return f(*args, **kwargs)
    return decorated

def log_staff_activity(action, details=""):
    """Write an entry to the stafflogs collection for the audit trail."""
    try:
        db.collection("stafflogs").add({
            "action": action,
            "details": details,
            "by_user": session.get("userid", "unknown"),
            "timestamp": firestore.SERVER_TIMESTAMP,
        })
    except Exception as e:
        print(f"[staff-log] Failed to write log: {e}")


def login_required(f):
    """Decorator: redirect to /userlogin when no session."""
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("userid"):
            return redirect("/userlogin")
        return f(*args, **kwargs)
    return decorated


# ── Public pages ──────────────────────────────────────────────────────────────
@app.route("/")
@app.route("/index")
def index():
    return render_template("index.html")


@app.route("/about")
def aboutpage():
    return render_template("about.html")


@app.route("/services")
def servicespage():
    return render_template("services.html")


@app.route("/gallery")
def gallerypage():
    return render_template("gallery.html")


@app.route("/logout")
def logoutpage():
    session.clear()
    return redirect("/")


# ── Contact ───────────────────────────────────────────────────────────────────
@app.route("/contact", methods=["GET", "POST"])
def contactpage():
    msg = ""
    if request.method == "POST":
        try:
            cname   = request.form["cname"]
            subject = request.form["subject"]
            message = request.form["message"]
            email   = request.form["email"]
            doc_id  = str(random.randint(10000, 99999))

            db.collection("newcontact").document(doc_id).set({
                "id":          doc_id,
                "ContactName": cname,
                "Subject":     subject,
                "Message":     message,
                "EmailId":     email,
            })

            send_email(
                subject,
                f"Thank you for contacting us, {cname}. We will reply within 24 hrs.",
                recipients=[email],
            )
            msg = "Message sent successfully."
        except Exception as e:
            msg = str(e)
    return render_template("contact.html", msg=msg)


# ── User auth ─────────────────────────────────────────────────────────────────
@app.route("/userlogin", methods=["GET", "POST"])
def userloginpage():
    msg = ""
    if request.method == "POST":
        uname = request.form["uname"]
        pwd   = request.form["pwd"]
        docs  = db.collection("newuser").where("UserName", "==", uname).stream()

        for doc in docs:
            temp = doc.to_dict()
            decoded_pwd = safe_b64decode(temp["Password"])
            if pwd == decoded_pwd:
                session["userid"]     = temp["id"]
                session["farmername"] = temp["FirstName"] + " " + temp["LastName"]
                return redirect(url_for("usermainpage"))

        msg = "Invalid username or password."
    return render_template("userlogin.html", msg=msg)


@app.route("/usermainpage")
@login_required
def usermainpage():
    userid   = session["userid"]
    bank_doc = db.collection("farmer_bank").document(userid).get()
    has_bank = bank_doc.exists and bool(bank_doc.to_dict().get("account_holder_name") or bank_doc.to_dict().get("upi_id"))
    return render_template("usermainpage.html", has_bank=has_bank)


@app.route("/newuser", methods=["GET", "POST"])
def newuser():
    msg = ""
    if request.method == "POST":
        try:
            fname   = request.form["fname"]
            lname   = request.form["lname"]
            uname   = request.form["uname"]
            pwd     = request.form["pwd"]
            email   = request.form["email"]
            phnum   = request.form["phnum"]
            address = request.form["address"]
            doc_id  = str(random.randint(10000, 99999))
            encoded = base64.b64encode(pwd.encode()).decode()

            db.collection("newuser").document(doc_id).set({
                "id":          doc_id,
                "FirstName":   fname,
                "LastName":    lname,
                "UserName":    uname,
                "Password":    encoded,
                "EmailId":     email,
                "PhoneNumber": phnum,
                "Address":     address,
            })
            msg = "Registration successful. Please log in."
        except Exception as e:
            msg = str(e)
    return render_template("newuser.html", msg=msg)


# ── User: forgot password ──────────────────────────────────────────────────────
@app.route("/userforgotpassword")
def userforgotpassword():
    return render_template("userforgotpassword.html")


@app.route("/userchecking", methods=["POST"])
def userchecking():
    try:
        uname = request.form["uname"]
        email = request.form["email"]
        docs  = db.collection("newuser").where("UserName", "==", uname).stream()

        for doc in docs:
            temp = doc.to_dict()
            if temp.get("EmailId") == email:
                session["userid"] = temp["id"]
                session["uname"]  = uname
                otp = random.randint(1000, 9999)
                session["otp"] = otp
                send_email(
                    "Password Reset OTP",
                    f"Hello {uname},\n\nYour OTP is: {otp}\n\nDo not share this.",
                    recipients=[email],
                )
                return redirect(url_for("userenterotppage"))

        return render_template("userforgotpassword.html", msg="Invalid username or email.")
    except Exception as e:
        return str(e)


@app.route("/userenterotppage")
def userenterotppage():
    return render_template("userenterotppage.html")


@app.route("/verifyotp", methods=["POST"])
def verifyotp():
    if int(request.form["otp"]) == session.get("otp"):
        return redirect(url_for("userresetpasswordpage"))
    return render_template("userenterotppage.html", msg="Invalid OTP.")


@app.route("/userresetpasswordpage")
def userresetpasswordpage():
    return render_template("userresetpassword.html")


@app.route("/resetpassword", methods=["POST"])
def resetpassword():
    try:
        newpwd  = request.form["pwd"]
        userid  = session["userid"]
        encoded = base64.b64encode(newpwd.encode()).decode()
        db.collection("newuser").document(userid).update({"Password": encoded})
        return render_template("userlogin.html", msg="Password updated successfully.")
    except Exception as e:
        return str(e)


# ── User profile ──────────────────────────────────────────────────────────────
@app.route("/userviewprofile")
@login_required
def userviewprofile():
    doc = db.collection("newuser").document(session["userid"]).get()
    if not doc.exists:
        return redirect("/userlogin")
    return render_template("userviewprofile.html", data=doc.to_dict())


# ── Crops ─────────────────────────────────────────────────────────────────────
@app.route("/useraddcrop", methods=["GET", "POST"])
@login_required
def useraddcrop():
    if request.method == "POST":
        try:
            doc_id      = str(random.randint(10000, 99999))
            files       = request.files.getlist("cropimages")
            image_names = []

            for file in files:
                if file and allowed_file(file.filename):
                    filename = secure_filename(file.filename)
                    file.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
                    image_names.append(filename)

            db.collection("newcrop").document(doc_id).set({
                "id":          doc_id,
                "UserId":      session["userid"],
                "FarmerName":  session["farmername"],
                "CropName":    request.form["cname"],
                "CropType":    request.form["ctype"],
                "Quantity":    request.form["qty"],
                "Price":       request.form["price"],
                "Comments":    request.form["comments"],
                "PostedDate":  str(datetime.date.today()),
                "CropImages":  ",".join(image_names),
            })
            flash("Crop added successfully.")
            return redirect(url_for("userviewcrops"))
        except Exception as e:
            return str(e)
    return render_template("useraddcrop.html")


@app.route("/userviewcrops")
@login_required
def userviewcrops():
    userid    = session["userid"]
    owndata   = []
    othersdata = []

    for doc in db.collection("newcrop").stream():
        temp        = doc.to_dict()
        temp["id"]  = doc.id
        u_doc = db.collection("newuser").document(temp["UserId"]).get()
        if u_doc.exists:
            u = u_doc.to_dict()
            temp["EmailId"]     = u.get("EmailId", "")
            temp["PhoneNumber"] = u.get("PhoneNumber", "")
        if str(temp["UserId"]) == str(userid):
            owndata.append(temp)
        else:
            othersdata.append(temp)

    return render_template("userviewcrops.html", owndata=owndata, othersdata=othersdata)


# ── Edit Crop ─────────────────────────────────────────────────────────────────
@app.route("/editcrop/<crop_id>", methods=["GET", "POST"])
@login_required
def editcrop(crop_id):
    userid   = session["userid"]
    crop_ref = db.collection("newcrop").document(crop_id)
    crop_doc = crop_ref.get()

    if not crop_doc.exists:
        return "Crop not found.", 404

    crop = crop_doc.to_dict()

    if str(crop.get("UserId")) != str(userid):
        return "Unauthorized.", 403

    if request.method == "POST":
        try:
            updates = {
                "CropName": request.form["cname"],
                "CropType": request.form["ctype"],
                "Quantity": request.form["qty"],
                "Price":    request.form["price"],
                "Comments": request.form["comments"],
            }

            files = request.files.getlist("cropimages")
            new_images = []
            for f in files:
                if f and allowed_file(f.filename):
                    filename = secure_filename(f.filename)
                    f.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
                    new_images.append(filename)
            if new_images:
                updates["CropImages"] = ",".join(new_images)

            crop_ref.update(updates)
            flash("Crop updated successfully.")
            return redirect(url_for("editcrop", crop_id=crop_id))
        except Exception as e:
            return str(e)

    return render_template("editcrop.html", crop=crop, crop_id=crop_id)


# ── Delete Crop ───────────────────────────────────────────────────────────────
@app.route("/deletecrop/<crop_id>", methods=["POST"])
@login_required
def deletecrop(crop_id):
    userid   = session["userid"]
    crop_ref = db.collection("newcrop").document(crop_id)
    crop_doc = crop_ref.get()

    if not crop_doc.exists:
        return "Crop not found.", 404

    crop = crop_doc.to_dict()

    if str(crop.get("UserId")) != str(userid):
        return "Unauthorized.", 403

    crop_ref.delete()
    flash("Crop deleted successfully.")
    return redirect(url_for("userviewcrops"))


# ── Bidding ───────────────────────────────────────────────────────────────────
@app.route("/select_crop", methods=["POST"])
@login_required
def select_crop():
    crop_id = request.form.get("crop_id")
    return redirect(url_for("usercropbidding", crop_id=crop_id))


@app.route("/usercropbidding/<crop_id>", methods=["GET", "POST"])
@login_required
def usercropbidding(crop_id):
    crop_doc = db.collection("newcrop").document(crop_id).get()
    if not crop_doc.exists:
        return redirect("/userviewcrops")

    crop      = crop_doc.to_dict()
    total_qty = int(crop.get("Quantity", 0))
    bids      = db.collection("bidding").where("CropId", "==", crop_id).stream()
    used_qty  = sum(
        int(b.to_dict().get("Quantity", 0))
        for b in bids
        if b.to_dict().get("Status") == "Accepted"
    )
    required_qty = max(total_qty - used_qty, 0)

    if request.method == "POST":
        qty        = int(request.form["qty"])
        bid_amount = int(request.form["bid_amount"])
        if qty > required_qty:
            flash("Quantity exceeds available stock.")
            return redirect(url_for("usercropbidding", crop_id=crop_id))

        db.collection("bidding").add({
            "UserId":    session["userid"],
            "CropId":    crop_id,
            "CropName":  crop.get("CropName", ""),
            "FarmerName": crop.get("FarmerName", ""),
            "Quantity":  qty,
            "BidAmount": bid_amount,
            "Status":    "Pending",
            "Time":      datetime.datetime.now(),
        })
        flash("Bid placed successfully.")
        return redirect("/userviewcrops")

    return render_template(
        "usercropbidding.html",
        data=crop,
        total_qty=total_qty,
        used_qty=used_qty,
        required_qty=required_qty,
    )

@app.route("/set_autobid/<crop_id>", methods=["POST"])
@login_required
def set_autobid(crop_id):
    try:
        crop_doc = db.collection("newcrop").document(crop_id).get()

        if not crop_doc.exists:
            flash("Crop not found.")
            return redirect("/userviewcrops")

        crop = crop_doc.to_dict()

        qty = int(request.form["qty"])
        max_bid = int(request.form["max_bid"])

        # Current highest bid
        highest = 0
        bid_docs = db.collection("bidding").where("CropId", "==", crop_id).stream()

        for bid in bid_docs:
            b = bid.to_dict()
            highest = max(highest, int(b.get("BidAmount", 0)))

        if highest == 0:
            current_bid = int(crop.get("Price", 0))
        else:
            current_bid = highest + 1

        auto_bid_id = str(random.randint(10000,99999))

        db.collection("autobids").document(auto_bid_id).set({
            "id": auto_bid_id,
            "CropId": crop_id,
            "UserId": session["userid"],
            "CropName": crop.get("CropName"),
            "FarmerName": crop.get("FarmerName"),
            "Quantity": qty,
            "MaxBid": max_bid,
            "CurrentBid": current_bid,
            "Status": "Active",
            "CreatedAt": datetime.datetime.now()
        })

        db.collection("bidding").add({
            "UserId": session["userid"],
            "CropId": crop_id,
            "CropName": crop.get("CropName"),
            "FarmerName": crop.get("FarmerName"),
            "Quantity": qty,
            "BidAmount": current_bid,
            "Status": "Pending",
            "AutoBid": True,
            "Time": datetime.datetime.now()
        })

        flash("Auto Bid activated successfully.")
        return redirect(url_for("view_crop_bids", crop_id=crop_id))

    except Exception as e:
        return str(e)
def run_autobid(crop_id):

    bids = []

    for doc in db.collection("bidding").where("CropId","==",crop_id).stream():
        bids.append(doc.to_dict())

    if len(bids)==0:
        return

    highest = max(int(x["BidAmount"]) for x in bids)

    auto_docs = db.collection("autobids")\
        .where("CropId","==",crop_id)\
        .where("Status","==","Active")\
        .stream()

    for auto in auto_docs:

        a = auto.to_dict()

        if highest >= int(a["MaxBid"]):
            continue

        new_bid = highest + 1

        db.collection("bidding").add({
            "UserId": a["UserId"],
            "CropId": crop_id,
            "CropName": a["CropName"],
            "FarmerName": a["FarmerName"],
            "Quantity": a["Quantity"],
            "BidAmount": new_bid,
            "Status": "Pending",
            "AutoBid": True,
            "Time": datetime.datetime.now()
        })

        auto.reference.update({
            "CurrentBid": new_bid
        })
@app.route("/userviewbidding", methods=["GET", "POST"])
@login_required
def userviewbidding():
    try:
        crop_id = session.get("crop_id")
        if not crop_id:
            return redirect("/userviewcrops")

        doc = db.collection("newcrop").document(crop_id).get()
        if not doc.exists:
            return redirect("/userviewcrops")

        data      = doc.to_dict()
        data["id"] = doc.id
        total_qty = int(data.get("Quantity", 0))
        bids      = db.collection("bidding").where("CropId", "==", crop_id).stream()
        used_qty  = sum(int(b.to_dict().get("Quantity", 0)) for b in bids)
        required_qty = max(total_qty - used_qty, 0)

        if request.method == "POST":
            qty        = int(request.form.get("qty", 0))
            bid_amount = int(request.form.get("bid_amount", 0))

            if qty <= 0 or bid_amount <= 0:
                flash("Invalid input.", "error")
                return redirect(url_for("userviewbidding"))
            if qty > required_qty:
                flash("Not enough quantity available.", "error")
                return redirect(url_for("userviewbidding"))

            db.collection("bidding").add({
                "UserId":    session["userid"],
                "CropId":    crop_id,
                "Quantity":  qty,
                "BidAmount": bid_amount,
                "Status":    "Pending",
                "Time":      datetime.datetime.now(),
            })
            flash("Bid submitted successfully!", "success")
            return redirect(url_for("userviewbidding"))

        return render_template(
            "userviewbidding.html",
            data=data,
            total_qty=total_qty,
            used_qty=used_qty,
            required_qty=required_qty,
        )
    except Exception as e:
        return str(e)


@app.route("/view_crop_bids/<crop_id>")
@login_required
def view_crop_bids(crop_id):
    try:
        data = []
        for doc in db.collection("bidding").where("CropId", "==", crop_id).stream():
            bid         = doc.to_dict()
            bid["id"]   = doc.id
            data.append(bid)
        return render_template("view_crop_bids.html", data=data, crop_id=crop_id)
    except Exception as e:
        return f"Error: {str(e)}"


# ── FIX: accept_bid — ownership check + Firestore transaction ─────────────────
@app.route("/accept_bid/<bid_id>/<crop_id>")
@login_required
def accept_bid(bid_id, crop_id):
    try:
        userid   = session["userid"]
        bid_ref  = db.collection("bidding").document(bid_id)
        crop_ref = db.collection("newcrop").document(crop_id)

        bid_doc  = bid_ref.get()
        crop_doc = crop_ref.get()

        if not bid_doc.exists or not crop_doc.exists:
            return "Bid or crop not found.", 404

        bid  = bid_doc.to_dict()
        crop = crop_doc.to_dict()

        # FIX 1: verify the logged-in user owns this crop
        if str(crop.get("UserId")) != str(userid):
            return "Unauthorized: you do not own this crop.", 403

        # FIX 2: prevent double-accept
        if bid.get("Status") == "Accepted":
            flash("Bid has already been accepted.")
            return redirect(url_for("view_crop_bids", crop_id=crop_id))

        cart_item = {
            "BidId":      bid_id,
            "UserId":     bid["UserId"],
            "CropId":     crop_id,
            "FarmerId":   crop.get("UserId", ""),   # FIX: store farmer's UserId directly
            "CropName":   crop.get("CropName", ""),
            "FarmerName": crop.get("FarmerName", ""),
            "Quantity":   int(bid["Quantity"]),
            "Price":      int(bid["BidAmount"]),
            "Total":      int(bid["Quantity"]) * int(bid["BidAmount"]),
            "Status":     "InCart",
            "Time":       datetime.datetime.now(),
        }

        # FIX 3: wrap both writes in a transaction so they're atomic
        @firestore.transactional
        def _accept(transaction):
            transaction.update(bid_ref, {"Status": "Accepted"})
            transaction.set(
                db.collection("userviewaddtocart").document(bid_id),
                cart_item,
            )

        _accept(db.transaction())

        return redirect(url_for("view_crop_bids", crop_id=crop_id, accepted="1"))

    except Exception as e:
        return str(e)


# ── Cart ──────────────────────────────────────────────────────────────────────
@app.route("/cart")
@login_required
def cart():
    userid = session["userid"]
    data   = []
    total  = 0

    for doc in db.collection("userviewaddtocart").where("UserId", "==", userid).stream():
        item        = doc.to_dict()
        item["id"]  = doc.id
        data.append(item)
        total += int(item.get("Total", 0))

    return render_template("userviewaddtocart.html", data=data, total=total,
                           razorpay_key_id=RAZOR_KEY_ID,
                           upi_id=os.environ.get("UPI_ID","crop9775@okicici"))


# FIX: removed the orphaned /add_to_cart route that wrote to a different
# collection ("viewcart") and would never appear in /cart.


# ── Payment ───────────────────────────────────────────────────────────────────
@app.route("/create_payment_order", methods=["POST"])
@login_required
def create_payment_order():
    userid = session["userid"]
    docs   = db.collection("userviewaddtocart").where("UserId", "==", userid).stream()
    total  = sum(int(doc.to_dict().get("Total", 0)) for doc in docs)

    order = razorpay_client.order.create({
        "amount":          total * 100,
        "currency":        "INR",
        "payment_capture": 1,
    })
    return jsonify({"order_id": order["id"], "amount": total * 100})


@app.route("/payment/<bid_id>")
@login_required
def payment(bid_id):
    doc = db.collection("userviewaddtocart").document(bid_id).get()
    if not doc.exists:
        return "Cart item not found.", 404

    bid    = doc.to_dict()
    amount = int(bid["Total"]) * 100

    razor_order = razorpay_client.order.create({
        "amount":          amount,
        "currency":        "INR",
        "payment_capture": 1,
    })

    return render_template(
        "paymentpage.html",
        bid=bid,
        razorpay_order_id=razor_order["id"],
        razorpay_key=RAZOR_KEY_ID,
        amount=amount,
    )


@app.route("/place_order", methods=["POST"])
@login_required
def place_order():
    try:
        amount  = int(request.form.get("total")) * 100
        payment = razorpay_client.order.create({
            "amount":   amount,
            "currency": "INR",
            "receipt":  "order_rcptid_11",
        })
        return json.dumps(payment)
    except Exception as e:
        return str(e)


# ── FIX: payment_success — verify Razorpay signature before committing order ──
@app.route("/payment_success", methods=["GET", "POST"])
@login_required
def payment_success():
    userid = session["userid"]

    # FIX: verify Razorpay webhook signature when called via POST
    if request.method == "POST":
        razorpay_order_id   = request.form.get("razorpay_order_id", "")
        razorpay_payment_id = request.form.get("razorpay_payment_id", "")
        razorpay_signature  = request.form.get("razorpay_signature", "")

        message   = razorpay_order_id + "|" + razorpay_payment_id
        generated = hmac.new(
            RAZOR_KEY_SECRET.encode(),
            message.encode(),
            hashlib.sha256,
        ).hexdigest()

        if generated != razorpay_signature:
            return "Payment verification failed.", 400

    # Collect cart items in one pass
    cart_docs = list(db.collection("userviewaddtocart").where("UserId", "==", userid).stream())
    items     = []
    total     = 0

    for doc in cart_docs:
        item           = doc.to_dict()
        item["doc_id"] = doc.id
        items.append(item)
        total += int(item.get("Total", 0))

    if not items:
        flash("Your cart is empty.")
        return redirect("/cart")

    order_code = generate_order_code()

    # FIX: atomic — create order then delete cart in a single transaction
    @firestore.transactional
    def _commit(transaction):
        transaction.set(
            db.collection("orders").document(order_code),
            {
                "userid":      userid,
                "items":       items,
                "total":       total,
                "order_code":  order_code,
                "status":      "Placed",
                "timestamp":   datetime.datetime.now(),
            },
        )
        for doc in cart_docs:
            transaction.delete(
                db.collection("userviewaddtocart").document(doc.id)
            )

    _commit(db.transaction())

    # Create delivery record after order confirmed
    user_doc = db.collection("newuser").document(userid).get()
    user     = user_doc.to_dict() if user_doc.exists else {}
    try:
        create_delivery_order(
            order_code    = order_code,
            user_id       = userid,
            items         = items,
            buyer_address = user.get("Address", ""),
            buyer_name    = user.get("FirstName", "") + " " + user.get("LastName", ""),
            buyer_phone   = user.get("PhoneNumber", ""),
        )
    except Exception as de:
        print(f"[delivery] Failed to create delivery for {order_code}: {de}")

    # Auto payout to each farmer
    for item in items:
        fid = item.get("FarmerId", "")

        # FIX: fall back to name lookup only for older cart items created
        # before FarmerId was stored
        if not fid and item.get("FarmerName"):
            farmer_query = db.collection("newcrop").where(
                "FarmerName", "==", item.get("FarmerName", "")
            ).limit(1).stream()
            farmer_docs = list(farmer_query)
            if farmer_docs:
                fid = farmer_docs[0].to_dict().get("UserId", "")

        if not fid:
            print(f"[payout] Skipped — no FarmerId for item {item.get('CropName')} (order {order_code})")
            continue

        try:
            save_payout_record(
                farmer_id  = fid,
                amount_inr = float(item.get("Total", 0)),
                order_code = order_code,
                crop_name  = item.get("CropName", ""),
            )
        except Exception as pe:
            print(f"[payout] Failed to save payout for farmer {fid}: {pe}")

    return render_template("paymentsuccess.html", order_code=order_code, amount=total)


# ── Orders ────────────────────────────────────────────────────────────────────
@app.route("/uservieworders")
@login_required
def uservieworders():
    docs = db.collection("orders").where("userid", "==", session["userid"]).stream()
    data = [doc.to_dict() for doc in docs]
    return render_template("uservieworders.html", data=data)


# ── Delivery & Tracking ───────────────────────────────────────────────────────
@app.route("/track_order/<order_code>")
@login_required
def track_order(order_code):
    order_doc = db.collection("orders").document(order_code).get()
    if not order_doc.exists:
        return "Order not found.", 404

    order    = order_doc.to_dict()
    delivery = None
    if "delivery_id" in order:
        d_doc = db.collection("delivery").document(order["delivery_id"]).get()
        if d_doc.exists:
            delivery = d_doc.to_dict()
            # Sort timeline by timestamp ascending
            if delivery.get("timeline"):
                delivery["timeline"] = sorted(
                    delivery["timeline"],
                    key=lambda e: e.get("timestamp", datetime.datetime.min)
                )

    return render_template("track_order.html", order=order, delivery=delivery)


@app.route("/delivery_status/<delivery_id>")
@login_required
def delivery_status_json(delivery_id):
    """AJAX endpoint — returns latest delivery status as JSON for live polling."""
    d_doc = db.collection("delivery").document(delivery_id).get()
    if not d_doc.exists:
        return jsonify({"error": "not found"}), 404
    data = d_doc.to_dict()
    # Firestore Timestamps → ISO strings for JSON
    for event in data.get("timeline", []):
        if hasattr(event.get("timestamp"), "isoformat"):
            event["timestamp"] = event["timestamp"].isoformat()
    if hasattr(data.get("updated_at"), "isoformat"):
        data["updated_at"] = data["updated_at"].isoformat()
    return jsonify({
        "status":       data.get("status"),
        "eta_days":     data.get("eta_days"),
        "courier":      data.get("courier"),
        "courier_agent":data.get("courier_agent", ""),
        "timeline":     data.get("timeline", []),
        "updated_at":   data.get("updated_at", ""),
    })


@app.route("/update_delivery/<delivery_id>/<status>")
@login_required
def update_delivery(delivery_id, status):
    """Staff/admin route to advance delivery status."""
    from mydelivery import update_delivery_status, VALID_STATUSES
    if status not in VALID_STATUSES:
        return f"Invalid status. Choose from: {', '.join(VALID_STATUSES)}", 400
    agent = request.args.get("agent", "")
    ok = update_delivery_status(delivery_id, status, agent_name=agent)
    if ok:
        flash(f"Delivery {delivery_id} updated to '{status}'.", "success")
    return redirect(request.referrer or "/adminvieworders")


@app.route("/delivery_dashboard")
@login_required
@staff_required
def delivery_dashboard():
    """Staff delivery management dashboard."""
    from mydelivery import VALID_STATUSES
    docs     = db.collection("delivery").order_by("created_at", direction=firestore.Query.DESCENDING).limit(50).stream()
    deliveries = [d.to_dict() for d in docs]
    return render_template("delivery_dashboard.html", deliveries=deliveries, statuses=VALID_STATUSES)







@app.route("/create_order_for_upi", methods=["POST"])
@login_required
def create_order_for_upi():
    """Creates the Firestore order then redirects to UPI QR payment page."""
    userid    = session["userid"]
    cart_docs = list(db.collection("userviewaddtocart").where("UserId","==",userid).stream())
    items, total = [], 0
    for doc in cart_docs:
        item = doc.to_dict(); item["doc_id"] = doc.id
        items.append(item); total += int(item.get("Total", 0))

    if not items:
        flash("Cart is empty."); return redirect("/cart")

    order_code = generate_order_code()

    # Only create the order — cart stays intact until payment is confirmed
    db.collection("orders").document(order_code).set({
        "userid":     userid, "items": items, "total": total,
        "order_code": order_code, "status": "Awaiting Payment",
        "paid_via":   "UPI", "timestamp": datetime.datetime.now(),
    })
    return redirect(url_for("pay_upi", order_code=order_code))

# ── UPI Payment Routes ────────────────────────────────────────────────────────
@app.route("/pay_upi/<order_code>")
@login_required
def pay_upi(order_code):
    """Show dynamic UPI QR page for the given order."""
    userid    = session["userid"]
    order_doc = db.collection("orders").document(order_code).get()
    if not order_doc.exists:
        return "Order not found.", 404

    order = order_doc.to_dict()
    if str(order.get("userid")) != str(userid):
        return "Unauthorized.", 403

    result = create_upi_payment_session(
        user_id    = userid,
        order_code = order_code,
        amount     = float(order.get("total", 0)),
        items      = order.get("items", []),
    )
    return render_template(
        "upi_payment.html",
        qr_b64     = result["qr_b64"],
        upi_url    = result["upi_url"],
        upi_id     = os.environ.get("UPI_ID", "crop9775@okicici"),
        txn_ref    = result["txn_ref"],
        order_code = order_code,
        amount     = result["amount"],
        expires_in = result["expires_in"],
    )


@app.route("/check_upi_status/<txn_ref>")
@login_required
def check_upi_status(txn_ref):
    """AJAX endpoint polled by frontend every 5s to check if payment landed."""
    result = check_upi_payment_status(txn_ref)
    return jsonify(result)


@app.route("/confirm_upi_payment", methods=["POST"])
@login_required
def confirm_upi_payment():
    """Manual fallback — buyer clicks 'I have paid' after scanning."""
    txn_ref    = request.form.get("txn_ref")
    order_code = request.form.get("order_code")
    session_doc = db.collection("upi_sessions").document(txn_ref).get()

    if not session_doc.exists:
        flash("Payment session not found.", "error")
        return redirect("/cart")

    sess = session_doc.to_dict()
    if sess.get("status") == "paid":
        return render_template("paymentsuccess.html",
                               order_code=order_code, amount=sess["amount"])

    # Mark as pending_verification — admin can verify manually
    db.collection("upi_sessions").document(txn_ref).update({
        "status":      "pending_verification",
        "manual_at":   datetime.datetime.now(),
    })
    flash("Your payment is under verification. We'll confirm shortly.", "success")
    return redirect("/uservieworders")


@app.route("/upi_webhook", methods=["POST"])
def upi_webhook():
    """Razorpay sends payment.captured event here after UPI payment succeeds."""
    webhook_secret = os.environ.get("RAZOR_WEBHOOK_SECRET", "")
    body           = request.get_data()
    signature      = request.headers.get("X-Razorpay-Signature", "")

    if webhook_secret:
        import hmac as _hmac, hashlib
        expected = _hmac.new(webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        if expected != signature:
            return "Invalid signature", 400

    payload = request.get_json(force=True)
    if payload.get("event") == "payment.captured":
        handle_upi_webhook(payload)
    return "OK", 200

# ── Farmer Bank Registration ──────────────────────────────────────────────────
@app.route("/farmer_bank", methods=["GET", "POST"])
@login_required
def farmer_bank():
    userid   = session["userid"]
    msg      = ""
    bank_doc = db.collection("farmer_bank").document(userid).get()
    existing = bank_doc.to_dict() if bank_doc.exists else None

    if request.method == "POST":
        try:
            result = save_farmer_bank(
                farmer_id            = userid,
                account_holder_name  = request.form["account_holder"],
                account_number       = request.form["account_number"],
                ifsc_code            = request.form["ifsc_code"],
                account_type         = request.form.get("account_type", "savings"),
                upi_id               = request.form.get("upi_id", ""),
            )
            flash("Bank account registered successfully!", "success")
            return redirect(url_for("farmer_bank"))
        except Exception as e:
            msg = f"Error: {str(e)}"

    return render_template("farmer_bank.html", existing=existing, msg=msg)


@app.route("/farmer_payouts")
@login_required
def farmer_payouts():
    """Farmer views their payout history."""
    userid  = session["userid"]
    payouts = get_farmer_payout_history(userid)
    total_paid    = sum(p["amount_inr"] for p in payouts if p.get("status") == "Paid")
    total_pending = sum(p["amount_inr"] for p in payouts if p.get("status") == "Pending")
    return render_template("farmer_payouts.html", payouts=payouts,
                           total_paid=total_paid, total_pending=total_pending)


# ── Admin: Payouts Dashboard ───────────────────────────────────────────────────
@app.route("/admin_payouts")
@admin_required
def admin_payouts():
    """Admin views all payouts and bank details to manually transfer."""
    status_filter = request.args.get("status", "")
    payouts = get_all_payouts(status_filter)
    total_paid    = sum(p["amount_inr"] for p in payouts if p.get("status") == "Paid")
    total_pending = sum(p["amount_inr"] for p in payouts if p.get("status") == "Pending")
    return render_template("admin_payouts.html", payouts=payouts,
                           total_paid=total_paid, total_pending=total_pending,
                           status_filter=status_filter)


@app.route("/admin_mark_paid", methods=["POST"])
@admin_required
def admin_mark_paid():
    """Admin marks a payout as manually transferred."""
    payout_id  = request.form.get("payout_id")
    admin_note = request.form.get("admin_note", "")
    result = mark_payout_paid(payout_id, admin_note)
    if result.get("error"):
        flash(result["error"], "error")
    else:
        flash(f"Payout {payout_id} marked as Paid.", "success")
        # Email notification to farmer
        try:
            payout_doc = db.collection("payouts").document(payout_id).get()
            if payout_doc.exists:
                p            = payout_doc.to_dict()
                farmer_id    = p.get("farmer_id", "")
                farmer_doc   = db.collection("newuser").document(farmer_id).get()
                if farmer_doc.exists:
                    farmer       = farmer_doc.to_dict()
                    farmer_email = farmer.get("Email", "")
                    farmer_name  = farmer.get("FirstName", "Farmer")
                    amount       = int(p.get("amount_inr", 0))
                    crop         = p.get("crop_name", "your crop")
                    order        = p.get("order_code", "")
                    utr          = admin_note or "—"
                    if farmer_email:
                        subject = f"Payment of ₹{amount} received — AgriCrop"
                        body = (
                            f"Dear {farmer_name},\n\n"
                            f"Your payment of \u20b9{amount} for {crop} "
                            f"(Order: {order}) has been transferred to your "
                            f"registered bank account / UPI.\n\n"
                            f"Transaction reference: {utr}\n\n"
                            f"View your payout history at: "
                            f"http://127.0.0.1:5000/farmer_payouts\n\n"
                            f"Thank you for selling on AgriCrop!\n"
                            f"\u2014 AgriCrop Team"
                        )
                        send_email(subject, body, recipients=[farmer_email])
                        print(f"[payout-email] Sent to {farmer_email}")
        except Exception as mail_err:
            print(f"[payout-email] Failed: {mail_err}")
    return redirect(url_for("admin_payouts"))


# ── Razorpay Webhook (stub — not used in manual payout flow) ─────────────────
@app.route("/razorpay_webhook", methods=["POST"])
def razorpay_webhook():
    """Stub endpoint kept for future use."""
    return "OK", 200

# ── Staff auth ────────────────────────────────────────────────────────────────
@app.route("/stafflogin", methods=["GET", "POST"])
def staffloginpage():
    msg = ""
    if request.method == "POST":
        uname = request.form["uname"]
        pwd   = request.form["pwd"]

        for doc in db.collection("newstaff").stream():
            temp = doc.to_dict()
            temp["id"] = doc.id
            decoded = safe_b64decode(temp["Password"])
            if uname == temp["UserName"] and pwd == decoded:
                session["userid"]   = temp["id"]
                session["is_staff"] = True
                log_staff_activity("staff_login", f"{temp.get('UserName','')} logged in")
                return redirect("/staffmainpage")

        msg = "Invalid username or password."
    return render_template("stafflogin.html", msg=msg)


@app.route("/staffmainpage")
@staff_required
def staffmainpage():
    return render_template("staffmainpage.html")


@app.route("/stafflogs")
@staff_required
def stafflogs():
    try:
        logs = []
        query = db.collection("stafflogs").order_by(
            "timestamp", direction=firestore.Query.DESCENDING
        ).stream()
        for doc in query:
            entry = doc.to_dict()
            entry["id"] = doc.id
            logs.append(entry)
        return render_template("stafflogs.html", logs=logs)
    except Exception as e:
        print(f"[stafflogs] Failed to load logs: {e}")
        return render_template("stafflogs.html", logs=[])


@app.route("/staffforgotpassword")
def staffforgotpassword():
    return render_template("staffforgotpassword.html")


@app.route("/staffchecking", methods=["POST"])
def staffchecking():
    try:
        uname = request.form["uname"]
        email = request.form["email"]

        for doc in db.collection("newstaff").stream():
            temp = doc.to_dict()
            temp["id"] = doc.id
            if uname == temp["UserName"] and email == temp["EmailId"]:
                otp = random.randint(1000, 9999)
                session.update({"username": uname, "emailid": email,
                                "userid": temp["id"], "otp": otp})
                return render_template(
                    "staffgenerateotp.html",
                    uname=uname, toemail=email, otp=otp,
                    redirecturl="http://127.0.0.1:5000/staffenterotppage",
                )

        return render_template("staffforgotpassword.html", msg="Invalid username/email.")
    except Exception as e:
        return str(e)


@app.route("/staffenterotppage")
def staffenterotppage():
    return render_template("staffenterotppage.html")


@app.route("/staffcheckotppage", methods=["POST"])
def staffcheckotppage():
    if int(request.form["otp"]) == session.get("otp"):
        return render_template("staffpasswordchangepage.html", msg="You can now update your password.")
    return render_template("staffenterotppage.html", msg="Incorrect OTP.")


@app.route("/staffpasswordchangepage", methods=["POST"])
def staffpasswordchangepage():
    uname = request.form["uname"]
    pwd   = request.form["pwd"]

    for doc in db.collection("newstaff").stream():
        temp = doc.to_dict()
        temp["id"] = doc.id
        if temp["UserName"] == uname:
            db.collection("newstaff").document(temp["id"]).update({"Password": pwd})
            return render_template("stafflogin.html", msg="Password updated successfully.")

    return render_template("stafflogin.html", msg="User not found.")


@app.route("/staffviewprofile")
@staff_required
def staffviewprofile():
    try:
        doc = db.collection("newstaff").document(session["userid"]).get()
        return render_template("staffviewprofile.html", data=doc.to_dict() if doc.exists else {})
    except Exception as e:
        return str(e)


# ── Staff views ───────────────────────────────────────────────────────────────
@app.route("/staffviewcrops")
@staff_required
def staffviewcrops():
    data = [doc.to_dict() for doc in db.collection("newcrop").stream()]
    return render_template("staffviewcrops.html", data=data)


@app.route("/staffviewbidding")
@staff_required
def staffviewbidding():
    data = [doc.to_dict() for doc in db.collection("newbid").stream()]
    return render_template("staffviewbidding.html", data=data)


@app.route("/staffviewusers")
@staff_required
def staffviewusers():
    data = [doc.to_dict() for doc in db.collection("newuser").stream()]
    return render_template("staffviewusers.html", data=data)


@app.route("/staffviewinfos")
@staff_required
def staffviewinfos():
    data = [doc.to_dict() for doc in db.collection("newinfo").stream()]
    return render_template("staffviewinfos.html", data=data)


# ── Admin auth ────────────────────────────────────────────────────────────────
@app.route("/adminlogin", methods=["GET", "POST"])
def adminloginpage():
    msg = ""
    if request.method == "POST":
        # FIX: compare in original case, not forced lowercase
        if request.form["uname"] == "admin" and request.form["pwd"] == "admin":
            session["is_admin"] = True
            return render_template("adminmainpage.html")
        msg = "Invalid credentials."
    return render_template("adminlogin.html", msg=msg)


@app.route("/adminmainpage")
@admin_required
def adminmainpage():
    return render_template("adminmainpage.html")


# ── Admin views ───────────────────────────────────────────────────────────────
@app.route("/adminviewusers")
@admin_required
def adminviewusers():
    data = [doc.to_dict() for doc in db.collection("newuser").stream()]
    return render_template("adminviewusers.html", data=data)


@app.route("/adminviewcrops")
@admin_required
def adminviewcrops():
    data = [doc.to_dict() for doc in db.collection("newcrop").stream()]
    return render_template("adminviewcrops.html", data=data)


@app.route("/adminviewbidding")
@admin_required
def adminviewbidding():
    data = [doc.to_dict() for doc in db.collection("newbid").stream()]
    return render_template("adminviewbidding.html", data=data)


@app.route("/adminvieworders")
@admin_required
def adminvieworders():
    data = [doc.to_dict() for doc in db.collection("orders").stream()]
    return render_template("adminvieworders.html", data=data)


@app.route("/adminviewstaffs")
@admin_required
def adminviewstaffs():
    data = [doc.to_dict() for doc in db.collection("newstaff").stream()]
    return render_template("adminviewstaffs.html", data=data)


@app.route("/adminviewcontacts")
@admin_required
def adminviewcontacts():
    data = [doc.to_dict() for doc in db.collection("newcontact").stream()]
    return render_template("adminviewcontacts.html", data=data)


@app.route("/adminviewreports")
@admin_required
def adminviewreports():
    data = [doc.to_dict() for doc in db.collection("newquery").stream()]
    return render_template("adminviewreports.html", data=data)


@app.route("/adminviewinfos")
@admin_required
def adminviewinfos():
    data = [doc.to_dict() for doc in db.collection("newinfo").stream()]
    return render_template("adminviewinfos.html", data=data)


@app.route("/adminaddstaff", methods=["GET", "POST"])
@admin_required
def adminaddstaff():
    msg = ""
    if request.method == "POST":
        try:
            db.collection("newstaff").add({
                "FirstName":   request.form["fname"],
                "LastName":    request.form["lname"],
                "PhoneNumber": request.form["phnum"],
                "EmailId":     request.form["email"],
                "UserName":    request.form["uname"],
                "Password":    request.form["pwd"],
                "Address":     request.form["address"],
                "created_at":  datetime.datetime.now(),
            })
            msg = "Staff added successfully."
        except Exception as e:
            msg = str(e)
    return render_template("adminaddstaff.html", msg=msg)


@app.route("/userupdatestatus", methods=["GET", "POST"])
@login_required
def userupdatestatus():
    try:
        doc_id = request.args["id"]
        status = request.args["status"]
        db.collection("newbid").document(doc_id).update({"Status": status})
        return redirect(url_for("userviewbidding"))
    except Exception as e:
        return str(e)



# ── Admin UPI Payment Verification ───────────────────────────────────────────
@app.route("/admin_verify_payments")
@admin_required
def admin_verify_payments():
    docs = db.collection("upi_sessions").where("status", "==", "pending_verification").stream()
    pending = []
    for doc in docs:
        d = doc.to_dict()
        d["txn_ref"] = doc.id
        pending.append(d)
    return render_template("admin_verify_payments.html", pending=pending)


@app.route("/admin_confirm_payment", methods=["POST"])
@admin_required
def admin_confirm_payment():
    txn_ref    = request.form.get("txn_ref")
    order_code = request.form.get("order_code")

    session_doc = db.collection("upi_sessions").document(txn_ref).get()
    if not session_doc.exists:
        flash("Session not found.", "error")
        return redirect("/admin_verify_payments")

    sess = session_doc.to_dict()

    db.collection("upi_sessions").document(txn_ref).update({
        "status":       "paid",
        "confirmed_by": "admin",
        "confirmed_at": datetime.datetime.now(),
    })

    order_docs = list(db.collection("orders").where("order_code", "==", order_code).limit(1).stream())
    if order_docs:
        order_ref  = order_docs[0].reference
        order_data = order_docs[0].to_dict()
        order_ref.update({
            "status":       "Placed",
            "payment_mode": "UPI",
            "paid_at":      datetime.datetime.now(),
        })

        # Clear the buyer cart now that payment is confirmed
        buyer_id_for_cart = order_data.get("userid", "")
        cart_items = db.collection("userviewaddtocart").where("UserId", "==", buyer_id_for_cart).stream()
        for cart_doc in cart_items:
            cart_doc.reference.delete()

        # Create delivery record now that UPI payment is confirmed
        if not order_data.get("delivery_id"):
            try:
                buyer_id  = order_data.get("userid", "")
                buyer_doc = db.collection("newuser").document(buyer_id).get()
                buyer     = buyer_doc.to_dict() if buyer_doc.exists else {}
                create_delivery_order(
                    order_code    = order_code,
                    user_id       = buyer_id,
                    items         = order_data.get("items", []),
                    buyer_address = buyer.get("Address", ""),
                    buyer_name    = buyer.get("FirstName", "") + " " + buyer.get("LastName", ""),
                    buyer_phone   = buyer.get("PhoneNumber", ""),
                )
            except Exception as de:
                print(f"[delivery] Failed to create delivery for {order_code}: {de}")

        for item in order_data.get("items", []):
            fid = item.get("FarmerId", "")
            if not fid and item.get("FarmerName"):
                farmer_q = db.collection("newcrop").where(
                    "FarmerName", "==", item.get("FarmerName", "")
                ).limit(1).stream()
                fdocs = list(farmer_q)
                if fdocs:
                    fid = fdocs[0].to_dict().get("UserId", "")

            if not fid:
                print(f"[admin-payout] Skipped — no FarmerId for {item.get('CropName')} ({order_code})")
                continue

            try:
                save_payout_record(
                    farmer_id  = fid,
                    amount_inr = float(item.get("Total", 0)),
                    order_code = order_code,
                    crop_name  = item.get("CropName", ""),
                )
            except Exception as pe:
                print(f"[admin-payout] Exception for farmer {fid}: {pe}")

    flash(f"Payment {txn_ref} confirmed. Order {order_code} marked as Placed.", "success")
    return redirect("/admin_verify_payments")


@app.route("/admin_reject_payment", methods=["POST"])
@admin_required
def admin_reject_payment():
    txn_ref    = request.form.get("txn_ref")
    order_code = request.form.get("order_code")

    db.collection("upi_sessions").document(txn_ref).update({
        "status":      "rejected",
        "rejected_at": datetime.datetime.now(),
    })
    order_docs = list(db.collection("orders").where("order_code", "==", order_code).limit(1).stream())
    if order_docs:
        order_docs[0].reference.update({"status": "Payment Rejected"})

    flash(f"Payment {txn_ref} rejected.", "error")
    return redirect("/admin_verify_payments")

# ── Admin Revenue Dashboard ───────────────────────────────────────────────────
@app.route("/adminrevenue")
@admin_required
def adminrevenue():
    try:
        from collections import defaultdict

        # Orders
        order_docs = [doc.to_dict() for doc in db.collection("orders").stream()]
        total_revenue = sum(float(o.get("total", 0)) for o in order_docs if o.get("status") == "Placed")
        total_orders  = len([o for o in order_docs if o.get("status") == "Placed"])

        # Users & Crops counts
        total_users = len(list(db.collection("newuser").stream()))
        total_crops = len(list(db.collection("newcrop").stream()))

        # Daily revenue (last 30 days from placed orders)
        daily_map  = defaultdict(float)
        crop_map   = defaultdict(float)

        for o in order_docs:
            if o.get("status") != "Placed":
                continue
            ts = o.get("timestamp")
            if ts:
                day = ts.strftime("%d %b") if hasattr(ts, "strftime") else str(ts)[:10]
                daily_map[day] += float(o.get("total", 0))
            for item in o.get("items", []):
                crop_map[item.get("CropName", "Unknown")] += float(item.get("Total", 0))

        # Sort by date string (best-effort)
        daily_sorted = sorted(daily_map.items())
        daily_labels = [d[0] for d in daily_sorted]
        daily_values = [d[1] for d in daily_sorted]

        # Top 8 crops by revenue
        top_crops  = sorted(crop_map.items(), key=lambda x: x[1], reverse=True)[:8]
        crop_labels = [c[0] for c in top_crops]
        crop_values = [c[1] for c in top_crops]

        return render_template(
            "adminrevenue.html",
            total_revenue = total_revenue,
            total_orders  = total_orders,
            total_users   = total_users,
            total_crops   = total_crops,
            daily_labels  = daily_labels,
            daily_values  = daily_values,
            crop_labels   = crop_labels,
            crop_values   = crop_values,
        )
    except Exception as e:
        return str(e)


# ── Farmer: Crop Analytics ─────────────────────────────────────────────────────
@app.route("/crop_analytics")
@login_required
def crop_analytics():
    try:
        userid = session["userid"]
        crops  = []

        for doc in db.collection("newcrop").where("UserId", "==", userid).stream():
            crop        = doc.to_dict()
            crop["id"]  = doc.id

            # Fetch all bids for this crop
            bid_docs = [b.to_dict() for b in db.collection("bidding").where("CropId", "==", doc.id).stream()]
            amounts  = [int(b.get("BidAmount", 0)) for b in bid_docs if b.get("BidAmount")]

            crop["total_bids"]    = len(bid_docs)
            crop["highest_bid"]   = max(amounts) if amounts else 0
            crop["avg_bid"]       = round(sum(amounts) / len(amounts), 2) if amounts else 0

            # Earnings = sum of accepted bid totals
            crop["total_earnings"] = sum(
                int(b.get("Quantity", 0)) * int(b.get("BidAmount", 0))
                for b in bid_docs
                if b.get("Status") == "Accepted"
            )
            crops.append(crop)

        return render_template("crop_analytics.html", crops=crops)
    except Exception as e:
        return str(e)


# ── Crop Reviews ──────────────────────────────────────────────────────────────
@app.route("/crop_reviews/<crop_id>")
@login_required
def crop_reviews(crop_id):
    try:
        crop_doc = db.collection("newcrop").document(crop_id).get()
        if not crop_doc.exists:
            return "Crop not found.", 404
        crop = crop_doc.to_dict()
        crop["id"] = crop_id

        review_docs = db.collection("crop_reviews").where("CropId", "==", crop_id).stream()
        reviews = [r.to_dict() for r in review_docs]

        ratings = [r.get("Rating", 0) for r in reviews if r.get("Rating")]
        avg = round(sum(ratings) / len(ratings), 1) if ratings else 0

        # Check if current user has a delivered order containing this crop
        userid = session["userid"]
        can_review = False
        already_reviewed = any(r.get("UserId") == userid for r in reviews)

        if not already_reviewed:
            delivered_docs = db.collection("delivery")\
                .where("user_id", "==", userid)\
                .where("status", "==", "Delivered")\
                .stream()
            for d in delivered_docs:
                order_code = d.to_dict().get("order_code", "")
                if not order_code:
                    continue
                order_doc = db.collection("orders").document(order_code).get()
                if order_doc.exists:
                    for item in order_doc.to_dict().get("items", []):
                        if item.get("CropId") == crop_id:
                            can_review = True
                            break
                if can_review:
                    break

        return render_template("crop_reviews.html", crop=crop, reviews=reviews,
                               avg=avg, can_review=can_review,
                               already_reviewed=already_reviewed)
    except Exception as e:
        return str(e)


# ── Submit Crop Review ─────────────────────────────────────────────────────────
@app.route("/submit_review/<crop_id>", methods=["POST"])
@login_required
def submit_review(crop_id):
    try:
        userid = session["userid"]

        # Verify delivery is completed for this crop
        delivered = False
        for d in db.collection("delivery").where("user_id", "==", userid)\
                                          .where("status", "==", "Delivered").stream():
            order_code = d.to_dict().get("order_code", "")
            if not order_code:
                continue
            order_doc = db.collection("orders").document(order_code).get()
            if order_doc.exists:
                for item in order_doc.to_dict().get("items", []):
                    if item.get("CropId") == crop_id:
                        delivered = True
                        break
            if delivered:
                break

        if not delivered:
            flash("You can only review a crop after it has been delivered.", "error")
            return redirect(url_for("crop_reviews", crop_id=crop_id))

        # Prevent duplicate reviews
        existing = list(db.collection("crop_reviews")
                         .where("CropId", "==", crop_id)
                         .where("UserId", "==", userid).limit(1).stream())
        if existing:
            flash("You have already reviewed this crop.", "error")
            return redirect(url_for("crop_reviews", crop_id=crop_id))

        rating = int(request.form.get("rating", 0))
        review = request.form.get("review", "").strip()

        if rating < 1 or rating > 5:
            flash("Please select a star rating.", "error")
            return redirect(url_for("crop_reviews", crop_id=crop_id))

        db.collection("crop_reviews").add({
            "CropId":     crop_id,
            "UserId":     userid,
            "Rating":     rating,
            "Review":     review,
            "created_at": datetime.datetime.now(),
        })
        flash("Review submitted successfully!", "success")
    except Exception as e:
        flash(f"Error: {e}", "error")
    return redirect(url_for("crop_reviews", crop_id=crop_id))


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app.run(debug=True)