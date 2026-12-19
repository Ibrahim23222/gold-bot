"""Independent runtime mode controller for the optional AI analyst.

This module is deliberately not wired into the live bot or signal pipeline.
Default mode is OFF. Mode changes affect this process only; deployment/runtime
configuration remains the responsibility of a later, separately reviewed step.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
from threading import RLock


class AIMode(str, Enum):
    OFF = "OFF"
    SHADOW = "SHADOW"
    PRIMARY = "PRIMARY"


@dataclass(frozen=True)
class AIModeSnapshot:
    mode: AIMode
    runs_analysis: bool
    may_propose_direction: bool


class AIModeController:
    """Small thread-safe controller; it grants no trading or publishing access."""

    def __init__(self, initial_mode: AIMode | str = AIMode.OFF) -> None:
        self._lock = RLock()
        self._mode = self._parse_mode(initial_mode)

    @staticmethod
    def _parse_mode(value: AIMode | str) -> AIMode:
        if isinstance(value, AIMode):
            return value
        if not isinstance(value, str):
            raise ValueError("AI mode must be OFF, SHADOW, or PRIMARY")
        try:
            return AIMode(value.strip().upper())
        except ValueError as exc:
            raise ValueError("AI mode must be OFF, SHADOW, or PRIMARY") from exc

    @classmethod
    def from_environment(cls, variable: str = "GOLD_AI_MODE") -> "AIModeController":
        """Load a mode from environment; missing or invalid values fail closed to OFF."""
        raw = os.getenv(variable, AIMode.OFF.value)
        try:
            return cls(raw)
        except ValueError:
            return cls(AIMode.OFF)

    def set_mode(self, mode: AIMode | str) -> AIModeSnapshot:
        parsed = self._parse_mode(mode)
        with self._lock:
            self._mode = parsed
            return self.snapshot()

    def get_mode(self) -> AIMode:
        with self._lock:
            return self._mode

    def snapshot(self) -> AIModeSnapshot:
        with self._lock:
            mode = self._mode
            return AIModeSnapshot(
                mode=mode,
                runs_analysis=mode in (AIMode.SHADOW, AIMode.PRIMARY),
                may_propose_direction=mode is AIMode.PRIMARY,
            )

    def should_run_analysis(self) -> bool:
        return self.snapshot().runs_analysis

    def may_use_ai_proposal(self) -> bool:
        """True means proposal may be evaluated by a separate safety gate only."""
        return self.snapshot().may_propose_direction


# Safe-by-default singleton for future integration; importing it has no side effects.
ai_mode_controller = AIModeController.from_environment()
