"""Render saved contract analyses into lawyer-ready Markdown review briefs."""

from __future__ import annotations

import re

from app.models import AnalysisPublic


_SEVERITY_BADGE: dict[str, str] = {
    "critical": "CRITICAL",
    "high": "HIGH",
    "medium": "MEDIUM",
    "low": "LOW",
}

_BASIS_LABEL: dict[str, str] = {
    "statutory_requirement": "Statutory Requirement",
    "commercial_best_practice": "Commercial Best Practice",
    "heuristic_indicator": "Heuristic Risk Indicator",
}


def _md_cell(value: str) -> str:
    """Escape pipe delimiters and collapse line breaks for safe Markdown table cells."""

    collapsed = re.sub(r"\s+", " ", value).strip()
    return collapsed.replace("|", "\\|")


def render_markdown_report(
    analysis: AnalysisPublic,
    *,
    filename: str | None = None,
) -> str:
    """Render an ``AnalysisPublic`` snapshot as a structured Markdown legal review brief."""

    title_target = _md_cell(filename) if filename else analysis.contract_id
    lines: list[str] = [
        f"# Contract Review Brief: {title_target}",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **Contract ID** | `{analysis.contract_id}` |",
    ]
    if filename:
        lines.append(f"| **Source File** | `{_md_cell(filename)}` |")
    lines.append(f"| **Status** | `{analysis.status.value if analysis.status else 'unknown'}` |")
    lines.append(
        f"| **Engine / Model** | `{_md_cell(analysis.engine or 'unknown')}` / `{_md_cell(analysis.model or 'unknown')}` |"
    )
    if analysis.perspective:
        lines.append(f"| **Risk Perspective** | {_md_cell(analysis.perspective)} |")
    if analysis.analyzed_at:
        lines.append(f"| **Analyzed At (UTC)** | `{analysis.analyzed_at.isoformat()}` |")
    if analysis.duration_seconds is not None:
        lines.append(f"| **Duration** | {analysis.duration_seconds:.2f}s |")
    if analysis.usage and analysis.usage.total_tokens:
        lines.append(
            f"| **Token Usage** | {analysis.usage.total_tokens:,} "
            f"(prompt: {analysis.usage.prompt_tokens:,}, output: {analysis.usage.output_tokens:,}) |"
        )
    lines.append("")

    if analysis.warnings:
        lines.append("## Verification & Engine Warnings")
        lines.append("")
        for warning in analysis.warnings:
            lines.append(f"- {warning}")
        lines.append("")

    if analysis.general is not None:
        gen = analysis.general
        lines.append("## 1. Executive Overview")
        lines.append("")
        if gen.contract_type:
            lines.append(f"- **Agreement Type:** {gen.contract_type}")
        if gen.effective_date:
            lines.append(f"- **Effective Date:** {gen.effective_date}")
        if gen.parties:
            parties_fmt = ", ".join(
                f"{p.name} ({p.role})" if p.role else p.name for p in gen.parties
            )
            lines.append(f"- **Parties:** {parties_fmt}")
        lines.append("")
        lines.append(gen.plain_language_summary)
        lines.append("")

        if gen.key_terms:
            lines.append("### Key Commercial Terms")
            lines.append("")
            lines.append("| Term | Details | Clause Ref |")
            lines.append("| :--- | :--- | :--- |")
            for kt in gen.key_terms:
                ref = f"`{_md_cell(kt.clause_reference)}`" if kt.clause_reference else "—"
                lines.append(f"| {_md_cell(kt.term)} | {_md_cell(kt.details)} | {ref} |")
            lines.append("")

    if analysis.risks is not None:
        risk_block = analysis.risks
        lines.append("## 2. Risk Assessment")
        lines.append("")
        lines.append(
            f"**Overall Risk Level:** `{_SEVERITY_BADGE.get(risk_block.overall_risk_level.value, risk_block.overall_risk_level.value.upper())}`"
        )
        lines.append("")
        lines.append(risk_block.overall_rationale)
        lines.append("")

        if risk_block.risks:
            for idx, risk in enumerate(risk_block.risks, start=1):
                badge = _SEVERITY_BADGE.get(
                    risk.severity.value, risk.severity.value.upper()
                )
                ref = f"Clause `{risk.clause_number}`" if risk.clause_number else "Missing Protection"
                rule_tag = f" · Rule `{risk.rule_id}`" if risk.rule_id else ""
                lines.append(f"### 2.{idx} [{badge}] {risk.description}")
                lines.append(
                    f"- **Category & Location:** `{risk.category.value}` · {ref}{rule_tag}"
                )
                if risk.basis or risk.authority:
                    basis_txt = _BASIS_LABEL.get(risk.basis or "", risk.basis or "")
                    authority_txt = f" ({risk.authority})" if risk.authority else ""
                    lines.append(f"- **Basis:** {basis_txt}{authority_txt}")
                lines.append(f"- **Why It Matters:** {risk.explanation}")
                lines.append(f"- **Recommended Mitigation:** {risk.mitigation}")
                lines.append("")

    if analysis.clauses is not None:
        clause_block = analysis.clauses
        lines.append("## 3. Extracted Clauses & Evidence")
        lines.append("")
        if clause_block.missing_clause_types:
            missing_str = ", ".join(f"`{ct.value}`" for ct in clause_block.missing_clause_types)
            lines.append(f"**Missing Standard Clauses:** {missing_str}")
            lines.append("")

        if clause_block.clauses:
            for clause in clause_block.clauses:
                loc_parts: list[str] = []
                if clause.clause_number:
                    loc_parts.append(f"Clause `{clause.clause_number}`")
                if clause.page is not None:
                    loc_parts.append(f"Page {clause.page}")
                if clause.char_start is not None and clause.char_end is not None:
                    loc_parts.append(f"chars {clause.char_start}–{clause.char_end}")
                if clause.rule_id:
                    loc_parts.append(f"rule `{clause.rule_id}`")
                loc_suffix = f" ({', '.join(loc_parts)})" if loc_parts else ""
                lines.append(f"### `{clause.clause_type.value}`{loc_suffix}")
                lines.append(clause.description)
                lines.append("")
                for quote_line in clause.clause_text.splitlines():
                    lines.append(f"> {quote_line}")
                lines.append("")

    if analysis.summary is not None:
        summ = analysis.summary
        lines.append("## 4. Plain-Language Summary & Obligations")
        lines.append("")
        lines.append(summ.overview)
        lines.append("")
        if summ.obligations:
            for group in summ.obligations:
                lines.append(f"**{group.party} Obligations:**")
                for duty in group.obligations:
                    lines.append(f"- {duty}")
                lines.append("")

        clause_notes = [
            ("Duration & Termination", summ.duration_and_termination),
            ("Payment Terms", summ.payment_terms),
            ("Confidentiality", summ.confidentiality),
            ("Governing Law & Jurisdiction", summ.governing_law_jurisdiction),
            ("Signatures & Execution", summ.signatures_and_execution),
        ]
        present_notes = [(label, val) for label, val in clause_notes if val]
        if present_notes:
            for label, val in present_notes:
                lines.append(f"- **{label}:** {val}")
            lines.append("")

    lines.extend(
        [
            "---",
            "*Generated by Vakeel Contract API for informational review alongside qualified legal counsel; does not constitute formal legal advice or guarantee complete legal coverage.*",
            "",
        ]
    )
    return "\n".join(lines)
