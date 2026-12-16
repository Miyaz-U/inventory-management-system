"""Ollama integration: the real ChatOllama client against a local fake Ollama HTTP server (no model, no network,
no download, no cost), structured-output parsing, and the two failures seen with llama3.2:3b:

1. Supervisor: "Model output did not match Route: Field required"
2. Sales Intelligence: "demand_signals failed (AttributeError)"
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import func, select

from app.ai import replenishment_tools as R
from app.ai.graph import keyword_route
from app.ai.llm import Budget, LLMError, _field_hint, make_llm, structured
from app.ai.schemas import AgentSummary, FinalAnswer, Route, ToolPlan
from app.api.ai import get_llm
from app.core.config import Settings
from app.models import AIRun, AuditLog, ProductVariant, PurchaseOrder, ReplenishmentPlan, Sale, StockMovement
from app.seed import seed_demo

API = "/api/v1"
MODEL = "llama3.2:3b"
REPL_Q = "What should I restock for the next two weeks?"


class FakeOllama:
    """Minimal /api/chat endpoint speaking Ollama's streaming NDJSON protocol. `reply(body)` returns the
    assistant text, or (status, error) to simulate an error response. Every request body is recorded."""

    def __init__(self, reply):
        self.reply, self.requests = reply, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                out = outer.reply(body)
                if isinstance(out, tuple):
                    status, err = out
                    data = json.dumps({"error": err}).encode()
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                lines = [{"model": body["model"], "created_at": "2026-12-16T00:00:00Z",
                          "message": {"role": "assistant", "content": out}, "done": False},
                         {"model": body["model"], "created_at": "2026-12-16T00:00:00Z",
                          "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
                          "prompt_eval_count": 40, "eval_count": 12}]
                data = "".join(json.dumps(x) + "\n" for x in lines).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def llm(self):
        llm, note = make_llm(Settings(llm_provider="ollama", llm_model=MODEL, llm_base_url=self.url))
        assert note == "" and type(llm).__name__ == "ChatOllama"
        return llm

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama():
    servers = []

    def start(reply):
        servers.append(FakeOllama(reply))
        return servers[-1]
    yield start
    for s in servers:
        s.close()


def budget():
    return Budget(max_calls=6, max_tokens=6000, timeout_s=10)


def system_of(body):
    return body["messages"][0]["content"]


# ---------- supervisor routing (failure 1) ----------


def test_valid_route_through_the_real_ollama_client_uses_schema_constrained_output(ollama):
    srv = ollama(lambda b: json.dumps({"agents": ["inventory", "sales"], "reason": "Mixed question"}))
    r = structured(srv.llm(), budget(), "You are the Retail Supervisor", "Stock and sales?", Route)
    assert r.agents == ["inventory", "sales"] and r.reason == "Mixed question"
    sent = srv.requests[0]
    assert sent["model"] == MODEL
    # The Route JSON schema is sent as Ollama's `format`, so decoding cannot omit a required field.
    assert sent["format"] == Route.model_json_schema()
    # The prompt describes the fields instead of pasting the raw schema (small models copied the schema back).
    assert '"properties"' not in system_of(sent) and '- "reason": string (required)' in system_of(sent)


def test_old_ollama_that_rejects_a_schema_format_falls_back_to_json_mode(ollama):
    def reply(body):
        if isinstance(body.get("format"), dict):
            return 400, "invalid format: expected \"json\""
        return json.dumps({"agents": ["sales"], "reason": "Sales question"})
    srv = ollama(reply)
    assert structured(srv.llm(), budget(), "Supervisor", "q", Route).agents == ["sales"]
    assert [type(r["format"]).__name__ for r in srv.requests] == ["dict", "str"]
    assert srv.requests[1]["format"] == "json"


@pytest.mark.parametrize("text,error", [
    # what llama3.2:3b produced when given the raw JSON schema: a copy of the schema, not an instance
    (json.dumps({"type": "object", "properties": {"agents": {"type": "array"}, "reason": {"type": "string"}},
                 "required": ["agents", "reason"]}), "Route: agents: Field required"),
    (json.dumps({"agents": ["inventory"]}), "Route: reason: Field required"),
    (json.dumps({"agents": ["warehouse"], "reason": "x"}), "Route: agents.0:"),
    (json.dumps({"agents": [], "reason": "x"}), "Route: agents:"),
    ("Sure! I will route this to inventory.", "Model did not return JSON"),
    ('{"agents": ["inventory"], "reason": }', "was not valid JSON"),
])
def test_invalid_route_output_is_rejected_with_the_failing_field(ollama, text, error):
    srv = ollama(lambda b: text)
    with pytest.raises(LLMError, match=error.replace(".", r"\.")):
        structured(srv.llm(), budget(), "Supervisor", "q", Route)


@pytest.mark.parametrize("wrapper", ["Route", "properties", "output"])
def test_single_key_wrappers_are_unwrapped_but_nothing_else_is_relaxed(ollama, wrapper):
    srv = ollama(lambda b: json.dumps({wrapper: {"agents": ["inventory"], "reason": "Stock question"}}))
    assert structured(srv.llm(), budget(), "Supervisor", "q", Route).agents == ["inventory"]
    srv2 = ollama(lambda b: json.dumps({"something": {"agents": ["inventory"], "reason": "r"}}))
    with pytest.raises(LLMError):
        structured(srv2.llm(), budget(), "Supervisor", "q", Route)


def test_field_hints_cover_every_schema_the_agents_use():
    assert _field_hint(Route) == ('- "agents": list of "inventory" | "sales" | "replenishment" (required)\n'
                                  '- "reason": string (required)')
    assert '"calls": list of object {"name", "args"} (required)' in _field_hint(ToolPlan)
    assert '"summary": string (required)' in _field_hint(AgentSummary)
    assert '"reasoning_summary": string (required)' in _field_hint(FinalAnswer)


def test_invalid_supervisor_output_falls_back_to_the_deterministic_route(client, manager_h, db, ollama):
    seed_demo(db)
    srv = ollama(lambda b: json.dumps({"agents": ["inventory"]}) if "Retail Supervisor of" in system_of(b)
                 else ("{}" if "Combine" not in system_of(b) else json.dumps({"answer": "a", "reasoning_summary": "r"})))
    client.app.dependency_overrides[get_llm] = lambda: (srv.llm(), "")
    try:
        r = client.post(f"{API}/ai/ask", json={"question": REPL_Q}, headers=manager_h).json()
    finally:
        client.app.dependency_overrides.pop(get_llm, None)
    assert r["agents"] == keyword_route(REPL_Q).agents == ["inventory", "sales", "replenishment"]
    sup = next(t for t in r["trace"] if t["step"] == "supervisor")
    assert sup["mode"] == "deterministic"
    assert any("Route: reason: Field required" in x for x in r["answer"]["limitations"])


# ---------- demand_signals (failure 2) ----------


def _new_product_without_history(client, h):
    c = client.post(f"{API}/categories", json={"name": "Scarves"}, headers=h).json()
    p = client.post(f"{API}/products", json={"style_code": "SCF1", "name": "Silk Scarf", "mrp": "500",
                                             "selling_price": "450", "category_id": c["id"]}, headers=h).json()
    client.post(f"{API}/products/{p['id']}/variants", json={"sizes": ["Free"], "colors": ["Red"]}, headers=h)
    return "SCF1-RED-FREE"


def test_demand_signals_handles_a_variant_with_no_forecast(client, manager_h, db):
    """Root cause: a variant with no sales history at variant, style or category level has `rate = None` in the
    calculation; demand_signals called `.get` on it (AttributeError)."""
    seed_demo(db)
    sku = _new_product_without_history(client, manager_h)
    snap = R.snapshot(db)
    row = next(r for r in snap["results"].values() if r["sku"] == sku)
    assert row["rate"] is None and row["forecast_level"] == "none"
    out = R.demand_signals(db, R.Pick(query="SCF1"))
    v = out["variants"][0]
    assert v["sku"] == sku and v["units_per_day"] is None and v["recent_rate"] is None and v["long_rate"] is None
    # Variants that do have history keep exactly the figures of the calculation.
    full = R.demand_signals(db, R.Pick(limit=30))
    for v in full["variants"]:
        r = next(x for x in snap["results"].values() if x["sku"] == v["sku"])
        assert v["units_per_day"] == R.s(r["figures"]["r"])
        assert v["recent_rate"] == R.s(((r["rate"] or {}).get("recent") or {}).get("rate"))


def test_sales_agent_reports_no_tool_failure_for_a_product_without_history(client, manager_h, db):
    seed_demo(db)
    _new_product_without_history(client, manager_h)
    r = client.post(f"{API}/ai/ask", json={"question": "What should I restock for SCF1-RED-FREE?"},
                    headers=manager_h).json()
    assert "sales" in r["agents"]
    assert not any("failed" in x for x in r["answer"]["limitations"])
    sales = next(a for a in r["answer"]["agent_results"] if a["agent"] == "sales")
    assert sales["data"]["demand_signals"]["variants"][0]["units_per_day"] is None
    assert any("not enough sales history" in f for f in sales["findings"])


# ---------- a full four-agent run through the real Ollama client ----------


def _counts(db):
    db.expire_all()
    return tuple(db.scalar(select(func.count()).select_from(m)) for m in (
        ReplenishmentPlan, PurchaseOrder, AuditLog, StockMovement, Sale)) + (
        tuple(db.scalars(select(ProductVariant.stock_qty).order_by(ProductVariant.id))),)


def _well_behaved_model(body):
    system = system_of(body)
    if "Retail Supervisor of a single" in system:
        return json.dumps({"agents": ["replenishment"], "reason": "Asks what to restock"})
    if "Combine the specialists" in system:
        return json.dumps({"answer": "Restock the critical items first.", "reasoning_summary": "From the plan."})
    if "Stock Replenishment Agent" in system:
        return json.dumps({"summary": "Order the critical items first; quantities come from the plan.",
                           "findings": [], "recommendations": []})
    return json.dumps({"summary": "Overview from the tool data.", "findings": [], "recommendations": []})


def test_four_agents_run_on_the_shared_ollama_model_without_fallback(client, manager_h, db, ollama):
    seed_demo(db)
    srv = ollama(_well_behaved_model)
    model = srv.llm()
    client.app.dependency_overrides[get_llm] = lambda: (model, "")
    before = _counts(db)
    try:
        d = client.post(f"{API}/ai/ask", json={"question": REPL_Q}, headers=manager_h).json()
    finally:
        client.app.dependency_overrides.pop(get_llm, None)
    assert d["mode"] == "llm", d["answer"]["limitations"]
    assert d["agents"] == ["inventory", "sales", "replenishment"]
    assert not any("built-in" in x or "failed" in x for x in d["answer"]["limitations"])
    assert next(t for t in d["trace"] if t["step"] == "supervisor")["mode"] == "llm"
    assert {t["step"]: t["summary"] for t in d["trace"] if "summary" in t} == {
        "inventory_agent": "llm", "sales_agent": "llm", "replenishment_agent": "llm"}
    # Supervisor + three explanations + final answer = 5 model calls (limit 6); all to the same local model,
    # each constrained to its own schema.
    assert len(srv.requests) == 5
    assert {r["model"] for r in srv.requests} == {MODEL}
    assert all(isinstance(r["format"], dict) and r["format"].get("required") for r in srv.requests)
    # Database figures stay authoritative: quantities come from the calculation, not the model.
    repl = next(r for r in d["answer"]["agent_results"] if r["agent"] == "replenishment")
    recs = repl["data"]["replenishment_recommendations"]
    assert repl["key_figures"]["Items to order"] == str(recs["total_recommendations"])
    # The agents changed nothing (only the AI run record is written, by the service).
    assert _counts(db) == before
    assert db.scalar(select(func.count()).select_from(AIRun)) == 1
