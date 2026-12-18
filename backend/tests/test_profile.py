"""Self-service profile editing: PATCH /auth/me changes only the signed-in user's own username and full name."""
import threading

import pytest
from sqlalchemy import select

from app.models import AuditLog, User

API = "/api/v1"


def me(client, h):
    return client.get(f"{API}/auth/me", headers=h).json()


@pytest.mark.parametrize("who", ["admin", "manager", "cashier"])
def test_every_role_can_edit_own_username_and_full_name(client, login, db, who):
    h = login(who)
    r = client.patch(f"{API}/auth/me", headers=h, json={"username": f"{who}.new", "full_name": f"New {who}"})
    assert r.status_code == 200, r.text
    assert (r.json()["username"], r.json()["full_name"], r.json()["role"]) == (f"{who}.new", f"New {who}", who)
    # persisted, and the existing session keeps working (the token identifies the user by id)
    db.expire_all()
    u = db.scalar(select(User).where(User.username == f"{who}.new"))
    assert u.full_name == f"New {who}" and u.role == who and u.is_active
    assert me(client, h)["username"] == f"{who}.new"


def test_new_username_is_the_login_identifier(client, login):
    h = login("cashier")
    client.patch(f"{API}/auth/me", headers=h, json={"username": "Asha.K"})
    assert client.post(f"{API}/auth/login", json={"username": "cashier", "password": "password123"}).status_code == 401
    r = client.post(f"{API}/auth/login", json={"username": "asha.k", "password": "password123"})  # case-insensitive
    assert r.status_code == 200 and r.json()["user"]["username"] == "Asha.K"


def test_full_name_only_keeps_username(client, manager_h):
    r = client.patch(f"{API}/auth/me", headers=manager_h, json={"full_name": "  Priya Sharma  "})
    assert r.status_code == 200
    assert (r.json()["username"], r.json()["full_name"]) == ("manager", "Priya Sharma")  # whitespace trimmed


@pytest.mark.parametrize("taken", ["admin", "ADMIN", "Admin"])
def test_username_must_be_unique_case_insensitively(client, manager_h, db, taken):
    r = client.patch(f"{API}/auth/me", headers=manager_h, json={"username": taken})
    assert r.status_code == 409 and r.json()["detail"] == "Username already exists"
    db.expire_all()
    assert db.scalar(select(User.username).where(User.role == "manager")) == "manager"


def test_changing_case_of_own_username_is_allowed(client, manager_h):
    r = client.patch(f"{API}/auth/me", headers=manager_h, json={"username": "Manager"})
    assert r.status_code == 200 and r.json()["username"] == "Manager"


@pytest.mark.parametrize("body", [
    {"username": "ab"}, {"username": "x" * 51}, {"username": "has space"}, {"username": "bad@name"},
    {"username": ""}, {"full_name": ""}, {"full_name": "   "}, {"full_name": "x" * 121},
])
def test_invalid_input_is_rejected(client, manager_h, db, body):
    assert client.patch(f"{API}/auth/me", headers=manager_h, json=body).status_code == 422
    db.expire_all()
    u = db.scalar(select(User).where(User.role == "manager"))
    assert (u.username, u.full_name) == ("manager", "Manager")


@pytest.mark.parametrize("extra", [{"role": "admin"}, {"is_active": False}, {"id": 1}, {"user_id": 1},
                                   {"password": "newpassword1"}, {"store_id": 2}])
def test_role_status_and_other_fields_cannot_be_changed(client, cashier_h, db, extra):
    r = client.patch(f"{API}/auth/me", headers=cashier_h, json={"full_name": "Hacker", **extra})
    assert r.status_code == 422
    db.expire_all()
    u = db.scalar(select(User).where(User.username == "cashier"))
    assert (u.role, u.is_active, u.full_name) == ("cashier", True, "Cashier")


def test_cannot_edit_another_users_profile(client, cashier_h, db):
    # there is no id in the path or body: the account is always the token's
    admin_id = db.scalar(select(User.id).where(User.username == "admin"))
    assert client.patch(f"{API}/auth/me?user_id={admin_id}", headers=cashier_h,
                        json={"full_name": "Changed"}).json()["username"] == "cashier"
    assert client.patch(f"{API}/users/{admin_id}", headers=cashier_h, json={"full_name": "Changed"}).status_code == 403
    db.expire_all()
    assert db.get(User, admin_id).full_name == "Admin"


def test_requires_authentication(client):
    assert client.patch(f"{API}/auth/me", json={"full_name": "X"}).status_code == 401


def test_change_is_audited_and_no_op_is_not(client, manager_h, db):
    client.patch(f"{API}/auth/me", headers=manager_h, json={"username": "manager", "full_name": "Manager"})
    client.patch(f"{API}/auth/me", headers=manager_h, json={"username": "mgr", "full_name": "Mgr One"})
    db.expire_all()
    logs = db.scalars(select(AuditLog).where(AuditLog.action == "update_profile")).all()
    assert len(logs) == 1
    assert logs[0].details == {"username": {"from": "manager", "to": "mgr"}, "full_name": {"from": "Manager", "to": "Mgr One"}}


def test_deactivated_user_cannot_edit(client, login, admin_h, db):
    h = login("cashier")
    cid = db.scalar(select(User.id).where(User.username == "cashier"))
    client.patch(f"{API}/users/{cid}", headers=admin_h, json={"is_active": False})
    assert client.patch(f"{API}/auth/me", headers=h, json={"full_name": "X"}).status_code in (401, 403)


def test_admin_user_management_still_works(client, admin_h, login):
    r = client.post(f"{API}/users", headers=admin_h, json={"username": "Ravi", "full_name": "Ravi", "password": "password123",
                                                         "role": "cashier"})
    assert r.status_code == 201
    # the self-service rename respects users created by the admin, in any case
    assert client.patch(f"{API}/auth/me", headers=login("manager"), json={"username": "ravi"}).status_code == 409
    uid = r.json()["id"]
    assert client.patch(f"{API}/users/{uid}", headers=admin_h, json={"full_name": "Ravi K"}).json()["full_name"] == "Ravi K"
    assert client.post(f"{API}/users", headers=admin_h, json={"username": "RAVI", "full_name": "x", "password": "password123",
                                                            "role": "cashier"}).status_code == 409


def test_concurrent_renames_to_the_same_username_allow_only_one(client, login, db):
    hs = [login("manager"), login("cashier")]
    codes = []
    threads = [threading.Thread(target=lambda h=h: codes.append(
        client.patch(f"{API}/auth/me", headers=h, json={"username": "same.name"}).status_code)) for h in hs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    db.expire_all()
    assert len(db.scalars(select(User).where(User.username == "same.name")).all()) == 1
    assert sorted(codes) == [200, 409]
