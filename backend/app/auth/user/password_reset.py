import os
import hmac
import hashlib
import json
import smtplib
import ssl
import urllib.request
import urllib.error
from email.message import EmailMessage
import logging

from urllib.parse import quote
from pathlib import Path

from dotenv import load_dotenv
from fastapi import APIRouter, Request, Form, Depends, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from backend.app.db.db import get_db
from backend.app.db.model import User
from backend.app.security.password import hash_password
from backend.app.security.rate_limit import limiter


load_dotenv()
logger = logging.getLogger(__name__)

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parents[4]
RESET_PAGE = BASE_DIR / "frontend" / "user" / "reset_password.html"

TOKEN_MAX_AGE = 900
TOKEN_SALT = "nivada-password-reset-v1"


def get_serializer():
    secret = os.getenv("PASSWORD_RESET_SECRET")
    if not secret:
        raise RuntimeError("PASSWORD_RESET_SECRET is not configured")

    return URLSafeTimedSerializer(secret, salt=TOKEN_SALT)


def password_fingerprint(password_hash: str) -> str:
    secret = os.environ["PASSWORD_RESET_SECRET"].encode()
    return hmac.new(
        secret,
        password_hash.encode(),
        hashlib.sha256
    ).hexdigest()


def _build_reset_email_body(reset_url: str) -> str:
    return f"""Hello,

We received a request to reset your NIVADA account password.

Use the following link to create a new password:

{reset_url}

This link expires in 15 minutes and can only be used once.

If you did not request this reset, you can safely ignore this email.

NIVADA Support
"""


def _send_via_resend(email: str, reset_url: str, api_key: str, sender: str) -> None:
    payload = {
        "from": sender,
        "to": [email],
        "subject": "NIVADA - Password Reset",
        "text": _build_reset_email_body(reset_url),
    }

    request = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status not in (200, 201):
                raise RuntimeError(
                    f"Email provider returned HTTP {response.status}"
                )

    except urllib.error.HTTPError as exc:
        logger.error("Resend email API returned HTTP %s", exc.code)
        raise RuntimeError(
            f"Email provider rejected the request (HTTP {exc.code})"
        ) from exc

    except urllib.error.URLError as exc:
        raise RuntimeError(
            "Unable to reach the email provider"
        ) from exc


def _send_via_smtp(email: str, reset_url: str) -> None:
    host = (os.getenv("SMTP_HOST") or "").strip()
    port_raw = (os.getenv("SMTP_PORT") or "587").strip()
    smtp_user = (os.getenv("SMTP_USER") or "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD") or ""
    sender = (os.getenv("SMTP_FROM") or smtp_user).strip()
    use_tls_raw = (os.getenv("SMTP_USE_TLS") or "true").strip().lower()

    if not host or not sender:
        raise RuntimeError("SMTP configuration is incomplete")

    try:
        port = int(port_raw)
    except ValueError as exc:
        raise RuntimeError("SMTP_PORT must be a valid integer") from exc

    use_tls = use_tls_raw != "false"
    message = EmailMessage()
    message["Subject"] = "NIVADA - Password Reset"
    message["From"] = sender
    message["To"] = email
    message.set_content(_build_reset_email_body(reset_url))

    tls_context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(
                host, port, timeout=15, context=tls_context
            ) as server:
                if smtp_user and smtp_password:
                    server.login(smtp_user, smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                if use_tls:
                    server.starttls(context=tls_context)
                if smtp_user and smtp_password:
                    server.login(smtp_user, smtp_password)
                server.send_message(message)
    except smtplib.SMTPException as exc:
        logger.error("SMTP email delivery failed (%s)", type(exc).__name__)
        raise RuntimeError("SMTP email delivery failed") from exc
    except OSError as exc:
        logger.error("Unable to reach SMTP server (%s)", type(exc).__name__)
        raise RuntimeError("Unable to reach the email provider") from exc


def send_reset_email(email: str, token: str):
    base_url = (os.getenv("APP_BASE_URL") or "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError("APP_BASE_URL configuration is incomplete")

    reset_url = (
        f"{base_url}/user/reset-password?token={quote(token, safe='')}"
    )

    api_key = (os.getenv("RESEND_API_KEY") or "").strip()
    resend_sender = (os.getenv("RESEND_FROM_EMAIL") or "").strip()
    if api_key and resend_sender:
        _send_via_resend(email, reset_url, api_key, resend_sender)
        return

    smtp_host = (os.getenv("SMTP_HOST") or "").strip()
    smtp_sender = (
        os.getenv("SMTP_FROM") or os.getenv("SMTP_USER") or ""
    ).strip()
    if smtp_host and smtp_sender:
        _send_via_smtp(email, reset_url)
        return

    raise RuntimeError(
        "Email delivery configuration is incomplete (configure Resend or SMTP)"
    )


@router.post("/user/forgot-password")
@limiter.limit("3/minute")
def forgot_password(
    request: Request,
    email: str = Form(...),
    db: Session = Depends(get_db)
):
    email = email.strip().lower()

    generic_message = (
        "If an account exists with that email, "
        "a password-reset link will be sent shortly."
    )

    user = (
        db.query(User)
        .filter(User.email == email)
        .first()
    )

    if user:
        try:
            serializer = get_serializer()

            token = serializer.dumps({
                "user_id": user.id,
                "email": user.email,
                "fingerprint": password_fingerprint(user.password)
            })

            send_reset_email(user.email, token)

        except Exception:
            logger.exception("Password reset email delivery failed")

    return JSONResponse({
        "message": generic_message
    })


@router.get("/user/reset-password")
def reset_password_page():
    if not RESET_PAGE.is_file():
        raise HTTPException(
            status_code=500,
            detail="Password reset page is unavailable"
        )

    return FileResponse(RESET_PAGE)


@router.post("/user/reset-password")
@limiter.limit("5/minute")
def reset_password(
    request: Request,
    token: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db)
):
    if len(new_password) < 8 or len(new_password) > 128:
        raise HTTPException(
            status_code=400,
            detail="Password must contain between 8 and 128 characters"
        )

    if new_password != confirm_password:
        raise HTTPException(
            status_code=400,
            detail="Passwords do not match"
        )

    try:
        serializer = get_serializer()
        data = serializer.loads(token, max_age=TOKEN_MAX_AGE)

    except SignatureExpired:
        raise HTTPException(
            status_code=400,
            detail="This reset link has expired. Please request a new one."
        )

    except (BadSignature, ValueError):
        raise HTTPException(
            status_code=400,
            detail="Invalid password-reset link"
        )

    user = (
        db.query(User)
        .filter(
            User.id == data.get("user_id"),
            User.email == data.get("email")
        )
        .first()
    )

    if not user:
        raise HTTPException(
            status_code=400,
            detail="Invalid password-reset link"
        )

    expected_fingerprint = password_fingerprint(user.password)

    if not hmac.compare_digest(
        str(data.get("fingerprint", "")),
        expected_fingerprint
    ):
        raise HTTPException(
            status_code=400,
            detail="This reset link has already been used or is invalid"
        )

    user.password = hash_password(new_password)
    db.commit()

    return JSONResponse({
        "message": "Password changed successfully. You can now log in."
    })
