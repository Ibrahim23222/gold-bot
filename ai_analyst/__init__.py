"""Isolated AI-primary analyst foundation for GOLD AI ELITE.

This package is advisory-only. It has no Telegram, broker, order, or live-bot
integration. A separate deterministic risk gate must validate every decision.
"""

from .schemas import AnalystDecision, validate_decision

__all__ = ["AnalystDecision", "validate_decision"]
