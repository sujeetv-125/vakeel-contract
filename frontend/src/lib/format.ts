import type { ClauseType, EngineName, RiskBasis, Severity } from "../types/api";

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  return `${seconds.toFixed(2)}s`;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

const CLAUSE_LABELS: Record<ClauseType, string> = {
  payment: "Payment Terms",
  termination: "Termination",
  confidentiality: "Confidentiality",
  liability_indemnification: "Liability & Indemnification",
  force_majeure: "Force Majeure",
  governing_law_jurisdiction: "Governing Law & Jurisdiction",
};

export function formatClauseType(type: string): string {
  return CLAUSE_LABELS[type as ClauseType] ?? type.replace(/_/g, " ");
}

export function formatEngineLabel(engine: EngineName | string): string {
  switch (engine) {
    case "hybrid":
      return "Hybrid (Rules + LLM)";
    case "gemini":
      return "Gemini";
    case "openai_compat":
      return "OpenAI-Compat";
    case "rules":
      return "Rules (Offline)";
    default:
      return engine;
  }
}

export function formatRiskBasis(basis: RiskBasis | null | undefined): string | null {
  switch (basis) {
    case "statutory_requirement":
      return "Statutory Requirement";
    case "commercial_best_practice":
      return "Commercial Best Practice";
    case "heuristic_indicator":
      return "Heuristic Indicator";
    default:
      return null;
  }
}

export interface SeverityStyle {
  label: string;
  badge: string;
  border: string;
  dot: string;
  bannerBg: string;
  bannerText: string;
  barColor: string;
}

export const SEVERITY_STYLES: Record<Severity, SeverityStyle> = {
  critical: {
    label: "Critical",
    badge:
      "bg-[var(--sev-critical-bg)] text-[var(--sev-critical-ink)] border-[var(--sev-critical-border)]",
    border: "border-l-[var(--sev-critical-dot)]",
    dot: "bg-[var(--sev-critical-dot)]",
    bannerBg:
      "bg-[var(--sev-critical-bg)] border-[var(--sev-critical-border)]",
    bannerText: "text-[var(--sev-critical-ink)]",
    barColor: "var(--sev-critical-dot)",
  },
  high: {
    label: "High",
    badge:
      "bg-[var(--sev-high-bg)] text-[var(--sev-high-ink)] border-[var(--sev-high-border)]",
    border: "border-l-[var(--sev-high-dot)]",
    dot: "bg-[var(--sev-high-dot)]",
    bannerBg: "bg-[var(--sev-high-bg)] border-[var(--sev-high-border)]",
    bannerText: "text-[var(--sev-high-ink)]",
    barColor: "var(--sev-high-dot)",
  },
  medium: {
    label: "Medium",
    badge:
      "bg-[var(--sev-medium-bg)] text-[var(--sev-medium-ink)] border-[var(--sev-medium-border)]",
    border: "border-l-[var(--sev-medium-dot)]",
    dot: "bg-[var(--sev-medium-dot)]",
    bannerBg: "bg-[var(--sev-medium-bg)] border-[var(--sev-medium-border)]",
    bannerText: "text-[var(--sev-medium-ink)]",
    barColor: "var(--sev-medium-dot)",
  },
  low: {
    label: "Low",
    badge:
      "bg-[var(--sev-low-bg)] text-[var(--sev-low-ink)] border-[var(--sev-low-border)]",
    border: "border-l-[var(--sev-low-dot)]",
    dot: "bg-[var(--sev-low-dot)]",
    bannerBg: "bg-[var(--sev-low-bg)] border-[var(--sev-low-border)]",
    bannerText: "text-[var(--sev-low-ink)]",
    barColor: "var(--sev-low-dot)",
  },
};

export function detectIndianStatute(
  ruleId: string | null | undefined,
  authority?: string | null,
): string | null {
  if (authority && ruleId?.startsWith("in.")) {
    return authority;
  }
  if (!ruleId || !ruleId.startsWith("in.")) return null;
  switch (ruleId) {
    case "in.risk.post_termination_non_compete":
      return "Indian Contract Act, 1872 · s. 27";
    case "in.risk.restraint_of_legal_proceedings":
      return "Indian Contract Act, 1872 · s. 28";
    case "in.risk.penalty_liquidated_damages":
      return "Indian Contract Act, 1872 · s. 74";
    case "in.risk.unilateral_arbitrator_appointment":
      return "Arbitration & Conciliation Act, 1996 · ss. 12(5), 18";
    case "in.risk.unstamped_execution":
      return "Indian Stamp Act, 1899 · s. 35";
    case "in.missing.dpdp_breach_notification":
      return "DPDP Rules, 2025 · Rule 7";
    case "in.clause.payment_inr_gst":
      return "India · INR / GST / TDS";
    case "in.clause.governing_law_india":
      return "India · Governing Law";
    default:
      return "India Statutory Pack";
  }
}

export function findClauseSpanInText(
  text: string,
  clauseNumber: string | null | undefined,
): { start: number; end: number } | null {
  if (!text || !clauseNumber) return null;
  const cleaned = clauseNumber.replace(/^(?:clause|section|article)\s+/i, "").trim();
  if (!cleaned) return null;

  const escaped = cleaned.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const headingRegex = new RegExp(
    `(^|\\n)[ \\t]*(?:(?:Section|Clause|Article)[ \\t]+)?${escaped}(?:[.)\\s:-])`,
    "i",
  );
  const match = headingRegex.exec(text);
  if (!match) return null;

  const start = match.index + (match[1] ? match[1].length : 0);
  const nextBreak = text.indexOf("\n\n", start + 1);
  const end = nextBreak === -1 ? Math.min(text.length, start + 420) : nextBreak;
  return { start, end };
}