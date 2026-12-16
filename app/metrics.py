"""Lightweight, zero-dependency Prometheus metrics collector."""

from __future__ import annotations

from collections import defaultdict
import re
import threading


_LATENCY_BUCKETS: tuple[float, ...] = (
    0.01,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    15.0,
    60.0,
)

_OBJECT_ID_SEGMENT_RE = re.compile(r"/[0-9a-fA-F]{24}(?=/|$)")


def normalize_metric_path(path: str) -> str:
    """Collapse 24-hex ObjectId path parameters to ``/{id}`` to prevent high cardinality."""

    cleaned = path.rstrip("/") or "/"
    return _OBJECT_ID_SEGMENT_RE.sub("/{id}", cleaned)


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format_labels(labels: tuple[tuple[str, str], ...]) -> str:
    if not labels:
        return ""
    joined = ",".join(f'{k}="{_escape_label(v)}"' for k, v in labels)
    return "{" + joined + "}"


class MetricsRegistry:
    """Thread-safe in-process Prometheus exposition registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self._http_duration_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._http_duration_count: dict[tuple[str, str], int] = defaultdict(int)
        self._http_duration_buckets: dict[tuple[str, str, float], int] = defaultdict(int)
        self._analysis_sections: dict[tuple[str, str, str, str], int] = defaultdict(int)
        self._llm_tokens: dict[tuple[str, str, str], int] = defaultdict(int)

    def reset(self) -> None:
        with self._lock:
            self._http_requests.clear()
            self._http_duration_sum.clear()
            self._http_duration_count.clear()
            self._http_duration_buckets.clear()
            self._analysis_sections.clear()
            self._llm_tokens.clear()

    def record_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        norm_path = normalize_metric_path(path)
        if norm_path == "/metrics":
            return
        method_upper = method.upper()
        status_str = str(status_code)
        with self._lock:
            self._http_requests[(method_upper, norm_path, status_str)] += 1
            self._http_duration_sum[(method_upper, norm_path)] += max(0.0, duration_seconds)
            self._http_duration_count[(method_upper, norm_path)] += 1
            for bound in _LATENCY_BUCKETS:
                if duration_seconds <= bound:
                    self._http_duration_buckets[(method_upper, norm_path, bound)] += 1

    def record_analysis_section(
        self,
        *,
        engine: str,
        section: str,
        status: str,
        fallback: bool = False,
    ) -> None:
        fb = "true" if fallback else "false"
        with self._lock:
            self._analysis_sections[(engine, section, status, fb)] += 1

    def record_tokens(
        self,
        *,
        engine: str,
        model: str,
        prompt_tokens: int = 0,
        output_tokens: int = 0,
        thought_tokens: int = 0,
    ) -> None:
        with self._lock:
            if prompt_tokens > 0:
                self._llm_tokens[(engine, model, "prompt")] += prompt_tokens
            if output_tokens > 0:
                self._llm_tokens[(engine, model, "output")] += output_tokens
            if thought_tokens > 0:
                self._llm_tokens[(engine, model, "thought")] += thought_tokens

    def render_prometheus(self, *, active_jobs: int = 0) -> str:
        lines: list[str] = []

        with self._lock:
            http_requests = dict(self._http_requests)
            http_sum = dict(self._http_duration_sum)
            http_count = dict(self._http_duration_count)
            http_buckets = dict(self._http_duration_buckets)
            sections = dict(self._analysis_sections)
            tokens = dict(self._llm_tokens)

        lines.append("# HELP vakeel_http_requests_total Total HTTP requests handled.")
        lines.append("# TYPE vakeel_http_requests_total counter")
        for (method, path, status), value in sorted(http_requests.items()):
            lbl = _format_labels((("method", method), ("path", path), ("status", status)))
            lines.append(f"vakeel_http_requests_total{lbl} {value}")

        lines.append(
            "# HELP vakeel_http_request_duration_seconds HTTP request latency in seconds."
        )
        lines.append("# TYPE vakeel_http_request_duration_seconds histogram")
        for (method, path), total_count in sorted(http_count.items()):
            for bound in _LATENCY_BUCKETS:
                b_val = http_buckets.get((method, path, bound), 0)
                lbl = _format_labels(
                    (("method", method), ("path", path), ("le", f"{bound:g}"))
                )
                lines.append(f"vakeel_http_request_duration_seconds_bucket{lbl} {b_val}")
            inf_lbl = _format_labels((("method", method), ("path", path), ("le", "+Inf")))
            base_lbl = _format_labels((("method", method), ("path", path)))
            lines.append(
                f"vakeel_http_request_duration_seconds_bucket{inf_lbl} {total_count}"
            )
            lines.append(
                f"vakeel_http_request_duration_seconds_sum{base_lbl} {http_sum.get((method, path), 0.0):.6f}"
            )
            lines.append(
                f"vakeel_http_request_duration_seconds_count{base_lbl} {total_count}"
            )

        lines.append(
            "# HELP vakeel_analysis_sections_total Contract analysis sections processed."
        )
        lines.append("# TYPE vakeel_analysis_sections_total counter")
        for (engine, section, status, fallback), value in sorted(sections.items()):
            lbl = _format_labels(
                (
                    ("engine", engine),
                    ("section", section),
                    ("status", status),
                    ("fallback", fallback),
                )
            )
            lines.append(f"vakeel_analysis_sections_total{lbl} {value}")

        lines.append("# HELP vakeel_llm_tokens_total Cumulative LLM tokens consumed.")
        lines.append("# TYPE vakeel_llm_tokens_total counter")
        for (engine, model, kind), value in sorted(tokens.items()):
            lbl = _format_labels((("engine", engine), ("model", model), ("kind", kind)))
            lines.append(f"vakeel_llm_tokens_total{lbl} {value}")

        lines.append(
            "# HELP vakeel_active_background_jobs Currently running background analysis jobs."
        )
        lines.append("# TYPE vakeel_active_background_jobs gauge")
        lines.append(f"vakeel_active_background_jobs {active_jobs}")

        return "\n".join(lines) + "\n"


metrics_registry = MetricsRegistry()
