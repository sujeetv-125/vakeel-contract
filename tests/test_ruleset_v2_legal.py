"""Targeted legal-logic, false-positive, false-negative, and provenance tests for Ruleset v2."""

from __future__ import annotations

import pytest

from app.service.engines.rules import RulesEngine
from app.service.schemas import AnalysisType, ClauseType, RiskAssessment, Severity


@pytest.fixture
def engine() -> RulesEngine:
    return RulesEngine()


async def _risks(engine: RulesEngine, text: str, perspective: str | None = None) -> RiskAssessment:
    res = await engine.run_section(AnalysisType.RISKS, text, perspective)
    assert isinstance(res.value, RiskAssessment)
    return res.value


@pytest.mark.asyncio
async def test_singapore_gst_does_not_activate_india_pack(engine):
    text = (
        "SERVICES AGREEMENT\n\n"
        "Between Lion City Labs Pte. Ltd. (the \"Client\") and Harbor Tech Pte. Ltd. (the \"Vendor\").\n\n"
        "1. Fees\nClient shall pay SGD 10,000 plus applicable GST within 30 days.\n\n"
        "2. Non-Compete\nVendor agrees not to compete for 12 months after termination.\n\n"
        "3. Governing Law\nThis Agreement shall be governed by the laws of Singapore.\n"
    )
    assessment = await _risks(engine, text)
    rule_ids = {r.rule_id for r in assessment.risks if r.rule_id}
    assert not any(rid.startswith("in.") for rid in rule_ids)


@pytest.mark.asyncio
async def test_section_27_catches_not_to_compete_and_respects_goodwill_exception(engine):
    employee_text = (
        "CONSULTING AGREEMENT\n\n"
        "In Bengaluru, India, governed by the laws of India.\n\n"
        "1. Restraint\nConsultant agrees not to compete in any similar business for 18 months after termination.\n"
    )
    emp_res = await _risks(engine, employee_text)
    emp_ids = {r.rule_id for r in emp_res.risks}
    assert "in.risk.post_termination_non_compete" in emp_ids
    match = next(r for r in emp_res.risks if r.rule_id == "in.risk.post_termination_non_compete")
    assert match.basis == "statutory_requirement"
    assert match.authority == "Indian Contract Act, 1872 · s. 27"

    goodwill_text = (
        "BUSINESS TRANSFER AGREEMENT\n\n"
        "In Mumbai, India, governed by the laws of India.\n\n"
        "1. Non-Compete\nAs part of the sale of goodwill of the business, Seller agrees not to compete "
        "in retail bakery operations within Mumbai for 24 months after termination.\n"
    )
    gw_res = await _risks(engine, goodwill_text)
    assert "in.risk.post_termination_non_compete" not in {r.rule_id for r in gw_res.risks}


@pytest.mark.asyncio
async def test_core_2024_curated_arbitrator_panel_detected(engine):
    text = (
        "FINANCING AGREEMENT\n\n"
        "Governed by the laws of India under the Arbitration and Conciliation Act, 1996.\n\n"
        "1. Arbitration\nAny dispute shall be decided by an arbitrator selected from a panel of "
        "arbitrators maintained solely by the Lender in New Delhi.\n"
    )
    assessment = await _risks(engine, text)
    assert "in.risk.unilateral_arbitrator_appointment" in {r.rule_id for r in assessment.risks}


@pytest.mark.asyncio
async def test_duly_stamped_clause_does_not_false_positive(engine):
    compliant = (
        "LEASE AGREEMENT\n\n"
        "In Pune, India.\n\n"
        "1. Stamp Duty\nThis Agreement is duly stamped and applicable stamp duty has been paid prior to execution.\n"
    )
    res_ok = await _risks(engine, compliant)
    assert "in.risk.unstamped_execution" not in {r.rule_id for r in res_ok.risks}

    unstamped = (
        "LEAVE AND LICENSE AGREEMENT\n\n"
        "In Pune, India.\n\n"
        "1. Stamp Duty\nThis document is executed on unstamped plain paper initially.\n"
    )
    res_bad = await _risks(engine, unstamped)
    assert "in.risk.unstamped_execution" in {r.rule_id for r in res_bad.risks}


@pytest.mark.asyncio
async def test_section_28_bank_guarantee_exception_suppressed(engine):
    text = (
        "BANK GUARANTEE\n\n"
        "In Mumbai, India, governed by the laws of India.\n\n"
        "1. Claim Period\nAny claim under this bank guarantee must be brought within 6 months or shall be barred.\n"
    )
    assessment = await _risks(engine, text)
    assert "in.risk.restraint_of_legal_proceedings" not in {r.rule_id for r in assessment.risks}


@pytest.mark.asyncio
async def test_dpdp_breach_notification_triggers_only_when_personal_data_present(engine):
    with_kyc = (
        "DISTRIBUTION AGREEMENT\n\n"
        "In Kolkata, India.\n\n"
        "1. Confidentiality\nDistributor shall maintain confidentiality over customer KYC data.\n"
    )
    res_kyc = await _risks(engine, with_kyc)
    assert "in.missing.dpdp_breach_notification" in {r.rule_id for r in res_kyc.risks}

    with_breach_clause = with_kyc + (
        "\n2. Incident Response\nProcessor shall notify Controller of any personal data breach without delay and within 48 hours.\n"
    )
    res_covered = await _risks(engine, with_breach_clause)
    assert "in.missing.dpdp_breach_notification" not in {r.rule_id for r in res_covered.risks}

    no_personal_data = (
        "HARDWARE SUPPLY AGREEMENT\n\n"
        "In Pune, India.\n\n"
        "1. Delivery\nSupplier shall deliver steel brackets within 30 days.\n"
    )
    res_none = await _risks(engine, no_personal_data)
    assert "in.missing.dpdp_breach_notification" not in {r.rule_id for r in res_none.risks}


@pytest.mark.asyncio
async def test_missing_liability_cap_fires_when_only_indemnity_present_and_skips_employment(engine):
    indemnity_only = (
        "SOFTWARE SERVICES AGREEMENT\n\n"
        "Between Acme Corp (the \"Client\") and Beta LLP (the \"Vendor\").\n\n"
        "1. Indemnification\nVendor shall indemnify and hold harmless Client from any and all claims.\n"
    )
    res_ind = await _risks(engine, indemnity_only)
    assert "missing.liability_cap" in {r.rule_id for r in res_ind.risks}

    employment = (
        "EMPLOYMENT AGREEMENT\n\n"
        "Between Acme Corp (the \"Company\") and Riya Sen (the \"Employee\").\n\n"
        "1. Salary\nCompany shall pay Employee INR 15,00,000 per annum.\n"
    )
    res_emp = await _risks(engine, employment)
    assert "missing.liability_cap" not in {r.rule_id for r in res_emp.risks}


@pytest.mark.asyncio
async def test_mutual_and_carveout_negative_guards(engine):
    balanced = (
        "MASTER SERVICES AGREEMENT\n\n"
        "1. Termination\nEither party may terminate this Agreement at any time upon 30 days prior written notice without cause or liability.\n\n"
        "2. Indemnification\nEach party shall indemnify and hold harmless the other party from any and all claims caused by its gross negligence.\n\n"
        "3. IP\nExcept for Vendor's pre-existing background IP, Vendor assigns all right, title, and interest in deliverables to Client.\n\n"
        "4. Confidentiality\nEach party shall protect Confidential Information for 3 years, except trade secrets which survive in perpetuity.\n\n"
        "5. Liability\nNeither party's aggregate liability shall exceed fees paid in the prior 12 months.\n\n"
        "6. Governing Law\nThis Agreement shall be governed by the laws of England and Wales.\n"
    )
    clauses_res = await engine.run_section(AnalysisType.CLAUSES, balanced, None)
    assert ClauseType.CONFIDENTIALITY in {c.clause_type for c in clauses_res.value.clauses}  # type: ignore[attr-defined]

    risk_res = await _risks(engine, balanced)
    ids = {r.rule_id for r in risk_res.risks}
    assert "risk.unilateral_termination" not in ids
    assert "risk.unilateral_indemnity" not in ids
    assert "risk.broad_ip_assignment" not in ids
    assert "risk.perpetual_confidentiality" not in ids
    assert "missing.liability_cap" not in ids
    assert risk_res.overall_risk_level is Severity.LOW


@pytest.mark.asyncio
async def test_multiple_high_risks_without_critical_stay_high_overall(engine):
    text = (
        "MASTER SERVICES AGREEMENT\n\n"
        "In Bengaluru, India.\n\n"
        "1. Termination\nClient may terminate at any time at its sole discretion without cause or notice.\n\n"
        "2. Non-Compete\nVendor agrees not to compete for 24 months after termination.\n\n"
        "3. Arbitration\nGoverned by the laws of India. Sole arbitrator appointed solely by the Client.\n"
    )
    assessment = await _risks(engine, text)
    assert all(r.severity is not Severity.CRITICAL for r in assessment.risks)
    assert assessment.overall_risk_level is Severity.HIGH
