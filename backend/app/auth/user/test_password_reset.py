import smtplib
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from starlette.requests import Request

from backend.app.auth.user import password_reset


class _FakeQuery:
    def __init__(self, user):
        self._user = user

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._user


class _FakeDB:
    def __init__(self, user):
        self._user = user
        self.committed = False

    def query(self, model):
        return _FakeQuery(self._user)

    def commit(self):
        self.committed = True


class PasswordResetTests(unittest.TestCase):
    def test_send_reset_email_uses_smtp_starttls_on_port_587(self):
        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp

        env = {
            "APP_BASE_URL": "https://civix.example/",
            "RESEND_API_KEY": "",
            "RESEND_FROM_EMAIL": "",
            "SMTP_HOST": "smtp.example.invalid",
            "SMTP_PORT": "587",
            "SMTP_USER": "mailer@example.invalid",
            "SMTP_PASSWORD": "secret-password",
            "SMTP_FROM": "noreply@example.invalid",
        }
        with (
            patch.dict("os.environ", env, clear=False),
            patch.object(password_reset.smtplib, "SMTP", return_value=fake_smtp) as smtp_cls,
        ):
            password_reset.send_reset_email("citizen@example.invalid", "tok+1/2=3")

        smtp_cls.assert_called_once_with("smtp.example.invalid", 587, timeout=15)
        fake_smtp.starttls.assert_called_once()
        fake_smtp.login.assert_called_once_with("mailer@example.invalid", "secret-password")
        sent = fake_smtp.send_message.call_args.args[0]
        self.assertEqual(sent["From"], "noreply@example.invalid")
        self.assertEqual(sent["To"], "citizen@example.invalid")
        self.assertIn(
            "https://civix.example/user/reset-password?token=tok%2B1%2F2%3D3",
            sent.get_content(),
        )

    def test_send_reset_email_uses_smtp_ssl_on_port_465(self):
        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp

        env = {
            "APP_BASE_URL": "https://civix.example",
            "RESEND_API_KEY": "",
            "RESEND_FROM_EMAIL": "",
            "SMTP_HOST": "smtp.example.invalid",
            "SMTP_PORT": "465",
            "SMTP_USER": "mailer@example.invalid",
            "SMTP_PASSWORD": "secret-password",
            "SMTP_FROM": "noreply@example.invalid",
        }
        with (
            patch.dict("os.environ", env, clear=False),
            patch.object(password_reset.smtplib, "SMTP_SSL", return_value=fake_smtp) as ssl_cls,
        ):
            password_reset.send_reset_email("citizen@example.invalid", "abc-token")

        ssl_cls.assert_called_once()
        fake_smtp.starttls.assert_not_called()
        fake_smtp.login.assert_called_once_with("mailer@example.invalid", "secret-password")
        fake_smtp.send_message.assert_called_once()

    def test_send_reset_email_prefers_resend_when_configured(self):
        env = {
            "APP_BASE_URL": "https://civix.example",
            "RESEND_API_KEY": "re_test_key",
            "RESEND_FROM_EMAIL": "noreply@example.invalid",
            "SMTP_HOST": "smtp.example.invalid",
            "SMTP_FROM": "smtp@example.invalid",
        }
        with (
            patch.dict("os.environ", env, clear=False),
            patch.object(password_reset, "_send_via_resend") as resend_mock,
            patch.object(password_reset, "_send_via_smtp") as smtp_mock,
        ):
            password_reset.send_reset_email("citizen@example.invalid", "abc")

        resend_mock.assert_called_once()
        smtp_mock.assert_not_called()

    def test_send_reset_email_raises_when_neither_provider_configured(self):
        env = {
            "APP_BASE_URL": "https://civix.example",
            "RESEND_API_KEY": "",
            "RESEND_FROM_EMAIL": "",
            "SMTP_HOST": "",
            "SMTP_FROM": "",
            "SMTP_USER": "",
        }
        with patch.dict("os.environ", env, clear=False):
            with self.assertRaisesRegex(RuntimeError, "Email delivery configuration"):
                password_reset.send_reset_email("citizen@example.invalid", "abc")

    def test_smtp_error_does_not_leak_credentials(self):
        fake_smtp = MagicMock()
        fake_smtp.__enter__.return_value = fake_smtp
        fake_smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"auth failed")

        env = {
            "APP_BASE_URL": "https://civix.example",
            "RESEND_API_KEY": "",
            "RESEND_FROM_EMAIL": "",
            "SMTP_HOST": "smtp.example.invalid",
            "SMTP_PORT": "587",
            "SMTP_USER": "mailer@example.invalid",
            "SMTP_PASSWORD": "super-secret-value",
            "SMTP_FROM": "noreply@example.invalid",
        }
        with (
            patch.dict("os.environ", env, clear=False),
            patch.object(password_reset.smtplib, "SMTP", return_value=fake_smtp),
            self.assertLogs(password_reset.logger, level="ERROR") as logs,
        ):
            with self.assertRaisesRegex(RuntimeError, "SMTP email delivery failed"):
                password_reset.send_reset_email("citizen@example.invalid", "abc")

        joined = "\n".join(logs.output)
        self.assertNotIn("super-secret-value", joined)
        self.assertNotIn("abc", joined)

    def test_reset_token_remains_single_use_and_rejects_reuse(self):
        secret = "unit-test-reset-secret-123456"
        user = SimpleNamespace(
            id=7,
            email="citizen@example.invalid",
            password="hashed-password-v1",
        )
        db = _FakeDB(user)
        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/user/reset-password",
            "headers": [],
            "client": ("127.0.0.1", 1234),
            "session": {},
        })
        endpoint = getattr(
            password_reset.reset_password, "__wrapped__", password_reset.reset_password
        )

        with patch.dict("os.environ", {"PASSWORD_RESET_SECRET": secret}, clear=False):
            token = password_reset.get_serializer().dumps({
                "user_id": user.id,
                "email": user.email,
                "fingerprint": password_reset.password_fingerprint(user.password),
            })

            with patch.object(password_reset, "hash_password", return_value="hashed-password-v2"):
                response = endpoint(
                    request=request,
                    token=token,
                    new_password="new-strong-password",
                    confirm_password="new-strong-password",
                    db=db,
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(db.committed)
            self.assertEqual(user.password, "hashed-password-v2")

            with self.assertRaises(HTTPException) as caught:
                endpoint(
                    request=request,
                    token=token,
                    new_password="another-strong-password",
                    confirm_password="another-strong-password",
                    db=db,
                )
            self.assertEqual(caught.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
