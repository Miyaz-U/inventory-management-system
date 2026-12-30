"""The 20 existing read-only tools, grouped by capability. Execution goes through `tools.run_tool` with the
tool's owning capability, so the existing permission check and Pydantic argument validation apply unchanged."""

import time

from app.ai import tools as T
from app.ai.unified.state import CAPABILITIES

# Presentation groups (what the assistant can do); execution uses the owning capability below.
GROUPS = {
    "inventory": ("stock_summary", "low_stock_items", "stock_by_category", "variant_stock", "dead_stock",
                  "inventory_position"),
    "sales": ("sales_summary", "top_products", "sales_by_category", "sales_by_size_color", "daily_trend",
              "demand_signals"),
    "replenishment_and_transfers": ("replenishment_recommendations", "festival_outlook", "latest_saved_plan",
                                    "transfer_evaluation", "supplier_options", "forecast_accuracy"),
    "retail_operations": ("payment_mix", "recent_movements"),
}


def owner(name: str) -> str | None:
    """The capability whose tool set holds the tool (None = no such tool)."""
    return next((c for c in CAPABILITIES if name in T.agent_tools(c)), None)


def all_tools() -> list[str]:
    return sorted(n for c in CAPABILITIES for n in T.agent_tools(c))


def describe(capabilities=CAPABILITIES) -> str:
    return "\n".join(f"[{c}]\n{T.describe_tools(c)}" for c in capabilities)


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


def run_calls(db, capability: str, plan: list[dict], trace: list, limitations: list) -> dict:
    """Run one capability's planned calls; denied/invalid/blocked/failed calls are traced, never fatal."""
    data = {}
    for call in plan:
        t0 = time.monotonic()
        entry = {"step": "assistant", "capability": capability, "tool": call["name"], "args": call.get("args", {})}
        try:
            data[call["name"]] = T.run_tool(db, capability, call["name"], call.get("args", {}))
            entry["status"] = "ok"
        except T.ToolDenied as e:
            entry["status"] = "denied"
            limitations.append(str(e))
        except T.ReadOnlyViolation as e:
            entry["status"] = "blocked"
            limitations.append(str(e))
            db.rollback()
        except ValueError as e:
            entry["status"] = "invalid"
            limitations.append(str(e))
        except Exception as e:  # a failing tool must not sink the answer: report it, use no figures from it
            entry["status"] = "error"
            limitations.append(f"assistant: {call['name']} failed ({type(e).__name__}); its figures are omitted")
            db.rollback()
        entry["ms"] = _ms(t0)
        trace.append(entry)
    return data
