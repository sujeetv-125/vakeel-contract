"""Provider-neutral contract analysis orchestration."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone

from app.metrics import metrics_registry
from app.service.engines.base import AnalysisEngine, SectionResult
from app.service.errors import ContractAnalysisError, InvalidContractInput
from app.service.schemas import (
    AnalysisStatus,
    AnalysisType,
    ClauseExtraction,
    ContractAnalysis,
    ContractSummary,
    GeneralAnalysis,
    RiskAssessment,
    SectionMeta,
    UsageStats,
)


logger = logging.getLogger(__name__)

MIN_CONTRACT_CHARS = 50
DEFAULT_MAX_CONTRACT_CHARS = 2_000_000


def _clean_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{4,}", "\n\n\n", text).strip()


def _normalize_perspective(perspective: str | None) -> str | None:
    if not perspective:
        return None
    cleaned = " ".join(perspective.split())
    return cleaned or None


def _validate_input(
    contract_id: str,
    text_content: str,
    *,
    max_input_chars: int = DEFAULT_MAX_CONTRACT_CHARS,
) -> str:
    if not isinstance(contract_id, str) or not contract_id.strip():
        raise InvalidContractInput("contract_id must be a non-empty string.")
    if not isinstance(text_content, str):
        raise InvalidContractInput("text_content must be a string.")
    text = _clean_text(text_content)
    if len(text) < MIN_CONTRACT_CHARS:
        raise InvalidContractInput(
            f"Contract text is too short ({len(text)} characters). "
            "If this came from a PDF or scan, text extraction may have failed."
        )
    if len(text) > max_input_chars:
        raise InvalidContractInput(
            f"Contract text is too long ({len(text):,} characters; limit {max_input_chars:,}). "
            "Split the document or raise MAX_CONTRACT_CHARS."
        )
    return text


def _normalize_for_match(s: str) -> str:
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s).strip().casefold()


def _normalize_with_map(source_text: str) -> tuple[str, list[int], list[int]]:
    """Normalize ``source_text`` while preserving exact start/end character maps."""

    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    in_space = False
    started = False

    for idx, ch in enumerate(source_text):
        if ch in ("\u2018", "\u2019"):
            ch = "'"
        elif ch in ("\u201c", "\u201d"):
            ch = '"'

        if ch.isspace():
            if started and not in_space:
                chars.append(" ")
                starts.append(idx)
                ends.append(idx + 1)
                in_space = True
            continue

        started = True
        in_space = False
        for folded in ch.casefold():
            chars.append(folded)
            starts.append(idx)
            ends.append(idx + 1)

    if chars and chars[-1] == " ":
        chars.pop()
        starts.pop()
        ends.pop()

    return "".join(chars), starts, ends


def _page_for_offset(
    char_start: int | None,
    page_offsets: Sequence[dict[str, int]] | None,
) -> int | None:
    if char_start is None or not page_offsets:
        return None
    for span in page_offsets:
        start = span.get("start")
        end = span.get("end")
        page = span.get("page")
        if start is None or end is None or page is None:
            continue
        if start <= char_start < end:
            return int(page)
    for span in page_offsets:
        end = span.get("end")
        page = span.get("page")
        if end is not None and page is not None and char_start <= end:
            return int(page)
    last_page = page_offsets[-1].get("page")
    return int(last_page) if last_page is not None else None


def _locate_quote(
    clause_text: str,
    haystack: str,
    starts: list[int],
    ends: list[int],
) -> tuple[int | None, int | None, bool]:
    """Locate ``clause_text`` in normalized ``haystack``.

    Returns ``(char_start, char_end, verbatim_ok)`` where ``verbatim_ok`` is
    False only when a substantial (>= 15 chars) quoted segment is missing.
    """

    raw_segments = [
        _normalize_for_match(seg)
        for seg in re.split(r"\.\.\.|\u2026", clause_text)
    ]
    non_empty = [seg for seg in raw_segments if seg]
    if not non_empty:
        return None, None, True

    long_segments = [seg for seg in non_empty if len(seg) >= 15]
    verbatim_ok = all(seg in haystack for seg in long_segments)

    cursor = 0
    first_norm_start: int | None = None
    last_norm_end: int | None = None
    all_matched_in_order = True

    for seg in non_empty:
        found = haystack.find(seg, cursor)
        if found == -1:
            all_matched_in_order = False
            break
        if first_norm_start is None:
            first_norm_start = found
        last_norm_end = found + len(seg)
        cursor = last_norm_end

    if (
        all_matched_in_order
        and first_norm_start is not None
        and last_norm_end is not None
        and last_norm_end > first_norm_start
    ):
        return starts[first_norm_start], ends[last_norm_end - 1], verbatim_ok

    return None, None, verbatim_ok


def _verify_clause_quotes(
    clauses: ClauseExtraction,
    source_text: str,
    page_offsets: Sequence[dict[str, int]] | None = None,
) -> list[str]:
    """Attach post-hoc evidence offsets/pages and warn about paraphrased quotes."""

    haystack, starts, ends = _normalize_with_map(source_text)
    warnings: list[str] = []
    for clause in clauses.clauses:
        char_start, char_end, verbatim_ok = _locate_quote(
            clause.clause_text, haystack, starts, ends
        )
        if char_start is not None and char_end is not None:
            clause.char_start = char_start
            clause.char_end = char_end
            clause.page = _page_for_offset(char_start, page_offsets)
        if not verbatim_ok:
            where = f" (clause {clause.clause_number})" if clause.clause_number else ""
            warnings.append(
                f"{clause.clause_type.value} clause{where}: quoted text not found verbatim in the "
                "contract; it may be paraphrased. Check against the source."
            )
    return warnings


def _add_usage(total: UsageStats, part: UsageStats | None) -> None:
    if part is None:
        return
    total.prompt_tokens += part.prompt_tokens
    total.output_tokens += part.output_tokens
    total.thought_tokens += part.thought_tokens
    total.total_tokens += part.total_tokens


def _safe_error_message(exc: BaseException) -> str:
    if isinstance(exc, ContractAnalysisError):
        return str(exc)
    if isinstance(exc, asyncio.TimeoutError):
        return "The analysis request timed out."
    if isinstance(exc, ConnectionError):
        return "A network error occurred during analysis."
    return "An unexpected error occurred during analysis."


def _scoped_engine(engine: AnalysisEngine) -> AnalysisEngine:
    """Return a per-run engine view when supported, avoiding cross-request state."""

    for_run = getattr(engine, "for_run", None)
    if callable(for_run):
        return for_run()
    return engine


async def analyze_contract(
    contract_id: str,
    text_content: str,
    analysis_types: Iterable[AnalysisType | str] | None = None,
    *,
    perspective: str | None = None,
    engine: AnalysisEngine,
    fallback_engine: AnalysisEngine | None = None,
    max_input_chars: int = DEFAULT_MAX_CONTRACT_CHARS,
    page_offsets: Sequence[dict[str, int]] | None = None,
) -> ContractAnalysis:
    """Run the requested contract analysis sections through ``engine``.

    When ``fallback_engine`` is provided (e.g. ``RulesEngine`` under
    ``FALLBACK_TO_RULES=true``), any section that fails on the primary engine is
    re-run through ``fallback_engine``, recorded with the fallback engine's
    provenance in ``section_meta``, explained in ``warnings``, and the overall
    run status is marked ``partial``.
    """

    text = _validate_input(contract_id, text_content, max_input_chars=max_input_chars)
    requested = list(dict.fromkeys(AnalysisType(t) for t in (analysis_types or AnalysisType)))
    if not requested:
        raise InvalidContractInput("analysis_types must not be empty.")

    normalized_perspective = _normalize_perspective(perspective)

    validate_text = getattr(engine, "validate_text", None)
    if callable(validate_text):
        validate_text(text)

    run_engine = _scoped_engine(engine)
    run_fallback = (
        _scoped_engine(fallback_engine)
        if fallback_engine is not None and fallback_engine.name != engine.name
        else None
    )

    started = time.monotonic()
    logger.info(
        "contract=%s starting analyses=%s chars=%d engine=%s version=%s",
        contract_id,
        [t.value for t in requested],
        len(text),
        run_engine.name,
        run_engine.version,
    )

    outcomes = await asyncio.gather(
        *(run_engine.run_section(kind, text, normalized_perspective) for kind in requested),
        return_exceptions=True,
    )

    general: GeneralAnalysis | None = None
    clauses: ClauseExtraction | None = None
    risks: RiskAssessment | None = None
    summary: ContractSummary | None = None
    failures: dict[str, str] = {}
    warnings: list[str] = []
    usage = UsageStats()
    models_used: list[str] = []
    section_meta: dict[str, SectionMeta] = {}
    completed_at = datetime.now(timezone.utc)
    succeeded = 0
    fell_back = False

    for kind, outcome in zip(requested, outcomes, strict=True):
        active_engine = run_engine
        result_item: SectionResult | None = None

        if isinstance(outcome, BaseException):
            primary_err = _safe_error_message(outcome)
            logger.error(
                "contract=%s engine=%s analysis=%s failed: %s",
                contract_id,
                run_engine.name,
                kind.value,
                outcome,
            )
            if run_fallback is not None:
                try:
                    result_item = await run_fallback.run_section(
                        kind, text, normalized_perspective
                    )
                    active_engine = run_fallback
                    fell_back = True
                    warnings.append(
                        f"Section '{kind.value}' fell back to {run_fallback.name} "
                        f"because {run_engine.name} failed: {primary_err}"
                    )
                    logger.warning(
                        "contract=%s analysis=%s fell back from %s to %s",
                        contract_id,
                        kind.value,
                        run_engine.name,
                        run_fallback.name,
                    )
                except Exception as fb_exc:  # noqa: BLE001 - preserve primary failure
                    logger.error(
                        "contract=%s fallback engine=%s analysis=%s also failed: %s",
                        contract_id,
                        run_fallback.name,
                        kind.value,
                        fb_exc,
                    )
                    metrics_registry.record_analysis_section(
                        engine=run_engine.name,
                        section=kind.value,
                        status="error",
                        fallback=False,
                    )
                    failures[kind.value] = primary_err
                    continue
            else:
                metrics_registry.record_analysis_section(
                    engine=run_engine.name,
                    section=kind.value,
                    status="error",
                    fallback=False,
                )
                failures[kind.value] = primary_err
                continue
        else:
            assert isinstance(outcome, SectionResult)
            result_item = outcome

        assert result_item is not None
        did_fallback = active_engine.name != run_engine.name
        metrics_registry.record_analysis_section(
            engine=active_engine.name,
            section=kind.value,
            status="ok",
            fallback=did_fallback,
        )
        if result_item.usage is not None:
            metrics_registry.record_tokens(
                engine=active_engine.name,
                model=result_item.model,
                prompt_tokens=result_item.usage.prompt_tokens,
                output_tokens=result_item.usage.output_tokens,
                thought_tokens=result_item.usage.thought_tokens,
            )

        succeeded += 1
        models_used.append(result_item.model)
        _add_usage(usage, result_item.usage)
        if result_item.warnings:
            warnings.extend(result_item.warnings)

        section_meta[kind.value] = SectionMeta(
            engine=active_engine.name,
            model=result_item.model,
            version=active_engine.version,
            analyzed_at=completed_at,
            perspective=normalized_perspective if kind is AnalysisType.RISKS else None,
        )

        if kind is AnalysisType.GENERAL and isinstance(result_item.value, GeneralAnalysis):
            general = result_item.value
        elif kind is AnalysisType.CLAUSES and isinstance(result_item.value, ClauseExtraction):
            clauses = result_item.value
        elif kind is AnalysisType.RISKS and isinstance(result_item.value, RiskAssessment):
            risks = result_item.value
        elif kind is AnalysisType.SUMMARY and isinstance(result_item.value, ContractSummary):
            summary = result_item.value

    if succeeded == 0:
        raise ContractAnalysisError(
            f"All {len(requested)} analyses failed for contract {contract_id}.",
            failures,
        )

    if clauses is not None:
        warnings.extend(_verify_clause_quotes(clauses, text, page_offsets=page_offsets))

    unique_warnings = list(dict.fromkeys(warnings))
    status = AnalysisStatus.PARTIAL if (failures or fell_back) else AnalysisStatus.COMPLETE

    analysis = ContractAnalysis(
        contract_id=contract_id,
        engine=run_engine.name,
        engine_version=run_engine.version,
        model=", ".join(dict.fromkeys(models_used)) or run_engine.name,
        status=status,
        analyzed_at=completed_at,
        duration_seconds=round(time.monotonic() - started, 2),
        perspective=normalized_perspective,
        general=general,
        clauses=clauses,
        risks=risks,
        summary=summary,
        errors=failures,
        warnings=unique_warnings,
        usage=usage,
        prompt_version=run_engine.version,
        section_meta=section_meta,
    )
    logger.info(
        "contract=%s done engine=%s status=%s seconds=%.1f tokens=%d",
        contract_id,
        run_engine.name,
        analysis.status.value,
        analysis.duration_seconds,
        usage.total_tokens,
    )
    return analysis
