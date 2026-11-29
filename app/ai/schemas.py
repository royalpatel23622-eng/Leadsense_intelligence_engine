"""Pydantic schemas for AI output. Every AI response is validated against these."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field


def _trim(n: int):
    return BeforeValidator(lambda v: v.strip()[:n] if isinstance(v, str) else v)


Short = Annotated[str, _trim(240)]
Medium = Annotated[str, _trim(600)]
Long = Annotated[str, _trim(1400)]


class SignalGroup(BaseModel):
    title: Short
    signal_ids: list[str] = Field(default_factory=list, max_length=20)
    underlying_problem: Medium


class OpportunityInsight(BaseModel):
    opportunity_id: str
    interpretation: Medium
    recommended_next_steps: list[Short] = Field(default_factory=list, max_length=5)
    outreach_angle: Medium = ""


class AIAnalysis(BaseModel):
    executive_summary: Long
    signal_groups: list[SignalGroup] = Field(default_factory=list, max_length=8)
    opportunity_insights: list[OpportunityInsight] = Field(default_factory=list, max_length=12)
    caveats: list[Short] = Field(default_factory=list, max_length=6)
