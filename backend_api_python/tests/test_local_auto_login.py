"""Local-only automatic administrator session tests."""

import pytest

from app.routes import auth as auth_routes
from app.services import auth_session
from app.services import login_notify
from app.services import user_service as user_service_module


PROXY_TOKEN = "local-proxy-token-32-bytes-minimum"
LOCAL_HEADERS = {"X-QuantDinger-Local-Auto-Login": PROXY_TOKEN}


def _enable_local_auto_login(monkeypatch):
    monkeypatch.setenv("LOCAL_AUTO_LOGIN", "true")
    monkeypatch.setenv("LOCAL_AUTO_LOGIN_PROXY_TOKEN", PROXY_TOKEN)


def test_local_auto_login_is_disabled_by_default(app, monkeypatch):
    monkeypatch.delenv("LOCAL_AUTO_LOGIN", raising=False)
    monkeypatch.setenv("LOCAL_AUTO_LOGIN_PROXY_TOKEN", PROXY_TOKEN)
    with app.test_request_context("/", base_url="http://127.0.0.1:5000"):
        assert auth_session.is_local_auto_login_request() is False


def test_local_auto_login_requires_proxy_credential(app, monkeypatch):
    monkeypatch.setenv("LOCAL_AUTO_LOGIN", "true")
    monkeypatch.delenv("LOCAL_AUTO_LOGIN_PROXY_TOKEN", raising=False)
    with app.test_request_context("/", base_url="http://127.0.0.1:5000"):
        assert auth_session.is_local_auto_login_request() is False


def test_direct_loopback_request_can_use_local_auto_login(app, monkeypatch):
    _enable_local_auto_login(monkeypatch)
    with app.test_request_context(
        "/",
        base_url="http://127.0.0.1:5000",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    ):
        assert auth_session.is_local_auto_login_request() is True


def test_trusted_private_proxy_requires_matching_credential(app, monkeypatch):
    _enable_local_auto_login(monkeypatch)
    with app.test_request_context(
        "/",
        base_url="http://localhost:8888",
        headers=LOCAL_HEADERS,
        environ_base={"REMOTE_ADDR": "172.23.0.3"},
    ):
        assert auth_session.is_local_auto_login_request() is True


@pytest.mark.parametrize(
    ("base_url", "remote_addr", "proxy_token"),
    [
        ("http://192.168.1.10:8888", "172.23.0.3", PROXY_TOKEN),
        ("http://127.0.0.1:5000", "8.8.8.8", PROXY_TOKEN),
        ("http://127.0.0.1:5000", "172.23.0.3", "wrong-token"),
        ("http://localhost.evil.example:8888", "172.23.0.3", PROXY_TOKEN),
    ],
)
def test_non_local_or_untrusted_requests_are_rejected(
    app, monkeypatch, base_url, remote_addr, proxy_token
):
    _enable_local_auto_login(monkeypatch)
    with app.test_request_context(
        "/",
        base_url=base_url,
        headers={
            "X-QuantDinger-Local-Auto-Login": proxy_token,
            "X-Real-IP": "127.0.0.1",
        },
        environ_base={"REMOTE_ADDR": remote_addr},
    ):
        assert auth_session.is_local_auto_login_request() is False


def test_security_config_only_advertises_eligible_local_auto_login(client, monkeypatch):
    _enable_local_auto_login(monkeypatch)
    local = client.get("/api/auth/security-config", base_url="http://127.0.0.1:5000")
    remote = client.get(
        "/api/auth/security-config",
        base_url="http://192.168.1.10:8888",
        environ_base={"REMOTE_ADDR": "172.23.0.3"},
        headers=LOCAL_HEADERS,
    )

    assert local.status_code == 200
    assert local.get_json()["data"]["local_auto_login"] is True
    assert remote.status_code == 200
    assert remote.get_json()["data"]["local_auto_login"] is False


class FakeUserService:
    user = {
        "id": 7,
        "username": "localadmin",
        "role": "admin",
        "status": "active",
    }

    def get_user_by_username(self, username):
        assert username == "localadmin"
        return self.user


def _mock_successful_session(monkeypatch):
    service = FakeUserService()
    issued = []
    notifications = []
    monkeypatch.setattr(user_service_module, "get_user_service", lambda: service)
    monkeypatch.setenv("ADMIN_USER", "localadmin")
    monkeypatch.setattr(
        auth_routes,
        "_issue_login_token",
        lambda user, user_id, username, client_type: issued.append(
            (user, user_id, username, client_type)
        ) or ("signed-session", {"id": user_id, "username": username}),
    )
    monkeypatch.setattr(auth_routes, "_touch_last_login", lambda user_id: None)
    monkeypatch.setattr(
        login_notify,
        "notify_successful_login",
        lambda **kwargs: notifications.append(kwargs),
    )
    return service, issued, notifications


def test_local_auto_login_issues_real_session_for_active_admin(client, monkeypatch):
    _enable_local_auto_login(monkeypatch)
    service, issued, notifications = _mock_successful_session(monkeypatch)

    response = client.post(
        "/api/auth/local-auto-login",
        json={"client_type": "mobile"},
        base_url="http://127.0.0.1:5000",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    )

    assert response.status_code == 200
    assert response.get_json()["data"] == {
        "token": "signed-session",
        "userinfo": {"id": 7, "username": "localadmin"},
    }
    assert issued == [(service.user, 7, "localadmin", "mobile")]
    assert notifications[0]["extra_details"]["method"] == "local_auto_login"


@pytest.mark.parametrize("role,status", [("user", "active"), ("admin", "disabled")])
def test_local_auto_login_rejects_non_admin_or_inactive_user(
    client, monkeypatch, role, status
):
    _enable_local_auto_login(monkeypatch)
    service, issued, _ = _mock_successful_session(monkeypatch)
    service.user = {**service.user, "role": role, "status": status}

    response = client.post(
        "/api/auth/local-auto-login",
        json={},
        base_url="http://127.0.0.1:5000",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    )

    assert response.status_code == 403
    assert issued == []


def test_disabled_local_auto_login_does_not_lookup_user(client, monkeypatch):
    monkeypatch.setenv("LOCAL_AUTO_LOGIN", "false")
    monkeypatch.setenv("LOCAL_AUTO_LOGIN_PROXY_TOKEN", PROXY_TOKEN)
    monkeypatch.setattr(
        user_service_module,
        "get_user_service",
        lambda: (_ for _ in ()).throw(AssertionError("user lookup must not run")),
    )

    response = client.post(
        "/api/auth/local-auto-login",
        json={},
        base_url="http://127.0.0.1:5000",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
    )

    assert response.status_code == 403
