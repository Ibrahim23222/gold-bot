"""OpenAI Agents SDK adapter. No tools or trading actions are exposed."""
from __future__ import annotations

import json
import os
from typing import Any

from .market_context import validate_market_context
from .prompts import ANALYST_INSTRUCTIONS
from .schemas import AnalystDecision, InvalidAnalystOutput, validate_decision


class AnalystNotConfigured(RuntimeError):
    """Raised when AI analysis is not explicitly configured."""


class AnalystExecutionError(RuntimeError):
    """Raised when the model run fails or returns unusable output."""


def _build_agent():
    api_key = os.getenv("OPENAI_API_KEY")
    model = os.getenv("GOLD_AI_ANALYST_MODEL")
    if not api_key or not model:
        raise AnalystNotConfigured(
            "Set OPENAI_API_KEY and GOLD_AI_ANALYST_MODEL to enable the isolated analyst"
        )
    try:
        from agents import Agent
    except ImportError as exc:
        raise AnalystNotConfigured(
            "Install the optional requirements-ai.txt dependencies first"
        ) from exc

    return Agent(
        name="GOLD AI ELITE Primary Analyst",
        instructions=ANALYST_INSTRUCTIONS,
        model=model,
    )


async def analyze_market(context: dict[str, Any]) -> AnalystDecision:
    """Analyze a validated snapshot. Any failure is surfaced; callers must WAIT."""
    validated = validate_market_context(context)
    agent = _build_agent()
    try:
        from agents import Runner
        result = await Runner.run(
            agent,
            json.dumps(validated, ensure_ascii=False, allow_nan=False),
            max_turns=1,
        )
        raw_output = result.final_output
        payload = json.loads(raw_output) if isinstance(raw_output, str) else raw_output
        return validate_decision(payload)
    except (InvalidAnalystOutput, json.JSONDecodeError):
        raise
    except Exception as exc:
        raise AnalystExecutionError("AI analyst execution failed") from exc
