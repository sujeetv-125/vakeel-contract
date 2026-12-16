"""Evaluate clause extraction, risk detection, grounding, and latency across engines.

Examples:
    python -m scripts.evaluate --engines rules
    python -m scripts.evaluate --engines rules --dataset eval/benchmark.json
    python -m scripts.evaluate --engines rules gemini hybrid --dataset eval/benchmark.json
    python -m scripts.evaluate --engines rules --json
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any

from app.config import Settings
from app.service.engines.base import AnalysisEngine
from app.service.engines.registry import EngineRegistry
from app.service.errors import ContractAnalysisError
from app.service.orchestrator import analyze_contract
from app.service.schemas import AnalysisType, ClauseType


DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "eval" / "cuad_sample.json"
BENCHMARK_DATASET = Path(__file__).resolve().parents[1] / "eval" / "benchmark.json"


@dataclass(frozen=True)
class ClauseMetrics:
    tp: int
    fp: int
    fn: int

    @property
    def precision(self) -> float:
        denom = self.tp + self.fp
        return self.tp / denom if denom else 1.0

    @property
    def recall(self) -> float:
        denom = self.tp + self.fn
        return self.tp / denom if denom else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return (2 * p * r / (p + r)) if (p + r) else 0.0


@dataclass(frozen=True)
class EngineEvaluation:
    engine: str
    version: str
    contracts_evaluated: int
    per_clause: dict[ClauseType, ClauseMetrics]
    micro: ClauseMetrics
    macro_f1: float
    errors: list[str]
    risk_metrics: ClauseMetrics | None = None
    adversarial_passed: int = 0
    adversarial_total: int = 0
    verified_quotes: int = 0
    total_quotes: int = 0
    avg_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    total_tokens: int = 0

    @property
    def quote_grounding_rate(self) -> float:
        if self.total_quotes == 0:
            return 1.0
        return self.verified_quotes / self.total_quotes

    @property
    def adversarial_pass_rate(self) -> float | None:
        if self.adversarial_total == 0:
            return None
        return self.adversarial_passed / self.adversarial_total


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def compute_metrics(
    predictions: list[tuple[set[ClauseType], set[ClauseType]]],
) -> tuple[dict[ClauseType, ClauseMetrics], ClauseMetrics, float]:
    """Compute per-clause, micro, and macro F1 metrics from (expected, predicted) pairs."""

    per_clause: dict[ClauseType, ClauseMetrics] = {}
    total_tp = total_fp = total_fn = 0

    for clause_type in ClauseType:
        tp = fp = fn = 0
        for expected, predicted in predictions:
            in_exp = clause_type in expected
            in_pred = clause_type in predicted
            if in_exp and in_pred:
                tp += 1
            elif in_pred and not in_exp:
                fp += 1
            elif in_exp and not in_pred:
                fn += 1
        per_clause[clause_type] = ClauseMetrics(tp=tp, fp=fp, fn=fn)
        total_tp += tp
        total_fp += fp
        total_fn += fn

    micro = ClauseMetrics(tp=total_tp, fp=total_fp, fn=total_fn)
    active = [m for m in per_clause.values() if (m.tp + m.fp + m.fn) > 0]
    macro_f1 = sum(m.f1 for m in active) / len(active) if active else 0.0
    return per_clause, micro, macro_f1


async def evaluate_engine(
    engine: AnalysisEngine,
    samples: list[dict[str, Any]],
    *,
    include_risks: bool = False,
) -> EngineEvaluation:
    """Run clause (and optionally risk) evaluation on every sample."""

    pairs: list[tuple[set[ClauseType], set[ClauseType]]] = []
    errors: list[str] = []
    latencies_ms: list[float] = []

    has_risk_labels = include_risks or any(
        "expected_risk_rules" in sample or "forbidden_risk_rules" in sample
        for sample in samples
    )
    risk_tp = risk_fp = risk_fn = 0
    adv_passed = adv_total = 0
    verified_quotes = total_quotes = 0
    total_tokens = 0

    for sample in samples:
        sample_id = str(sample["id"])
        text = str(sample["text"])
        expected = {ClauseType(item) for item in sample["expected_clause_types"]}
        sample_needs_risks = (
            include_risks
            or "expected_risk_rules" in sample
            or "forbidden_risk_rules" in sample
        )
        requested = (
            [AnalysisType.CLAUSES, AnalysisType.RISKS]
            if sample_needs_risks
            else [AnalysisType.CLAUSES]
        )

        started = time.perf_counter()
        predicted: set[ClauseType] = set()
        predicted_risk_ids: set[str] = set()
        try:
            result = await analyze_contract(
                sample_id,
                text,
                requested,
                engine=engine,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            latencies_ms.append(elapsed_ms)
            total_tokens += result.usage.total_tokens

            if result.clauses is not None:
                for clause in result.clauses.clauses:
                    predicted.add(clause.clause_type)
                    total_quotes += 1
                    if clause.char_start is not None and clause.char_end is not None:
                        verified_quotes += 1

            if result.risks is not None:
                predicted_risk_ids = {
                    r.rule_id for r in result.risks.risks if r.rule_id
                }
        except ContractAnalysisError as exc:
            errors.append(f"{sample_id}: {exc}")
            latencies_ms.append((time.perf_counter() - started) * 1000.0)

        pairs.append((expected, predicted))

        expected_risks = set(sample.get("expected_risk_rules") or [])
        forbidden_risks = set(sample.get("forbidden_risk_rules") or [])
        if "expected_risk_rules" in sample:
            risk_tp += len(expected_risks & predicted_risk_ids)
            risk_fn += len(expected_risks - predicted_risk_ids)
            risk_fp += len(predicted_risk_ids - expected_risks)

        if forbidden_risks:
            for forbidden in forbidden_risks:
                adv_total += 1
                if forbidden not in predicted_risk_ids:
                    adv_passed += 1

    per_clause, micro, macro_f1 = compute_metrics(pairs)
    risk_metrics = (
        ClauseMetrics(tp=risk_tp, fp=risk_fp, fn=risk_fn)
        if has_risk_labels and (risk_tp + risk_fp + risk_fn) > 0
        else None
    )
    avg_latency = (sum(latencies_ms) / len(latencies_ms)) if latencies_ms else 0.0
    p95_latency = _percentile(latencies_ms, 95.0)

    return EngineEvaluation(
        engine=engine.name,
        version=engine.version,
        contracts_evaluated=len(samples),
        per_clause=per_clause,
        micro=micro,
        macro_f1=macro_f1,
        errors=errors,
        risk_metrics=risk_metrics,
        adversarial_passed=adv_passed,
        adversarial_total=adv_total,
        verified_quotes=verified_quotes,
        total_quotes=total_quotes,
        avg_latency_ms=round(avg_latency, 2),
        p95_latency_ms=round(p95_latency, 2),
        total_tokens=total_tokens,
    )


def format_markdown_table(evaluations: list[EngineEvaluation]) -> str:
    """Render a side-by-side Markdown table suitable for README documentation."""

    if not evaluations:
        return ""

    header_cols = ["Clause Type"]
    sep_cols = ["---"]
    for ev in evaluations:
        header_cols.extend([f"{ev.engine} P", f"{ev.engine} R", f"{ev.engine} F1"])
        sep_cols.extend(["---:", "---:", "---:"])

    lines = [
        "| " + " | ".join(header_cols) + " |",
        "| " + " | ".join(sep_cols) + " |",
    ]

    for clause_type in ClauseType:
        row = [f"`{clause_type.value}`"]
        for ev in evaluations:
            m = ev.per_clause[clause_type]
            row.extend([f"{m.precision:.2f}", f"{m.recall:.2f}", f"{m.f1:.2f}"])
        lines.append("| " + " | ".join(row) + " |")

    micro_row = ["**Micro avg**"]
    for ev in evaluations:
        m = ev.micro
        micro_row.extend([f"**{m.precision:.2f}**", f"**{m.recall:.2f}**", f"**{m.f1:.2f}**"])
    lines.append("| " + " | ".join(micro_row) + " |")

    macro_row = ["**Macro F1**"]
    for ev in evaluations:
        macro_row.extend(["—", "—", f"**{ev.macro_f1:.2f}**"])
    lines.append("| " + " | ".join(macro_row) + " |")

    if any(ev.risk_metrics is not None for ev in evaluations):
        risk_row = ["**Risk rules (micro)**"]
        for ev in evaluations:
            if ev.risk_metrics is not None:
                rm = ev.risk_metrics
                risk_row.extend([f"{rm.precision:.2f}", f"{rm.recall:.2f}", f"{rm.f1:.2f}"])
            else:
                risk_row.extend(["—", "—", "—"])
        lines.append("| " + " | ".join(risk_row) + " |")

    return "\n".join(lines)


def format_operational_summary(evaluations: list[EngineEvaluation]) -> str:
    """Render grounding, adversarial trap, latency, and token metrics per engine."""

    if not evaluations:
        return ""
    lines = [
        "| Engine | Quote Grounding | Adversarial Traps | Avg ms | p95 ms | Tokens |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for ev in evaluations:
        grounding = f"{ev.quote_grounding_rate * 100:.1f}% ({ev.verified_quotes}/{ev.total_quotes})"
        adv = (
            f"{ev.adversarial_passed}/{ev.adversarial_total}"
            if ev.adversarial_total
            else "—"
        )
        lines.append(
            f"| `{ev.engine}` | {grounding} | {adv} | "
            f"{ev.avg_latency_ms:.1f} | {ev.p95_latency_ms:.1f} | {ev.total_tokens} |"
        )
    return "\n".join(lines)


def _evaluation_to_dict(ev: EngineEvaluation) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "engine": ev.engine,
        "version": ev.version,
        "contracts_evaluated": ev.contracts_evaluated,
        "per_clause": {
            ct.value: {
                "tp": m.tp,
                "fp": m.fp,
                "fn": m.fn,
                "precision": round(m.precision, 4),
                "recall": round(m.recall, 4),
                "f1": round(m.f1, 4),
            }
            for ct, m in ev.per_clause.items()
        },
        "micro": {
            "tp": ev.micro.tp,
            "fp": ev.micro.fp,
            "fn": ev.micro.fn,
            "precision": round(ev.micro.precision, 4),
            "recall": round(ev.micro.recall, 4),
            "f1": round(ev.micro.f1, 4),
        },
        "macro_f1": round(ev.macro_f1, 4),
        "quote_grounding_rate": round(ev.quote_grounding_rate, 4),
        "verified_quotes": ev.verified_quotes,
        "total_quotes": ev.total_quotes,
        "adversarial_passed": ev.adversarial_passed,
        "adversarial_total": ev.adversarial_total,
        "avg_latency_ms": ev.avg_latency_ms,
        "p95_latency_ms": ev.p95_latency_ms,
        "total_tokens": ev.total_tokens,
        "errors": ev.errors,
    }
    if ev.risk_metrics is not None:
        rm = ev.risk_metrics
        payload["risk_metrics"] = {
            "tp": rm.tp,
            "fp": rm.fp,
            "fn": rm.fn,
            "precision": round(rm.precision, 4),
            "recall": round(rm.recall, 4),
            "f1": round(rm.f1, 4),
        }
    return payload


def _load_settings_for_cli() -> Settings:
    # MONGODB_URI is not used by offline evaluation; supply a dummy default if unset.
    os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017")
    return Settings()


async def _run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Compute clause, risk, grounding, and latency metrics on a labelled dataset."
    )
    parser.add_argument(
        "--dataset",
        default=str(DEFAULT_DATASET),
        help=f"Path to labelled JSON dataset (default: {DEFAULT_DATASET}; full suite: {BENCHMARK_DATASET}).",
    )
    parser.add_argument(
        "--engines",
        nargs="+",
        choices=["rules", "gemini", "openai_compat", "hybrid"],
        default=["rules"],
        help="Engines to evaluate (default: rules).",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit structured JSON instead of Markdown tables.",
    )
    args = parser.parse_args(argv)

    dataset_path = Path(args.dataset)
    raw_dataset = await asyncio.to_thread(dataset_path.read_text, encoding="utf-8")
    payload = json.loads(raw_dataset)
    samples = payload.get("contracts") or []
    if not samples:
        print("Error: dataset contains no contracts.", file=sys.stderr)
        return 1

    settings = _load_settings_for_cli()
    registry = EngineRegistry.from_settings(settings)

    evaluations: list[EngineEvaluation] = []
    try:
        for engine_name in dict.fromkeys(args.engines):
            engine = registry.resolve(engine_name)
            evaluations.append(await evaluate_engine(engine, samples))
    except ContractAnalysisError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await registry.aclose()

    if args.as_json:
        print(
            json.dumps(
                {
                    "dataset": payload.get("dataset"),
                    "version": payload.get("version"),
                    "evaluations": [_evaluation_to_dict(ev) for ev in evaluations],
                },
                indent=2,
            )
        )
    else:
        print(
            f"Dataset: {payload.get('dataset', dataset_path.name)} "
            f"({len(samples)} contracts)\n"
        )
        print(format_markdown_table(evaluations))
        print("\n" + format_operational_summary(evaluations))
        for ev in evaluations:
            if ev.errors:
                print(f"\nErrors ({ev.engine}):", file=sys.stderr)
                for err in ev.errors:
                    print(f"  - {err}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_run(sys.argv[1:])))
