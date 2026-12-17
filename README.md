# AgriCrop Bidding Platform

A Flask + Firebase web app for agricultural crop bidding, Razorpay payments, and delivery tracking.

---

## Project Structure

```
agricrop/
├── main_fixed.py          ← Main Flask app (rename to main.py)
├── MailSent.py            ← Email sending module
├── mydelivery.py          ← Delivery order module
├── requirements.txt
├── .env                   ← Created from .env.example (never commit this)
├── key.json               ← Firebase service account key (never commit this)
├── templates/             ← All 45 Jinja2 HTML templates
│   ├── base.html
│   └── ...
└── static/
    └── uploads/           ← Crop images uploaded by farmers
```

---

## Setup Instructions

### 1. Clone / copy files
Place all files in your project folder as shown above.

### 2. Create virtual environment
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Firebase setup
1. Go to [Firebase Console](https://console.firebase.google.com/) → your project → Project Settings → Service Accounts
2. Click **Generate new private key** → download as `key.json`
3. Place `key.json` in the project root
4. Enable **Firestore** in your Firebase project (Native mode)

### 5. Configure environment variables
```bash
cp .env.example .env
```
Edit `.env` and fill in:
- `SECRET_KEY` — any long random string
- `RAZOR_KEY_ID` / `RAZOR_KEY_SECRET` — from [Razorpay Dashboard](https://dashboard.razorpay.com/)
- `MAIL_USER` / `MAIL_PASSWORD` — Gmail + [App Password](https://support.google.com/accounts/answer/185833)

### 6. Load .env in main.py
Add this near the top of `main.py` (already done if using the fixed version):
```python
from dotenv import load_dotenv
load_dotenv()
```

### 7. Create uploads folder
```bash
mkdir -p static/uploads
```

### 8. Run the app
```bash
python main.py
```
Visit: http://127.0.0.1:5000

---

## Firestore Collections

| Collection            | Purpose                                      |
|-----------------------|----------------------------------------------|
| `newuser`             | Registered buyers/farmers                    |
| `newstaff`            | Staff accounts                               |
| `newcrop`             | Crop listings                                |
| `bidding`             | Bids placed on crops                         |
| `userviewaddtocart`   | Cart items (auto-inserted on bid accept)     |
| `orders`              | Confirmed orders after payment               |
| `delivery`            | Delivery records linked to orders            |
| `newcontact`          | Contact form submissions                     |
| `newquery`            | Reported issues / queries                    |
| `newinfo`             | Info records (staff/admin)                   |

---

## User Roles

| Role  | Login URL     | Credentials              |
|-------|---------------|--------------------------|
| User  | `/userlogin`  | Register via `/newuser`  |
| Staff | `/stafflogin` | Created by admin         |
| Admin | `/adminlogin` | Username: `admin` / Password: `admin` ⚠️ Change this! |

---

## Key Fixes Applied (vs original main.py)

- **Auth ownership check** in `accept_bid` — farmers can only accept bids on their own crops
- **Razorpay signature verification** in `payment_success` — prevents fake payment POSTs
- **Firestore transactions** — bid accept and cart insert are atomic; order create and cart clear are atomic
- **Double-accept guard** — re-accepting an already-accepted bid is blocked
- **Environment variables** — Razorpay keys and secret key moved out of source code
- **Unified cart collection** — removed orphaned `/add_to_cart` route writing to wrong collection
- **`login_required` decorator** — all protected routes redirect unauthenticated users properly

---

## Gmail App Password Setup

1. Enable 2-Factor Authentication on your Google account
2. Go to: Google Account → Security → App Passwords
3. Create a new app password for "Mail"
4. Use the 16-character password as `MAIL_PASSWORD` in `.env`

---

## Production Checklist

- [ ] Change admin password from `admin/admin`
- [ ] Set `debug=False` in `app.run()`
- [ ] Use a proper `SECRET_KEY` (32+ random characters)
- [ ] Switch Razorpay from test keys (`rzp_test_`) to live keys
- [ ] Add HTTPS (use Nginx + Gunicorn or deploy to Railway/Render/GCP)
- [ ] Set Firestore security rules to restrict direct client access
- [ ] Add `key.json` and `.env` to `.gitignore`
