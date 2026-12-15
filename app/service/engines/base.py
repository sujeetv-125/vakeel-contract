"""Per-section analysis engine interface."""

from __future__ import annotations

from typing import NamedTuple, Protocol

from pydantic import BaseModel

from app.service.schemas import AnalysisType, UsageStats


class SectionResult(NamedTuple):
    value: BaseModel
    usage: UsageStats | None
    model: str  # e.g. "gemini-3.8-flash" or "rules"
    warnings: tuple[str, ...] = ()


class AnalysisEngine(Protocol):
    name: str  # "rules" | "gemini" | "openai_compat"
    version: str  # prompt_version / ruleset_version

    async def run_section(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
    ) -> SectionResult: ...
