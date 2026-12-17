"""YAML rule-pack loader with bounded-regex safety validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator
import yaml

from app.service.schemas import ClauseType, RiskBasis, RiskCategory, Severity


DEFAULT_RULES_DIR = Path(__file__).resolve().parents[3] / "rules"

# Disallow bare unbounded dot-wildcards and obvious nested quantifiers to avoid
# catastrophic backtracking on untrusted input.
_UNBOUNDED_DOT_RE = re.compile(r"(?<!\\)\.[*+]")
_NESTED_QUANTIFIER_RE = re.compile(r"\([^()]*[*+][^()]*\)[*+{]")
_MAX_PATTERN_LENGTH = 300


class RuleLoadError(ValueError):
    """Raised when a YAML rule pack is malformed or contains unsafe regexes."""


def _compile_bounded_pattern(pattern: str, *, context: str) -> re.Pattern[str]:
    if not pattern or len(pattern) > _MAX_PATTERN_LENGTH:
        raise RuleLoadError(
            f"{context}: pattern length must be between 1 and {_MAX_PATTERN_LENGTH} chars."
        )
    if _UNBOUNDED_DOT_RE.search(pattern):
        raise RuleLoadError(
            f"{context}: unbounded wildcard (.* or .+) is forbidden; use bounded classes like [^.\\n]{{0,80}}."
        )
    if _NESTED_QUANTIFIER_RE.search(pattern):
        raise RuleLoadError(
            f"{context}: nested quantifier detected in pattern '{pattern}'."
        )
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise RuleLoadError(f"{context}: invalid regex '{pattern}': {exc}") from exc


class RuleSpec(BaseModel):
    """Schema for one rule inside rules/*.yaml."""

    id: str = Field(min_length=1)
    kind: Literal["clause", "risk", "missing"]
    any_of: list[str] = Field(default_factory=list)
    none_of: list[str] = Field(default_factory=list)
    applies_if: list[str] = Field(default_factory=list)
    exclude_contract_types: list[str] = Field(default_factory=list)
    description: str = Field(min_length=1)

    # Clause fields
    clause_type: Optional[ClauseType] = None

    # Risk & missing fields
    category: Optional[RiskCategory] = None
    severity: Optional[Severity] = None
    basis: Optional[RiskBasis] = None
    authority: Optional[str] = None
    explanation: Optional[str] = None
    mitigation: Optional[str] = None
    affects: list[str] = Field(default_factory=list)
    requires_clause_type: Optional[ClauseType] = None

    @model_validator(mode="after")
    def _validate_kind_fields(self) -> RuleSpec:
        if self.kind == "clause":
            if self.clause_type is None:
                raise ValueError(f"Rule '{self.id}': kind=clause requires clause_type.")
            if not self.any_of:
                raise ValueError(f"Rule '{self.id}': kind=clause requires any_of patterns.")
        elif self.kind == "risk":
            if self.category is None or self.severity is None:
                raise ValueError(f"Rule '{self.id}': kind=risk requires category and severity.")
            if not self.any_of:
                raise ValueError(f"Rule '{self.id}': kind=risk requires any_of patterns.")
        elif self.kind == "missing":
            if self.category is None or self.severity is None:
                raise ValueError(f"Rule '{self.id}': kind=missing requires category and severity.")
            if self.requires_clause_type is None and not self.any_of:
                raise ValueError(
                    f"Rule '{self.id}': kind=missing requires requires_clause_type or any_of."
                )
        return self


class RulePackSpec(BaseModel):
    pack: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str = ""
    activate_if: list[str] = Field(default_factory=list)
    rules: list[RuleSpec] = Field(default_factory=list)


@dataclass(frozen=True)
class CompiledRule:
    spec: RuleSpec
    patterns: tuple[re.Pattern[str], ...]
    none_of_patterns: tuple[re.Pattern[str], ...] = ()
    applies_if_patterns: tuple[re.Pattern[str], ...] = ()

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def kind(self) -> Literal["clause", "risk", "missing"]:
        return self.spec.kind


@dataclass(frozen=True)
class CompiledRulePack:
    pack: str
    version: str
    activate_if: tuple[re.Pattern[str], ...]
    rules: tuple[CompiledRule, ...]

    def applies_to(self, text: str) -> bool:
        if not self.activate_if:
            return True
        return any(pattern.search(text) is not None for pattern in self.activate_if)


@dataclass(frozen=True)
class CompiledRuleSet:
    packs: tuple[CompiledRulePack, ...]
    version: str

    def active_rules(self, text: str) -> list[CompiledRule]:
        selected: list[CompiledRule] = []
        for pack in self.packs:
            if pack.applies_to(text):
                selected.extend(pack.rules)
        return selected


def load_rule_set(rules_dir: Path | str = DEFAULT_RULES_DIR) -> CompiledRuleSet:
    """Load, validate, and compile every ``*.yaml`` rule pack in ``rules_dir``."""

    directory = Path(rules_dir)
    if not directory.exists() or not directory.is_dir():
        raise RuleLoadError(f"Rules directory does not exist: {directory}")

    yaml_files = sorted(directory.glob("*.yaml"))
    if not yaml_files:
        raise RuleLoadError(f"No *.yaml rule packs found in {directory}")

    packs: list[CompiledRulePack] = []
    seen_ids: set[str] = set()

    for path in yaml_files:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise RuleLoadError(f"{path.name}: top-level YAML value must be a mapping.")
        pack_spec = RulePackSpec.model_validate(raw)

        activate_patterns = tuple(
            _compile_bounded_pattern(p, context=f"{path.name}:activate_if")
            for p in pack_spec.activate_if
        )

        compiled_rules: list[CompiledRule] = []
        for rule_spec in pack_spec.rules:
            if rule_spec.id in seen_ids:
                raise RuleLoadError(f"Duplicate rule id '{rule_spec.id}' in {path.name}.")
            seen_ids.add(rule_spec.id)
            patterns = tuple(
                _compile_bounded_pattern(p, context=f"{path.name}:{rule_spec.id}:any_of")
                for p in rule_spec.any_of
            )
            none_of_patterns = tuple(
                _compile_bounded_pattern(p, context=f"{path.name}:{rule_spec.id}:none_of")
                for p in rule_spec.none_of
            )
            applies_if_patterns = tuple(
                _compile_bounded_pattern(p, context=f"{path.name}:{rule_spec.id}:applies_if")
                for p in rule_spec.applies_if
            )
            compiled_rules.append(
                CompiledRule(
                    spec=rule_spec,
                    patterns=patterns,
                    none_of_patterns=none_of_patterns,
                    applies_if_patterns=applies_if_patterns,
                )
            )

        packs.append(
            CompiledRulePack(
                pack=pack_spec.pack,
                version=pack_spec.version,
                activate_if=activate_patterns,
                rules=tuple(compiled_rules),
            )
        )

    version = "+".join(f"{pack.pack}:{pack.version}" for pack in packs)
    return CompiledRuleSet(packs=tuple(packs), version=version)
