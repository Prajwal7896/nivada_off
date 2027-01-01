import unittest
from unittest.mock import patch

from backend.app.security.policy import (
    permissions_policy,
    session_cookie_https_only,
    validate_production_session_cookie_override,
)
from backend.app.security.rate_limit import limiter


class SecurityPolicyTests(unittest.TestCase):
    def test_production_session_cookie_is_secure_by_default(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertTrue(session_cookie_https_only(app_env="production"))

    def test_development_session_cookie_remains_usable_over_http(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(session_cookie_https_only(app_env="development"))

    def test_explicit_session_cookie_setting_takes_precedence(self):
        self.assertFalse(
            session_cookie_https_only(
                app_env="production", configured_value="false"
            )
        )
        self.assertTrue(
            session_cookie_https_only(
                app_env="development", configured_value="true"
            )
        )

    def test_invalid_session_cookie_boolean_raises_value_error(self):
        with self.assertRaises(ValueError):
            session_cookie_https_only(
                app_env="production", configured_value="invalid"
            )

    def test_production_cookie_override_blocks_accidental_insecure_env(self):
        with self.assertRaisesRegex(RuntimeError, "ALLOW_INSECURE_PRODUCTION_COOKIES"):
            validate_production_session_cookie_override(
                app_env="production",
                configured_value="false",
                allow_insecure="",
            )

    def test_production_cookie_override_allows_explicit_opt_out(self):
        self.assertFalse(
            validate_production_session_cookie_override(
                app_env="production",
                configured_value="false",
                allow_insecure="true",
            )
        )

    def test_development_cookie_override_allows_http(self):
        self.assertFalse(
            validate_production_session_cookie_override(
                app_env="development",
                configured_value="false",
                allow_insecure="",
            )
        )

    def test_permissions_policy_allows_same_origin_microphone(self):
        self.assertEqual(
            permissions_policy(),
            "camera=(), microphone=(self), geolocation=(self)",
        )

    def test_rate_limiter_uses_in_process_memory_backend(self):
        self.assertEqual(limiter._storage_uri, "memory://")


class StartupSchemaPolicyTests(unittest.TestCase):
    def test_production_startup_serves_health_without_schema_ddl(self):
        from backend import main
        from fastapi.testclient import TestClient

        with (
            patch.dict("os.environ", {"APP_ENV": "production", "SESSION_HTTPS_ONLY": ""}),
            patch.object(main.Base.metadata, "create_all") as create_all,
            patch.object(main.engine, "begin") as engine_begin,
        ):
            with TestClient(main.app) as client:
                response = client.get("/health")
                removed_redis_health = client.get("/health/redis")

        create_all.assert_not_called()
        engine_begin.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertEqual(removed_redis_health.status_code, 404)
        self.assertEqual(
            response.headers["permissions-policy"],
            "camera=(), microphone=(self), geolocation=(self)",
        )
        self.assertEqual(
            response.headers["strict-transport-security"],
            "max-age=31536000; includeSubDomains",
        )

    def test_production_env_whitespace_and_case_still_guards_ddl_and_hsts(self):
        from backend import main
        from fastapi.testclient import TestClient

        with (
            patch.dict("os.environ", {"APP_ENV": " Production ", "SESSION_HTTPS_ONLY": ""}),
            patch.object(main.Base.metadata, "create_all") as create_all,
            patch.object(main.engine, "begin") as engine_begin,
        ):
            with TestClient(main.app) as client:
                response = client.get("/health")

        create_all.assert_not_called()
        engine_begin.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["strict-transport-security"],
            "max-age=31536000; includeSubDomains",
        )

    def test_production_startup_rejects_accidental_insecure_cookie_override(self):
        from backend import main
        from fastapi.testclient import TestClient

        with (
            patch.dict(
                "os.environ",
                {
                    "APP_ENV": "production",
                    "SESSION_HTTPS_ONLY": "false",
                    "ALLOW_INSECURE_PRODUCTION_COOKIES": "",
                },
            ),
            patch.object(main.Base.metadata, "create_all") as create_all,
            patch.object(main.engine, "begin") as engine_begin,
        ):
            with self.assertRaisesRegex(RuntimeError, "ALLOW_INSECURE_PRODUCTION_COOKIES"):
                with TestClient(main.app):
                    pass

        create_all.assert_not_called()
        engine_begin.assert_not_called()


if __name__ == "__main__":
    unittest.main()
