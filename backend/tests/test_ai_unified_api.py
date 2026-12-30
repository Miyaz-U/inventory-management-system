"""API compatibility of the engine switch: /ai/status, /ai/ask, /ai/runs and /ai/runs/{id} keep their response
format under both engines, and runs saved by either engine stay readable after switching."""

import pytest

from app.core.config import get_settings
from tests.test_ai import store  # noqa: F401 - fixture

API = "/api/v1"


@pytest.fixture
def set_engine(monkeypatch):
    return lambda name: monkeypatch.setattr(get_settings(), "ai_engine", name)


def ask(client, h, q):
    r = client.post(f"{API}/ai/ask", json={"question": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def keys(x) -> set:
    return set(x)


def test_status_names_the_engine_and_keeps_its_shape(client, manager_h, set_engine):
    legacy = client.get(f"{API}/ai/status", headers=manager_h).json()
    assert legacy["engine"] == "legacy" and set(legacy["agents"]) == {"supervisor", "inventory", "sales",
                                                                      "replenishment"}
    set_engine("unified")
    unified = client.get(f"{API}/ai/status", headers=manager_h).json()
    assert keys(unified) == keys(legacy)
    assert unified["engine"] == "unified" and unified["agents"] == {"assistant": "Trendz AI Assistant"}
    assert unified["tools"] == {"assistant": sorted(t for ts in legacy["tools"].values() for t in ts)}
    assert len(unified["tools"]["assistant"]) == 20
    assert unified["limits"] == legacy["limits"] and unified["mode"] == legacy["mode"] == "deterministic"


def test_ask_and_runs_keep_the_same_response_format(client, manager_h, store, set_engine):  # noqa: F811
    old = ask(client, manager_h, "Which items are low on stock?")
    set_engine("unified")
    new = ask(client, manager_h, "Which items are low on stock?")
    assert keys(new) == keys(old) and keys(new["answer"]) == keys(old["answer"])
    for a, b in zip(old["answer"]["agent_results"], new["answer"]["agent_results"], strict=True):
        assert keys(a) == keys(b)
    listed = client.get(f"{API}/ai/runs", headers=manager_h).json()
    assert [r["agents"] for r in listed[:2]] == [["assistant"], ["inventory"]]
    assert keys(listed[0]) == keys(listed[1])


def test_runs_saved_by_either_engine_stay_readable_after_switching(client, manager_h, store, set_engine):  # noqa: F811
    q = "Generate a replenishment plan"
    old = ask(client, manager_h, q)
    set_engine("unified")
    new = ask(client, manager_h, q)
    old_again = client.get(f"{API}/ai/runs/{old['id']}", headers=manager_h).json()
    assert old_again["answer"] == old["answer"] and old_again["agents"] == old["agents"] == [
        "inventory", "sales", "replenishment"]
    set_engine("legacy")
    new_again = client.get(f"{API}/ai/runs/{new['id']}", headers=manager_h).json()
    assert new_again["answer"] == new["answer"] and new_again["answer"]["agents_used"] == ["assistant"]
