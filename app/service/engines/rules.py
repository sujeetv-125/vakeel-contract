"""Deterministic YAML-backed rules engine for contract analysis."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re
import threading

from pydantic import BaseModel

from app.service.engines.base import SectionResult
from app.service.engines.rule_loader import (
    DEFAULT_RULES_DIR,
    CompiledRule,
    CompiledRuleSet,
    load_rule_set,
)
from app.service.engines.segmenter import ContractSegment, segment_contract
from app.service.schemas import (
    AnalysisType,
    ClauseExtraction,
    ClauseType,
    ContractSummary,
    ExtractedClause,
    GeneralAnalysis,
    ImportantClause,
    KeyTerm,
    Party,
    PartyObligations,
    Risk,
    RiskAssessment,
    RiskCategory,
    RiskNote,
    Severity,
)


RULES_ENGINE_WARNING = (
    "Keyword-based analysis: no language understanding; verify against the source."
)

_SEVERITY_ORDER: dict[Severity, int] = {
    Severity.CRITICAL: 4,
    Severity.HIGH: 3,
    Severity.MEDIUM: 2,
    Severity.LOW: 1,
}

_SEVERITY_UPGRADE: dict[Severity, Severity] = {
    Severity.LOW: Severity.MEDIUM,
    Severity.MEDIUM: Severity.HIGH,
    Severity.HIGH: Severity.HIGH,
    Severity.CRITICAL: Severity.CRITICAL,
}

_SINGLE_NEWLINE_RE = re.compile(r"(?<!\n)\n(?!\n)")

# Bounded patterns for metadata extraction (no unbounded .* / .+)
_CONTRACT_TYPE_SCORES: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "Non-Disclosure Agreement",
        (
            re.compile(r"\bnon-?disclosure\s+agreement\b", re.IGNORECASE),
            re.compile(r"\bconfidentiality\s+agreement\b", re.IGNORECASE),
            re.compile(r"\bdisclosing\s+party\b", re.IGNORECASE),
            re.compile(r"\breceiving\s+party\b", re.IGNORECASE),
        ),
    ),
    (
        "Master Services Agreement",
        (
            re.compile(r"\bmaster\s+services?\s+agreement\b", re.IGNORECASE),
            re.compile(r"\bstatement\s+of\s+work\b|\bSOW\b"),
            re.compile(r"\b(?:client|customer)\b", re.IGNORECASE),
            re.compile(r"\b(?:vendor|service\s+provider)\b", re.IGNORECASE),
        ),
    ),
    (
        "Employment Agreement",
        (
            re.compile(r"\bemployment\s+agreement\b", re.IGNORECASE),
            re.compile(r"\bappointment\s+letter\b", re.IGNORECASE),
            re.compile(r"\b(?:salary|probation\s+period|severance)\b", re.IGNORECASE),
        ),
    ),
    (
        "Software License / SaaS Agreement",
        (
            re.compile(r"\b(?:software\s+license|saas|subscription)\s+agreement\b", re.IGNORECASE),
            re.compile(r"\blicensor\b", re.IGNORECASE),
            re.compile(r"\blicensee\b", re.IGNORECASE),
            re.compile(r"\buptime|service\s+level\b", re.IGNORECASE),
        ),
    ),
    (
        "Lease / Rental Agreement",
        (
            re.compile(r"\b(?:lease|rental|leave\s+and\s+license)\s+agreement\b", re.IGNORECASE),
            re.compile(r"\b(?:landlord|lessor)\b", re.IGNORECASE),
            re.compile(r"\b(?:tenant|lessee)\b", re.IGNORECASE),
            re.compile(r"\bsecurity\s+deposit\b", re.IGNORECASE),
        ),
    ),
    (
        "Consulting / Services Agreement",
        (
            re.compile(r"\b(?:consulting|consultancy|services?)\s+agreement\b", re.IGNORECASE),
            re.compile(r"\b(?:consultant|contractor|vendor)\b", re.IGNORECASE),
            re.compile(r"\bdeliverables?\b", re.IGNORECASE),
        ),
    ),
)

_KNOWN_PARTY_ROLES: frozenset[str] = frozenset(
    {
        "agent",
        "buyer",
        "client",
        "company",
        "consultant",
        "contractor",
        "controller",
        "customer",
        "disclosing party",
        "distributor",
        "employee",
        "employer",
        "first party",
        "landlord",
        "lessee",
        "lessor",
        "licensee",
        "licensor",
        "partner",
        "principal",
        "processor",
        "provider",
        "purchaser",
        "receiving party",
        "second party",
        "seller",
        "service provider",
        "supplier",
        "tenant",
        "vendor",
    }
)

_BETWEEN_PARTIES_RE = re.compile(
    r"\bbetween\s+(?P<first>[A-Z][A-Za-z0-9&.,'()\- ]{1,80}?)"
    r"(?:\s*\([^)]{0,60}\))?\s+and\s+"
    r"(?P<second>[A-Z][A-Za-z0-9&.,'()\- ]{1,80}?)"
    r"(?:\s*\([^)]{0,60}\))?(?=[,.;\n]|\s+(?:effective|dated|for|whereby|on)\b)",
)

_ROLE_PARENS_RE = re.compile(
    r"\((?:hereinafter\s+referred\s+to\s+as\s+)?(?:the\s+)?[\"'\u201c](?P<role>[A-Za-z ]{2,30})[\"'\u201d]\)",
    re.IGNORECASE,
)

_PARTY_BOUNDARY_RE = re.compile(
    r"(?:\bby\s+and\s+between\s*:?\s*|\bbetween\s*:?\s*|\bamong\s*:?\s*|\)\s*,?\s*and\s+|;\s*and\s+|[\n;:])",
    re.IGNORECASE,
)

_PARTY_DESCRIPTOR_RE = re.compile(
    r",\s*(?:"
    r"(?:a|an)\s+(?:company|corporation|limited\s+liability|partnership|firm|entity|individual|indian|private|public|delaware|body\s+corporate)"
    r"|having\s+its\b"
    r"|with\s+(?:its|principal|registered)\b"
    r"|incorporated\s+under\b"
    r"|registered\s+(?:under|at|office)\b"
    r"|residing\s+at\b"
    r"|located\s+at\b"
    r"|carrying\s+on\b"
    r")\b",
    re.IGNORECASE,
)

_EFFECTIVE_DATE_RE = re.compile(
    r"\b(?:effective(?:\s+as\s+of|\s+date)?|dated(?:\s+as\s+of)?|entered\s+into\s+on|made\s+on)\s+"
    r"(?:this\s+)?"
    r"(?P<date>"
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?),?\s+\d{4})"
    r"|(?:(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4})"
    r"|(?:\d{4}-\d{2}-\d{2})"
    r"|(?:\d{1,2}/\d{1,2}/\d{4})"
    r")",
    re.IGNORECASE,
)

_TERM_RE = re.compile(
    r"\b(?:initial\s+term|term\s+of\s+this\s+agreement|valid\s+for|period\s+of)\b[^.\n]{0,60}?"
    r"(?P<value>\d{1,3}\s*(?:\([^)]{1,20}\)\s*)?(?:years?|months?|days?))",
    re.IGNORECASE,
)

_NOTICE_RE = re.compile(
    r"\b(?P<value>\d{1,3}\s*(?:\([^)]{1,20}\)\s*)?(?:business\s+|calendar\s+)?(?:days?|months?))"
    r"\s+(?:prior\s+)?(?:written\s+)?notice\b",
    re.IGNORECASE,
)

_AMOUNT_RE = re.compile(
    r"(?P<value>(?:INR|USD|EUR|GBP|Rs\.?|₹|\$|€|£)\s*\d[\d,]*(?:\.\d{1,2})?(?:\s*(?:lakh|lakhs|crore|crores|thousand|million))?)",
    re.IGNORECASE,
)

_OBLIGATION_RE = re.compile(
    r"\b(?P<party>(?:the\s+)?(?:Client|Customer|Vendor|Supplier|Consultant|Contractor|Company|Employee|Licensor|Licensee|Landlord|Tenant|Disclosing\s+Party|Receiving\s+Party))"
    r"\s+(?:shall|agrees\s+to|must)\s+(?P<duty>[^.\n]{10,160}\.)",
)

_SIGNATURE_RE = re.compile(
    r"\b(?:in\s+witness\s+whereof|authorized\s+signator(?:y|ies)|signed\s+by|executed\s+by|signature\s*:)\b",
    re.IGNORECASE,
)

_BLANK_SIGNATURE_RE = re.compile(r"(?:_{5,}|\[signature\]|\[date\])", re.IGNORECASE)

_PERSPECTIVE_STOPWORDS = {"the", "a", "an", "party", "for", "of", "on", "behalf"}


@dataclass(frozen=True)
class ClauseHit:
    rule: CompiledRule
    segment: ContractSegment
    start: int
    end: int
    excerpt: str


@dataclass(frozen=True)
class RiskHit:
    rule: CompiledRule
    segment: ContractSegment | None
    start: int | None
    end: int | None
    severity: Severity
    explanation: str


@dataclass(frozen=True)
class _AnalysisBundle:
    contract_type: str
    segments: list[ContractSegment]
    clause_hits: list[ClauseHit]
    risk_hits: list[RiskHit]
    found_clause_types: set[ClauseType]
    active_packs: tuple[str, ...]


def _flatten_line_wraps(text: str) -> str:
    """Replace visual single-newline PDF wraps with spaces (1:1 character-index preserving)."""

    return _SINGLE_NEWLINE_RE.sub(" ", text)


def _excerpt_for_segment(
    segment: ContractSegment,
    match_start_rel: int,
    match_end_rel: int,
    max_len: int = 800,
) -> str:
    """Return a verbatim substring of segment.text containing the match."""

    text = segment.text
    if len(text) <= max_len:
        return text.strip()

    half = max_len // 2
    center = (match_start_rel + match_end_rel) // 2
    win_start = max(0, center - half)
    win_end = min(len(text), win_start + max_len)
    if win_end == len(text):
        win_start = max(0, win_end - max_len)

    if win_start > 0:
        space = text.find(" ", win_start, match_start_rel)
        if space != -1:
            win_start = space + 1
    if win_end < len(text):
        space = text.rfind(" ", match_end_rel, win_end)
        if space != -1:
            win_end = space

    return text[win_start:win_end].strip()


def _perspective_tokens(perspective: str | None) -> set[str]:
    if not perspective:
        return set()
    words = re.findall(r"[a-z]+", perspective.casefold())
    return {w for w in words if w not in _PERSPECTIVE_STOPWORDS}


def _clean_party_name(raw: str) -> str:
    desc = _PARTY_DESCRIPTOR_RE.search(raw)
    if desc is not None:
        raw = raw[: desc.start()]
    cleaned = re.sub(r"\s+", " ", raw).strip(" ,;:-")
    return cleaned[:80]


def _extract_parties(text: str) -> list[Party]:
    head = _flatten_line_wraps(text[:4_000])
    parties: list[Party] = []
    seen_names: set[str] = set()

    for match in _ROLE_PARENS_RE.finditer(head):
        role = re.sub(r"\s+", " ", match.group("role")).strip()
        if role.casefold() not in _KNOWN_PARTY_ROLES:
            continue
        window = head[max(0, match.start() - 320) : match.start()]
        boundaries = list(_PARTY_BOUNDARY_RE.finditer(window))
        candidate = window[boundaries[-1].end() :] if boundaries else window
        name = _clean_party_name(candidate)
        key = name.casefold()
        if len(name) >= 2 and name[0].isupper() and key not in seen_names:
            seen_names.add(key)
            parties.append(Party(name=name, role=role or None))
            if len(parties) >= 6:
                return parties

    if not parties:
        between = _BETWEEN_PARTIES_RE.search(head)
        if between:
            for group in ("first", "second"):
                name = _clean_party_name(between.group(group))
                key = name.casefold()
                if len(name) >= 2 and key not in seen_names:
                    seen_names.add(key)
                    parties.append(Party(name=name, role=None))

    return parties


def _detect_contract_type(text: str) -> str:
    head = _flatten_line_wraps(text[:4_000])
    best_label = "Commercial Agreement"
    best_score = 0
    for label, patterns in _CONTRACT_TYPE_SCORES:
        score = sum(1 for p in patterns if p.search(head) is not None)
        if score > best_score:
            best_score = score
            best_label = label
    return best_label


def _extract_effective_date(text: str) -> str | None:
    match = _EFFECTIVE_DATE_RE.search(_flatten_line_wraps(text[:3_000]))
    if not match:
        return None
    return re.sub(r"\s+", " ", match.group("date")).strip()


def _extract_key_terms(segments: list[ContractSegment]) -> list[KeyTerm]:
    terms: list[KeyTerm] = []
    seen: set[tuple[str, str]] = set()

    for segment in segments:
        flat = _flatten_line_wraps(segment.text)
        for label, pattern in (
            ("Contract duration", _TERM_RE),
            ("Notice period", _NOTICE_RE),
            ("Payment / monetary figure", _AMOUNT_RE),
        ):
            match = pattern.search(flat)
            if not match:
                continue
            value = re.sub(r"\s+", " ", match.group("value")).strip()
            key = (label, value.casefold())
            if key in seen:
                continue
            seen.add(key)
            terms.append(
                KeyTerm(
                    term=label,
                    details=value,
                    clause_reference=segment.clause_number,
                )
            )
            if len(terms) >= 10:
                return terms

    return terms


def _extract_obligations(segments: list[ContractSegment]) -> list[PartyObligations]:
    by_party: dict[str, list[str]] = {}
    for segment in segments:
        flat = _flatten_line_wraps(segment.text)
        for match in _OBLIGATION_RE.finditer(flat):
            party = re.sub(r"^(?:the\s+)", "", match.group("party"), flags=re.IGNORECASE).strip()
            duty = re.sub(r"\s+", " ", match.group("duty")).strip()
            duties = by_party.setdefault(party, [])
            if duty not in duties and len(duties) < 4:
                duties.append(duty)
        if sum(len(v) for v in by_party.values()) >= 12:
            break

    return [
        PartyObligations(party=party, obligations=duties)
        for party, duties in by_party.items()
    ]


def _extract_signatures(text: str) -> str | None:
    tail = text[-2_500:]
    sig_match = _SIGNATURE_RE.search(tail)
    if not sig_match:
        return None
    if _BLANK_SIGNATURE_RE.search(tail[sig_match.start() :]):
        return "Execution/signature block detected, but blank signature or date placeholders remain."
    return "Execution/signature wording detected near the end of the document; verify signed copies."


def _short_snippet(text: str, max_chars: int = 240) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    cut = collapsed.rfind(" ", 0, max_chars)
    return (collapsed[: cut if cut > 80 else max_chars]).rstrip(" ,;") + "..."


class _RunScopedRulesEngine:
    """Single-run view of ``RulesEngine`` that caches ``_scan()`` across sections."""

    def __init__(self, parent: RulesEngine) -> None:
        self._parent = parent
        self.name = parent.name
        self.version = parent.version
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str | None], _AnalysisBundle] = {}

    def _get_bundle(self, text: str, perspective: str | None) -> _AnalysisBundle:
        key = (text, perspective)
        with self._lock:
            bundle = self._cache.get(key)
            if bundle is None:
                bundle = self._parent._scan(text, perspective)
                self._cache[key] = bundle
            return bundle

    def _run_section_sync(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
    ) -> SectionResult:
        bundle = self._get_bundle(text, perspective)
        return self._parent._build_section_result(kind, text, perspective, bundle)

    async def run_section(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
    ) -> SectionResult:
        return await asyncio.to_thread(self._run_section_sync, kind, text, perspective)


class RulesEngine:
    """Fast, offline, deterministic contract analysis engine driven by YAML rule packs."""

    name: str = "rules"

    def __init__(
        self,
        *,
        rule_set: CompiledRuleSet | None = None,
        rules_dir: Path | str = DEFAULT_RULES_DIR,
    ) -> None:
        self._rule_set = rule_set or load_rule_set(rules_dir)
        self.version: str = self._rule_set.version

    def for_run(self) -> _RunScopedRulesEngine:
        """Return a thread-safe run-scoped view that scans the document only once."""

        return _RunScopedRulesEngine(self)

    def _scan(self, text: str, perspective: str | None) -> _AnalysisBundle:
        contract_type = _detect_contract_type(text)
        contract_type_key = contract_type.casefold()
        segments = segment_contract(text)
        flat_segments = [(segment, _flatten_line_wraps(segment.text)) for segment in segments]
        active_packs = tuple(
            pack.pack for pack in self._rule_set.packs if pack.applies_to(text)
        )
        active_rules = self._rule_set.active_rules(text)

        clause_rules = [r for r in active_rules if r.kind == "clause"]
        risk_rules = [r for r in active_rules if r.kind == "risk"]
        missing_rules = [r for r in active_rules if r.kind == "missing"]

        clause_hits: list[ClauseHit] = []
        seen_clause_seg: set[tuple[ClauseType, int]] = set()
        found_clause_types: set[ClauseType] = set()

        for segment, flat_text in flat_segments:
            for rule in clause_rules:
                clause_type = rule.spec.clause_type
                assert clause_type is not None
                if (clause_type, segment.start) in seen_clause_seg:
                    continue
                if rule.none_of_patterns and any(
                    guard.search(flat_text) is not None for guard in rule.none_of_patterns
                ):
                    continue
                for pattern in rule.patterns:
                    match = pattern.search(flat_text)
                    if match is not None:
                        seen_clause_seg.add((clause_type, segment.start))
                        found_clause_types.add(clause_type)
                        clause_hits.append(
                            ClauseHit(
                                rule=rule,
                                segment=segment,
                                start=segment.start + match.start(),
                                end=segment.start + match.end(),
                                excerpt=_excerpt_for_segment(
                                    segment, match.start(), match.end()
                                ),
                            )
                        )
                        break

        persp_tokens = _perspective_tokens(perspective)
        persp_clean = " ".join(perspective.split()) if perspective and perspective.strip() else None

        risk_hits: list[RiskHit] = []
        seen_risk_seg: set[tuple[str, int]] = set()

        for segment, flat_text in flat_segments:
            for rule in risk_rules:
                if (rule.id, segment.start) in seen_risk_seg:
                    continue
                if rule.none_of_patterns and any(
                    guard.search(flat_text) is not None for guard in rule.none_of_patterns
                ):
                    continue
                for pattern in rule.patterns:
                    match = pattern.search(flat_text)
                    if match is not None:
                        seen_risk_seg.add((rule.id, segment.start))
                        severity = rule.spec.severity
                        assert severity is not None
                        explanation = rule.spec.explanation or rule.spec.description
                        affects = {a.casefold() for a in rule.spec.affects}
                        if persp_clean and affects and (persp_tokens & affects):
                            severity = _SEVERITY_UPGRADE[severity]
                            explanation = (
                                f"{explanation} Directly relevant to {persp_clean}."
                            )
                        risk_hits.append(
                            RiskHit(
                                rule=rule,
                                segment=segment,
                                start=segment.start + match.start(),
                                end=segment.start + match.end(),
                                severity=severity,
                                explanation=explanation,
                            )
                        )
                        break

        for rule in missing_rules:
            excluded = {ct.casefold() for ct in rule.spec.exclude_contract_types}
            if contract_type_key in excluded:
                continue

            if rule.applies_if_patterns:
                applies = any(
                    pattern.search(flat_text) is not None
                    for _, flat_text in flat_segments
                    for pattern in rule.applies_if_patterns
                )
                if not applies:
                    continue

            req_type = rule.spec.requires_clause_type
            is_missing = False
            if req_type is not None:
                is_missing = req_type not in found_clause_types
            elif rule.patterns:
                is_missing = not any(
                    pattern.search(flat_text) is not None
                    for _, flat_text in flat_segments
                    for pattern in rule.patterns
                )
            if not is_missing:
                continue

            severity = rule.spec.severity
            assert severity is not None
            explanation = rule.spec.explanation or rule.spec.description
            affects = {a.casefold() for a in rule.spec.affects}
            if persp_clean and affects and (persp_tokens & affects):
                severity = _SEVERITY_UPGRADE[severity]
                explanation = f"{explanation} Directly relevant to {persp_clean}."

            risk_hits.append(
                RiskHit(
                    rule=rule,
                    segment=None,
                    start=None,
                    end=None,
                    severity=severity,
                    explanation=explanation,
                )
            )

        risk_hits.sort(
            key=lambda hit: (
                -_SEVERITY_ORDER[hit.severity],
                hit.segment.start if hit.segment is not None else 10**9,
                hit.rule.id,
            )
        )

        return _AnalysisBundle(
            contract_type=contract_type,
            segments=segments,
            clause_hits=clause_hits,
            risk_hits=risk_hits,
            found_clause_types=found_clause_types,
            active_packs=active_packs,
        )

    def _build_clauses(self, bundle: _AnalysisBundle) -> ClauseExtraction:
        extracted = [
            ExtractedClause(
                clause_type=hit.rule.spec.clause_type,
                clause_number=hit.segment.clause_number,
                clause_text=hit.excerpt,
                description=hit.rule.spec.description,
                rule_id=hit.rule.id,
            )
            for hit in bundle.clause_hits
        ]
        missing = [ct for ct in ClauseType if ct not in bundle.found_clause_types]
        return ClauseExtraction(clauses=extracted, missing_clause_types=missing)

    def _build_risks(
        self,
        bundle: _AnalysisBundle,
        perspective: str | None,
    ) -> RiskAssessment:
        risks = [
            Risk(
                category=hit.rule.spec.category or RiskCategory.OTHER,
                severity=hit.severity,
                description=hit.rule.spec.description,
                clause_number=hit.segment.clause_number if hit.segment else None,
                explanation=hit.explanation,
                mitigation=hit.rule.spec.mitigation
                or "Review this provision with qualified legal counsel.",
                rule_id=hit.rule.id,
                basis=hit.rule.spec.basis,
                authority=hit.rule.spec.authority,
            )
            for hit in bundle.risk_hits
        ]

        score = sum(_SEVERITY_ORDER[r.severity] for r in risks)
        has_critical = any(r.severity is Severity.CRITICAL for r in risks)
        has_high = any(r.severity is Severity.HIGH for r in risks)
        has_medium = any(r.severity is Severity.MEDIUM for r in risks)

        # Reserve CRITICAL overall risk for contracts with at least one critical finding,
        # keeping deterministic severity aligned with the LLM rubric in app/service/prompt.py.
        if has_critical:
            overall = Severity.CRITICAL
        elif has_high or score >= 6:
            overall = Severity.HIGH
        elif has_medium or score >= 2:
            overall = Severity.MEDIUM
        else:
            overall = Severity.LOW

        counts = {
            sev: sum(1 for r in risks if r.severity is sev)
            for sev in (Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.LOW)
        }
        packs_label = ", ".join(bundle.active_packs) or "core"
        persp_suffix = (
            f" Assessed from perspective: {' '.join(perspective.split())}."
            if perspective and perspective.strip()
            else ""
        )
        rationale = (
            f"Rule-based screening ({packs_label}) flagged {len(risks)} issue(s): "
            f"{counts[Severity.CRITICAL]} critical, {counts[Severity.HIGH]} high, "
            f"{counts[Severity.MEDIUM]} medium, {counts[Severity.LOW]} low.{persp_suffix}"
        )
        return RiskAssessment(
            risks=risks,
            overall_risk_level=overall,
            overall_rationale=rationale,
        )

    def _build_general(self, text: str, bundle: _AnalysisBundle) -> GeneralAnalysis:
        contract_type = bundle.contract_type
        parties = _extract_parties(text)
        effective_date = _extract_effective_date(text)
        key_terms = _extract_key_terms(bundle.segments)

        important_clauses = [
            ImportantClause(
                title=hit.segment.heading
                or hit.rule.spec.clause_type.value.replace("_", " ").title(),  # type: ignore[union-attr]
                clause_reference=hit.segment.clause_number,
                what_it_does=hit.rule.spec.description,
                why_it_matters=f"Matched rule {hit.rule.id} in this section.",
            )
            for hit in bundle.clause_hits[:8]
        ]

        potential_risks = [
            RiskNote(
                concern=hit.rule.spec.description,
                explanation=hit.explanation,
                clause_reference=hit.segment.clause_number if hit.segment else None,
                rule_id=hit.rule.id,
            )
            for hit in bundle.risk_hits[:8]
        ]

        party_str = (
            " between " + " and ".join(p.name for p in parties[:2])
            if len(parties) >= 2
            else ""
        )
        date_str = f" effective {effective_date}" if effective_date else ""
        found_str = (
            ", ".join(sorted(ct.value for ct in bundle.found_clause_types))
            or "no standard clause categories"
        )
        summary_text = (
            f"Template-generated keyword summary: detected a {contract_type}{party_str}{date_str}. "
            f"Matched {len(bundle.clause_hits)} clause segment(s) covering {found_str}, and "
            f"flagged {len(bundle.risk_hits)} rule-based risk finding(s). Verify all findings against the full text."
        )

        return GeneralAnalysis(
            contract_type=contract_type,
            parties=parties,
            effective_date=effective_date,
            key_terms=key_terms,
            important_clauses=important_clauses,
            potential_risks=potential_risks,
            plain_language_summary=summary_text,
        )

    def _build_summary(self, text: str, bundle: _AnalysisBundle) -> ContractSummary:
        contract_type = bundle.contract_type
        parties = _extract_parties(text)
        effective_date = _extract_effective_date(text)
        key_terms = [
            f"{kt.term}: {kt.details}"
            + (f" (clause {kt.clause_reference})" if kt.clause_reference else "")
            for kt in _extract_key_terms(bundle.segments)
        ]

        first_by_type: dict[ClauseType, ClauseHit] = {}
        for hit in bundle.clause_hits:
            ct = hit.rule.spec.clause_type
            if ct is not None and ct not in first_by_type:
                first_by_type[ct] = hit

        def _snippet_for(ct: ClauseType) -> str | None:
            hit = first_by_type.get(ct)
            return _short_snippet(hit.excerpt) if hit is not None else None

        party_str = (
            " between " + " and ".join(p.name for p in parties[:2])
            if len(parties) >= 2
            else ""
        )
        date_str = f" dated {effective_date}" if effective_date else ""
        overview = (
            f"Rule-based overview: {contract_type}{party_str}{date_str} "
            f"({len(bundle.segments)} segmented section(s); "
            f"{len(bundle.clause_hits)} clause match(es); {len(bundle.risk_hits)} risk flag(s))."
        )

        return ContractSummary(
            overview=overview,
            key_terms=key_terms,
            obligations=_extract_obligations(bundle.segments),
            duration_and_termination=_snippet_for(ClauseType.TERMINATION),
            payment_terms=_snippet_for(ClauseType.PAYMENT),
            confidentiality=_snippet_for(ClauseType.CONFIDENTIALITY),
            governing_law_jurisdiction=_snippet_for(ClauseType.GOVERNING_LAW_JURISDICTION),
            signatures_and_execution=_extract_signatures(text),
        )

    def _build_section_result(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
        bundle: _AnalysisBundle,
    ) -> SectionResult:
        value: BaseModel
        if kind is AnalysisType.CLAUSES:
            value = self._build_clauses(bundle)
        elif kind is AnalysisType.RISKS:
            value = self._build_risks(bundle, perspective)
        elif kind is AnalysisType.GENERAL:
            value = self._build_general(text, bundle)
        elif kind is AnalysisType.SUMMARY:
            value = self._build_summary(text, bundle)
        else:  # pragma: no cover - exhaustive enum
            raise ValueError(f"Unsupported analysis type: {kind}")

        return SectionResult(
            value=value,
            usage=None,
            model="rules",
            warnings=(RULES_ENGINE_WARNING,),
        )

    def _run_section_sync(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
    ) -> SectionResult:
        bundle = self._scan(text, perspective)
        return self._build_section_result(kind, text, perspective, bundle)

    async def run_section(
        self,
        kind: AnalysisType,
        text: str,
        perspective: str | None,
    ) -> SectionResult:
        return await asyncio.to_thread(self._run_section_sync, kind, text, perspective)
