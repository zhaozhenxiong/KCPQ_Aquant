from app.services.security_service import SecurityService
from app.services.settings.branding import build_brand_config


def test_brand_config_does_not_control_frontend_release_version():
    config = build_brand_config()

    assert "app_version" not in config


def test_kcpq_is_the_brand_fallback(monkeypatch):
    monkeypatch.delenv("BRAND_APP_NAME", raising=False)
    monkeypatch.delenv("BRAND_COPYRIGHT", raising=False)

    config = build_brand_config()

    assert config["app_name"] == "KCPQ"
    assert config["copyright"] == "Copyright 2025-2026 KCPQ. All rights reserved."


def test_public_security_config_has_no_upstream_mobile_download_fallback(monkeypatch):
    monkeypatch.delenv("MOBILE_APP_DOWNLOAD_URL", raising=False)

    config = SecurityService().get_security_config()

    assert config["mobile_app_download_url"] == ""
