"""Unified Trendz AI Assistant: one agent over the same read-only tools, fixed plans, evidence checks and fallback
as the four-agent graph (app.ai.graph), which stays the default. Selected with AI_ENGINE=unified."""

from app.ai.unified.graph import UNIFIED_GRAPH

__all__ = ["UNIFIED_GRAPH"]
