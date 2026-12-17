"""
MailSent.py
-----------
Sends emails via Gmail SMTP (or any SMTP provider).
Set MAIL_USER and MAIL_PASSWORD in your .env file.
"""

import smtplib
import os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

MAIL_USER     = os.environ.get("MAIL_USER", "crop9775@gmail.com")        # your Gmail address
MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "wrpxzkhrhhvpowqs")    # Gmail App Password
MAIL_HOST     = os.environ.get("MAIL_HOST", "smtp.gmail.com")
MAIL_PORT     = int(os.environ.get("MAIL_PORT", 587))


def send_email(subject: str, body: str, recipients: list[str]) -> bool:
    """
    Send a plain-text email.

    Args:
        subject:    Email subject line.
        body:       Plain-text body.
        recipients: List of recipient email addresses.

    Returns:
        True on success, False on failure.
    """
    if not MAIL_USER or not MAIL_PASSWORD:
        print("[MailSent] WARNING: MAIL_USER or MAIL_PASSWORD not set. Email not sent.")
        return False

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = MAIL_USER
        msg["To"]      = ", ".join(recipients)

        # Plain text part
        msg.attach(MIMEText(body, "plain"))

        # HTML part (wraps the plain text in a simple green-branded card)
        html_body = f"""
        <html>
          <body style="font-family:Segoe UI,sans-serif;background:#f1f8e9;padding:30px">
            <div style="max-width:520px;margin:auto;background:#fff;border-radius:12px;
                        padding:32px;box-shadow:0 2px 8px rgba(0,0,0,.08)">
              <h2 style="color:#2e7d32;margin-top:0">AgriCrop</h2>
              <p style="color:#333;line-height:1.6">{body.replace(chr(10), '<br/>')}</p>
              <hr style="border:none;border-top:1px solid #e8f5e9;margin:24px 0"/>
              <small style="color:#aaa">This is an automated message from AgriCrop Bidding Platform.</small>
            </div>
          </body>
        </html>
        """
        msg.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP(MAIL_HOST, MAIL_PORT) as server:
            server.ehlo()
            server.starttls()
            server.login(MAIL_USER, MAIL_PASSWORD)
            server.sendmail(MAIL_USER, recipients, msg.as_string())

        print(f"[MailSent] Email sent to {recipients}")
        return True

    except Exception as e:
        print(f"[MailSent] ERROR sending email: {e}")
        return False
