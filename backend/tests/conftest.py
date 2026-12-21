import os

# Tests must not depend on the developer's machine: ignore backend/.env and any LLM_*/AI_* variables,
# so every Settings() uses the code defaults (built-in AI, default limits) unless a test overrides them.
for _k in [k for k in os.environ if k.upper().startswith(("LLM_", "AI_"))]:
    del os.environ[_k]
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ["LLM_PROVIDER"] = "none"

from app.core import config as _config  # noqa: E402

_config.Settings.model_config["env_file"] = None
_config.get_settings.cache_clear()

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.api import auth as auth_api
from app.core import db as dbmod
from app.core.db import Base
from app.core.security import hash_password
from app.main import create_app
from app.models import StoreSettings, User
from app.services.stores import ensure_default_store, grant_access


@pytest.fixture
def engine(tmp_path):
    eng = dbmod.make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine):
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as s:
        s.add(StoreSettings(id=1))
        for name, role in (("admin", "admin"), ("manager", "manager"), ("cashier", "cashier")):
            s.add(User(username=name, full_name=name.title(), role=role, password_hash=hash_password("password123")))
        s.flush()
        main = ensure_default_store(s)
        for u in s.scalars(select(User)):
            grant_access(s, u, main)
        s.commit()
        yield s


@pytest.fixture
def client(engine, db):
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override():
        with Session() as s:
            yield s

    auth_api._attempts.clear()
    app = create_app()
    app.dependency_overrides[dbmod.get_db] = override
    with TestClient(app) as c:
        yield c


def _token(client, username, password="password123"):
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin_h(client):
    return _token(client, "admin")


@pytest.fixture
def manager_h(client):
    return _token(client, "manager")


@pytest.fixture
def cashier_h(client):
    return _token(client, "cashier")


@pytest.fixture
def login(client):
    return lambda u, p="password123": _token(client, u, p)


@pytest.fixture
def retail(client, manager_h):
    """Category, one product with four variants and two suppliers (replenishment tests)."""
    api = "/api/v1"
    cat = client.post(f"{api}/categories", json={"name": "Kurtas"}, headers=manager_h).json()
    p = client.post(f"{api}/products", headers=manager_h, json={
        "style_code": "KRT-1", "name": "Cotton Kurta", "category_id": cat["id"], "gender": "women",
        "mrp": "1499", "selling_price": "1299", "cost_price": "600"}).json()
    variants = client.post(f"{api}/products/{p['id']}/variants", headers=manager_h,
                           json={"sizes": ["M", "L"], "colors": ["Red", "Blue"]}).json()
    sup = [client.post(f"{api}/suppliers", headers=manager_h, json={"name": n}).json()
           for n in ("Alpha Textiles", "Beta Fabrics")]
    return {"category": cat, "product": p, "variants": variants, "suppliers": sup}
