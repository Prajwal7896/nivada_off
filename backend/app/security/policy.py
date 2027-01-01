"""Security policy defaults shared by the HTTP application and tests."""

import os


def _parse_bool_setting(value: str, setting_name: str) -> bool:
    normalized = value.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise ValueError(
        f"Invalid boolean value for {setting_name}: expected 'true' or 'false'"
    )


def session_cookie_https_only(
    app_env: str | None = None,
    configured_value: str | None = None,
) -> bool:
    """Use secure session cookies by default in production."""
    environment = (
        app_env if app_env is not None else os.getenv("APP_ENV", "development")
    )
    value = (
        configured_value
        if configured_value is not None
        else os.getenv("SESSION_HTTPS_ONLY")
    )

    if value is None or not value.strip():
        return environment.strip().lower() == "production"
    return _parse_bool_setting(value, "SESSION_HTTPS_ONLY")


def validate_production_session_cookie_override(
    app_env: str | None = None,
    configured_value: str | None = None,
    allow_insecure: str | None = None,
) -> bool:
    """Guard against accidental SESSION_HTTPS_ONLY=false in production."""
    environment = (
        app_env if app_env is not None else os.getenv("APP_ENV", "development")
    ).strip().lower()
    https_only = session_cookie_https_only(
        app_env=environment,
        configured_value=configured_value,
    )
    override = (
        allow_insecure
        if allow_insecure is not None
        else os.getenv("ALLOW_INSECURE_PRODUCTION_COOKIES")
    )
    override_enabled = (
        _parse_bool_setting(override, "ALLOW_INSECURE_PRODUCTION_COOKIES")
        if override is not None and override.strip()
        else False
    )

    if environment == "production" and not https_only and not override_enabled:
        raise RuntimeError(
            "SESSION_HTTPS_ONLY=false is not allowed in production without "
            "explicit ALLOW_INSECURE_PRODUCTION_COOKIES=true"
        )
    return https_only


def permissions_policy() -> str:
    """Allow user initiated microphone access for the same-origin voice UI."""
    return "camera=(), microphone=(self), geolocation=(self)"
