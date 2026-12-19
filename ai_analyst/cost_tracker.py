"""Provider-neutral token usage recording helpers; no assumed price schedule."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class UsageRecord:
    model: str
    input_tokens: Optional[int]
    output_tokens: Optional[int]

    @property
    def total_tokens(self) -> Optional[int]:
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens


def make_usage_record(model: str, input_tokens=None, output_tokens=None) -> UsageRecord:
    if not isinstance(model, str) or not model.strip():
        raise ValueError("model is required")
    for value in (input_tokens, output_tokens):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("token counts must be non-negative integers or None")
    return UsageRecord(model.strip(), input_tokens, output_tokens)
