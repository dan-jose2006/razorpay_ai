"""Pydantic schemas for AI structured outputs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ConfidenceLevel = Literal["low", "medium", "high"]

# Only these recovery strategies can ever be recommended by the AI.
RecoveryAction = Literal[
    "payment_reminder",
    "checkout_abandonment_recovery",
    "retry_recommendation",
    "customer_support_escalation",
    "stop_recovery",
]


class GroqDiagnosisOutput(BaseModel):
    """Structured diagnosis output accepted from Groq.

    The model must return exactly these keys. Extra keys, unknown actions or
    malformed values are rejected by Pydantic and trigger the fallback path.
    """

    model_config = ConfigDict(extra="forbid")

    diagnosis: str = Field(min_length=3, max_length=500)
    evidence: list[str] = Field(min_length=1, max_length=10)
    confidence: ConfidenceLevel
    recommended_action: RecoveryAction
    reasoning: str = Field(min_length=3, max_length=2000)
    requires_human_approval: bool

    @field_validator("diagnosis", "reasoning")
    @classmethod
    def _clean_text(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 3:
            raise ValueError("must contain at least 3 non-whitespace characters")
        return cleaned

    @field_validator("evidence")
    @classmethod
    def _clean_evidence(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in values:
            text = " ".join(str(item).split())
            if not text:
                raise ValueError("evidence items must not be empty")
            if len(text) > 300:
                raise ValueError("each evidence item must be at most 300 characters")
            cleaned.append(text)
        return cleaned


__all__ = ["ConfidenceLevel", "GroqDiagnosisOutput", "RecoveryAction"]
