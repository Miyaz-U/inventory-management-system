import pytest

API = "/api/v1"


def test_health_and_openapi(client):
    assert client.get(f"{API}/health").json() == {"status": "ok"}
    spec = client.get("/api/openapi.json")
    assert spec.status_code == 200 and "/api/v1/auth/login" in spec.json()["paths"]
    assert client.get("/api/docs").status_code == 200
    assert client.get(f"{API}/health").headers["X-Frame-Options"] == "DENY"


def test_login_success_and_me(client, admin_h):
    r = client.get(f"{API}/auth/me", headers=admin_h)
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert "password_hash" not in r.json()


def test_login_case_insensitive_username(client):
    assert client.post(f"{API}/auth/login", json={"username": "ADMIN", "password": "password123"}).status_code == 200


@pytest.mark.parametrize("body", [{"username": "admin", "password": "wrong"}, {"username": "ghost", "password": "x"}])
def test_login_failures(client, body):
    r = client.post(f"{API}/auth/login", json=body)
    assert r.status_code == 401


def test_login_validation_rejects_extra_fields(client):
    r = client.post(f"{API}/auth/login", json={"username": "admin", "password": "p", "role": "admin"})
    assert r.status_code == 422


def test_login_rate_limited(client):
    codes = [client.post(f"{API}/auth/login", json={"username": "admin", "password": "bad"}).status_code
             for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


@pytest.mark.parametrize("header", [None, {"Authorization": "Bearer not-a-token"}])
def test_protected_requires_valid_token(client, header):
    assert client.get(f"{API}/auth/me", headers=header or {}).status_code == 401


def test_inactive_user_token_rejected(client, admin_h, cashier_h):
    users = {u["username"]: u for u in client.get(f"{API}/users", headers=admin_h).json()}
    client.patch(f"{API}/users/{users['cashier']['id']}", json={"is_active": False}, headers=admin_h)
    assert client.get(f"{API}/auth/me", headers=cashier_h).status_code == 401
    assert client.post(f"{API}/auth/login", json={"username": "cashier", "password": "password123"}).status_code == 401


def test_change_password(client, cashier_h, login):
    r = client.post(f"{API}/auth/change-password", headers=cashier_h,
                    json={"current_password": "wrong", "new_password": "newpass123"})
    assert r.status_code == 400
    r = client.post(f"{API}/auth/change-password", headers=cashier_h,
                    json={"current_password": "password123", "new_password": "newpass123"})
    assert r.status_code == 204
    login("cashier", "newpass123")


def test_change_password_min_length(client, cashier_h):
    r = client.post(f"{API}/auth/change-password", headers=cashier_h,
                    json={"current_password": "password123", "new_password": "short"})
    assert r.status_code == 422


# ---- role matrix ----
ADMIN_ONLY = [("get", "/users"), ("post", "/users"), ("put", "/settings"), ("get", "/audit-logs")]


@pytest.mark.parametrize("method,path", ADMIN_ONLY)
@pytest.mark.parametrize("who", ["manager_h", "cashier_h"])
def test_admin_only_endpoints_forbidden(client, request, method, path, who):
    h = request.getfixturevalue(who)
    kwargs = {"json": {}} if method != "get" else {}
    assert getattr(client, method)(f"{API}{path}", headers=h, **kwargs).status_code == 403


def test_dashboard_roles(client, admin_h, manager_h, cashier_h):
    assert client.get(f"{API}/dashboard", headers=admin_h).status_code == 200
    assert client.get(f"{API}/dashboard", headers=manager_h).status_code == 200
    assert client.get(f"{API}/dashboard", headers=cashier_h).status_code == 403


def test_settings_readable_by_all(client, cashier_h):
    r = client.get(f"{API}/settings", headers=cashier_h)
    assert r.status_code == 200 and r.json()["gst_rate_low"] == "5.00"


# ---- users ----
def test_user_crud_and_audit(client, admin_h, login):
    r = client.post(f"{API}/users", headers=admin_h,
                    json={"username": "riya", "full_name": "Riya S", "password": "secret123", "role": "cashier"})
    assert r.status_code == 201
    uid = r.json()["id"]
    assert client.post(f"{API}/users", headers=admin_h, json={"username": "RIYA", "full_name": "x",
                       "password": "secret123", "role": "cashier"}).status_code == 409
    r = client.patch(f"{API}/users/{uid}", headers=admin_h, json={"role": "manager", "password": "another123"})
    assert r.status_code == 200 and r.json()["role"] == "manager"
    login("riya", "another123")
    assert client.patch(f"{API}/users/9999", headers=admin_h, json={"role": "manager"}).status_code == 404
    logs = client.get(f"{API}/audit-logs?q=user", headers=admin_h).json()
    actions = {(i["action"], i["entity_id"]) for i in logs["items"]}
    assert ("create", uid) in actions and ("update", uid) in actions
    assert all("another123" not in str(i["details"]) for i in logs["items"])


@pytest.mark.parametrize("body", [
    {"username": "ab", "full_name": "x", "password": "secret123", "role": "cashier"},
    {"username": "bad name", "full_name": "x", "password": "secret123", "role": "cashier"},
    {"username": "valid", "full_name": "x", "password": "short", "role": "cashier"},
    {"username": "valid", "full_name": "x", "password": "secret123", "role": "superuser"},
])
def test_user_validation(client, admin_h, body):
    assert client.post(f"{API}/users", headers=admin_h, json=body).status_code == 422


def test_admin_cannot_demote_or_deactivate_self(client, admin_h):
    me = client.get(f"{API}/auth/me", headers=admin_h).json()
    assert client.patch(f"{API}/users/{me['id']}", headers=admin_h, json={"is_active": False}).status_code == 400
    assert client.patch(f"{API}/users/{me['id']}", headers=admin_h, json={"role": "cashier"}).status_code == 400


# ---- settings ----
def _settings(client, h):
    return client.get(f"{API}/settings", headers=h).json()


def test_update_settings(client, admin_h):
    s = _settings(client, admin_h) | {"store_name": "Trendz", "gstin": "29ABCDE1234F1Z5", "gst_rate_high": "12"}
    r = client.put(f"{API}/settings", headers=admin_h, json=s)
    assert r.status_code == 200 and r.json()["store_name"] == "Trendz" and r.json()["gst_rate_high"] == "12.00"
    assert client.get(f"{API}/audit-logs?q=settings", headers=admin_h).json()["total"] == 1


@pytest.mark.parametrize("patch", [{"gstin": "BAD"}, {"gst_rate_low": "30"}, {"cashier_max_discount_pct": "-1"},
                                   {"invoice_prefix": "inv/"}, {"store_name": ""}])
def test_settings_validation(client, admin_h, patch):
    assert client.put(f"{API}/settings", headers=admin_h, json=_settings(client, admin_h) | patch).status_code == 422


def test_audit_pagination(client, admin_h):
    r = client.get(f"{API}/audit-logs?page=1&page_size=1", headers=admin_h).json()
    assert r["page_size"] == 1 and len(r["items"]) == 1 and r["total"] >= 1
    assert client.get(f"{API}/audit-logs?page_size=1000", headers=admin_h).status_code == 422
