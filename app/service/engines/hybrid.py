"""Hybrid analysis engine: deterministic YAML rule screening + LLM legal verification."""

from __future__ import annotations

import inspect
import logging
import re

from pydantic import BaseModel

from app.service.engines.base import AnalysisEngine, SectionResult
from app.service.schemas import (
    AnalysisType,
    ClauseExtraction,
    ClauseType,
    RiskAssessment,
    RiskCategory,
)


logger = logging.getLogger(__name__)


def _norm_clause_num(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"^(?:section|clause|article)\s+", "", value.strip(), flags=re.IGNORECASE)
    cleaned = cleaned.strip(" .):-")
    return cleaned.casefold() or None


def _format_rule_hints(
    kind: AnalysisType,
    clauses: ClauseExtraction | None,
    risks: RiskAssessment | None,
) -> str | None:
    """Render concise deterministic screening priors tailored to ``kind``."""

    lines: list[str] = []

    if kind is AnalysisType.CLAUSES and clauses is not None:
        if clauses.clauses:
            lines.append("Candidate clauses matched by regex rules:")
            for item in clauses.clauses[:15]:
                ref = f"clause {item.clause_number}" if item.clause_number else "unnumbered"
                lines.append(
                    f"- [{item.rule_id or 'rule'}] type={item.clause_type.value} ({ref}): {item.description}"
                )
        if clauses.missing_clause_types:
            missing = ", ".join(ct.value for ct in clauses.missing_clause_types)
            lines.append(
                f"Not matched by regex (verify whether paraphrased or genuinely absent): {missing}"
            )

    elif kind is AnalysisType.RISKS and risks is not None:
        if risks.risks:
            lines.append(
                "Candidate risks flagged by deterministic rules "
                "(verify statutory exceptions such as Indian Contract Act s. 27 sale-of-goodwill "
                "or during-term covenants, s. 74 genuine pre-estimates, and Arbitration Act "
                "s. 12(5) mutual appointment before confirming):"
            )
            for risk in risks.risks[:15]:
                ref = f"clause {risk.clause_number}" if risk.clause_number else "missing protection"
                lines.append(
                    f"- [{risk.rule_id or 'rule'}] severity={risk.severity.value} "
                    f"category={risk.category.value} ({ref}): {risk.description}"
                )
        else:
            lines.append("No deterministic rule risks triggered; still inspect for nuanced risks.")

    else:
        if clauses is not None and clauses.clauses:
            found = sorted({c.clause_type.value for c in clauses.clauses})
            lines.append(f"Rule-detected clause categories: {', '.join(found)}.")
        if risks is not None and risks.risks:
            lines.append(
                f"Rule-flagged risk candidates ({len(risks.risks)}): "
                + "; ".join(
                    f"{r.rule_id or r.category.value} ({r.severity.value})"
                    for r in risks.risks[:8]
                )
                + "."
            )

    return "\n".join(lines) if lines else None


def _correlate_clause_rule_ids(
    llm_clauses: ClauseExtraction,
    rule_clauses: ClauseExtraction | None,
) -> None:
    """Attach deterministic ``rule_id`` provenance to LLM-confirmed clauses without re-adding drops."""

    if rule_clauses is None or not rule_clauses.clauses:
        return

    by_type_and_num: dict[tuple[ClauseType, str], str] = {}
    by_type_unique: dict[ClauseType, str | None] = {}

    for hit in rule_clauses.clauses:
        if not hit.rule_id:
            continue
        norm_num = _norm_clause_num(hit.clause_number)
        if norm_num:
            by_type_and_num.setdefault((hit.clause_type, norm_num), hit.rule_id)
        if hit.clause_type not in by_type_unique:
            by_type_unique[hit.clause_type] = hit.rule_id
        elif by_type_unique[hit.clause_type] != hit.rule_id:
            by_type_unique[hit.clause_type] = None  # ambiguous across multiple rule IDs

    for clause in llm_clauses.clauses:
        if clause.rule_id is not None:
            continue
        norm_num = _norm_clause_num(clause.clause_number)
        if norm_num and (clause.clause_type, norm_num) in by_type_and_num:
            clause.rule_id = by_type_and_num[(clause.clause_type, norm_num)]
        elif norm_num is None and by_type_unique.get(clause.clause_type):
            clause.rule_id = by_type_unique[clause.clause_type]


def _correlate_risk_rule_ids(
    llm_risks: RiskAssessment,
    rule_risks: RiskAssessment | None,
) -> None:
    """Attach deterministic ``rule_id`` provenance to LLM-confirmed risks when unambiguous."""

    if rule_risks is None or not rule_risks.risks:
        return

    by_cat_and_num: dict[tuple[RiskCategory, str | None], list[str]] = {}
    for hit in rule_risks.risks:
        if not hit.rule_id:
            continue
        key = (hit.category, _norm_clause_num(hit.clause_number))
        by_cat_and_num.setdefault(key, []).append(hit.rule_id)

    for risk in llm_risks.risks:
        if risk.rule_id is not None:
            continue
        key = (risk.category, _norm_clause_num(risk.clause_number))
        candidates = by_cat_and_num.get(key) or []
        unique = list(dict.fromkeys(candidates))
        if len(unique) == 1:
            risk.rule_id = unique[0]


def _accepts_rule_hints(engine: AnalysisEngine) -> bool:
    try:
        sig = inspect.signature(engine.run_section)
    except (TypeError, ValueError):
        return False
    return "rule_hints" in sig.parameters or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


class HybridEngine:
    """Combines offline YAML rule screening with LLM contextual verification."""

    name: str = "hybrid"

    def __init__(
        self,
        *,
        rules_engine: AnalysisEngine,
        llm_engine: AnalysisEngine,
    ) -> None:
        self._rules = rules_engine
        self._llm = llm_engine
        self.version: str = f"{rules_engine.version}+{llm_engine.version}"

    def with_api_key(self, api_key: str | None) -> HybridEngine:
        """Delegate per-request API keys to the underlying LLM engine."""

        if not api_key or not api_key.strip():
            return self
        with_key = getattr(self._llm, "with_api_key", None)
        if callable(with_key):
            return HybridEngine(
                rules_engine=self._rules,
                llm_engine=with_key(api_key),
            )
        return self

    def validate_text(self, text: str) -> None:
        validate = getattr(self._llm, "validate_text", None)
        if callable(validate):
            validate(text)

    def for_run(self) -> HybridEngine:
        """Scope the deterministic pre-scanner to a single run so regex scanning happens once."""

        rules_for_run = getattr(self._rules, "for_run", None)
        llm_for_run = getattr(self._llm, "for_run", None)
        return HybridEngine(
            rules_engine=rules_for_run() if callable(rules_for_run) else self._rules,
            llm_engine=llm_for_run() if callable(llm_for_run) else self._llm,
        )

    async def _screen_with_rules(
        self,
        text: str,
        perspective: str | None,
    ) -> tuple[ClauseExtraction | None, RiskAssessment | None]:
        clause_res = await self._rules.run_section(AnalysisType.CLAUSES, text, perspective)
        risk_res = await self._rules.run_section(AnalysisType.RISKS, text, perspective)
        clauses = clause_res.value if isinstance(clause_res.value, ClauseExtraction) else None
        risks = risk_res.value if isinstance(risk_res.value, RiskAssessment) else None
        return clauses, risks

    async def run_section(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
    ) -> SectionResult:
        rule_clauses: ClauseExtraction | None = None
        rule_risks: RiskAssessment | None = None
        try:
            rule_clauses, rule_risks = await self._screen_with_rules(text, perspective)
        except Exception:  # noqa: BLE001 - screening is advisory; never block LLM run
            logger.exception("engine=hybrid rule pre-screening failed; continuing with LLM only")

        hints = _format_rule_hints(kind, rule_clauses, rule_risks)

        if _accepts_rule_hints(self._llm):
            llm_result: SectionResult = await self._llm.run_section(  # type: ignore[call-arg]
                kind,
                text,
                perspective,
                rule_hints=hints,
            )
        else:
            llm_result = await self._llm.run_section(kind, text, perspective)

        value: BaseModel = llm_result.value
        if kind is AnalysisType.CLAUSES and isinstance(value, ClauseExtraction):
            _correlate_clause_rule_ids(value, rule_clauses)
        elif kind is AnalysisType.RISKS and isinstance(value, RiskAssessment):
            _correlate_risk_rule_ids(value, rule_risks)

        return SectionResult(
            value=value,
            usage=llm_result.usage,
            model=llm_result.model,
            warnings=llm_result.warnings,
        )
