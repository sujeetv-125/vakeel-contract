import { useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowLeftRight,
  CheckCircle2,
  Clock,
  FileWarning,
  GitCompare,
  History,
  Info,
  Loader2,
  MapPin,
  Scale,
  ShieldAlert,
  Sparkles,
  Users,
} from "lucide-react";
import type {
  AnalysisComparisonResponse,
  AnalysisPublic,
  AnalysisRunRecord,
  AnalysisStatusPublic,
  ClauseType,
  EvidenceSelection,
  Risk,
  Severity,
} from "../types/api";
import {
  SEVERITY_STYLES,
  detectIndianStatute,
  formatClauseType,
  formatDuration,
  formatEngineLabel,
  formatRiskBasis,
  formatTimestamp,
} from "../lib/format";
import { ProportionalBar } from "./ui/ProportionalBar";

type WorkspaceTab = "overview" | "risks" | "clauses" | "history";

interface AnalysisWorkspaceProps {
  analysis: AnalysisPublic | null;
  status: AnalysisStatusPublic | null;
  runs: AnalysisRunRecord[];
  comparison: AnalysisComparisonResponse | null;
  comparing: boolean;
  loadingAnalysis: boolean;
  activeEvidenceId: string | null;
  onSelectEvidence: (selection: EvidenceSelection) => void;
  onCompareRuns: (runA: string, runB: string) => void;
  onQuickRun: () => void;
}

const SEVERITY_ORDER: Severity[] = ["critical", "high", "medium", "low"];

export function AnalysisWorkspace({
  analysis,
  status,
  runs,
  comparison,
  comparing,
  loadingAnalysis,
  activeEvidenceId,
  onSelectEvidence,
  onCompareRuns,
  onQuickRun,
}: AnalysisWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("overview");
  const [severityFilter, setSeverityFilter] = useState<Severity | "all">("all");
  const [clauseFilter, setClauseFilter] = useState<ClauseType | "all">("all");
  const [selectedRunA, setSelectedRunA] = useState<string>("");
  const [selectedRunB, setSelectedRunB] = useState<string>("");

  const severityCounts = useMemo(() => {
    const counts: Record<Severity, number> = {
      critical: 0,
      high: 0,
      medium: 0,
      low: 0,
    };
    for (const risk of analysis?.risks?.risks ?? []) {
      counts[risk.severity] += 1;
    }
    return counts;
  }, [analysis]);

  const filteredRisks = useMemo(() => {
    const all = analysis?.risks?.risks ?? [];
    if (severityFilter === "all") return all;
    return all.filter((r) => r.severity === severityFilter);
  }, [analysis, severityFilter]);

  const { clauseAnchoredRisks, missingProtectionRisks } = useMemo(() => {
    const anchored: Risk[] = [];
    const missing: Risk[] = [];
    for (const risk of filteredRisks) {
      if (risk.clause_number) anchored.push(risk);
      else missing.push(risk);
    }
    return { clauseAnchoredRisks: anchored, missingProtectionRisks: missing };
  }, [filteredRisks]);

  const filteredClauses = useMemo(() => {
    const all = analysis?.clauses?.clauses ?? [];
    if (clauseFilter === "all") return all;
    return all.filter((c) => c.clause_type === clauseFilter);
  }, [analysis, clauseFilter]);

  const groundedCount = useMemo(() => {
    const all = analysis?.clauses?.clauses ?? [];
    const grounded = all.filter((c) => c.char_start != null && c.char_end != null).length;
    return { grounded, total: all.length };
  }, [analysis]);

  const effectiveRunA = selectedRunA || runs[0]?.run_id || "";
  const effectiveRunB = selectedRunB || runs[1]?.run_id || "";

  if (loadingAnalysis && !analysis) {
    return (
      <div className="flex h-64 items-center justify-center gap-2.5 text-sm text-[var(--ink-muted)]">
        <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-brand)]" />
        <span>Loading contract review…</span>
      </div>
    );
  }

  if (status?.state === "in_progress" && !analysis) {
    return (
      <div className="animate-fade-up mx-auto max-w-xl px-6 py-16 text-center">
        <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
          <Loader2 className="h-5 w-5 animate-spin text-[var(--accent-brand)]" />
        </div>
        <h2 className="font-editorial mt-5 text-2xl font-medium text-[var(--ink-primary)]">
          Analyzing contract provisions…
        </h2>
        <p className="mt-2 text-sm leading-relaxed text-[var(--ink-secondary)]">
          Streaming live job updates via Server-Sent Events. Vakeel is segmenting clauses,
          evaluating statutory rules, and verifying verbatim character offsets.
        </p>

        <div className="mx-auto mt-6 h-1 w-60 overflow-hidden rounded-[2px] bg-[var(--border-hairline)]">
          <div className="animate-shimmer-bar h-full w-2/5 bg-[var(--accent-brand)]" />
        </div>

        <div className="mt-4 inline-flex items-center gap-2 rounded-[4px] border border-[var(--sev-medium-border)] bg-[var(--sev-medium-bg)] px-3 py-1 text-xs font-medium text-[var(--sev-medium-ink)]">
          <span className="h-1.5 w-1.5 rounded-full bg-[var(--sev-medium-dot)] animate-pulse" />
          <span>Fenced lease active · Streaming SSE</span>
        </div>
      </div>
    );
  }

  if (!analysis) {
    return (
      <div className="animate-fade-up mx-auto max-w-xl px-6 py-14 text-center">
        {status?.state === "failed" && status.failure ? (
          <div className="mb-6 rounded-[6px] border border-[var(--sev-critical-border)] bg-[var(--sev-critical-bg)] p-4 text-left text-xs text-[var(--sev-critical-ink)]">
            <div className="flex items-center gap-2 font-semibold">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>Previous analysis run failed</span>
            </div>
            <p className="mt-1.5 leading-relaxed">{status.failure.message}</p>
            {Object.keys(status.failure.errors).length > 0 && (
              <ul className="mt-2 list-disc space-y-1 pl-4 font-mono-code text-[11px]">
                {Object.entries(status.failure.errors).map(([sec, msg]) => (
                  <li key={sec}>
                    {sec}: {msg}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : null}

        <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--accent-brand)]">
          <Scale className="h-5 w-5" />
        </div>
        <h2 className="font-editorial mt-4 text-2xl font-medium text-[var(--ink-primary)]">
          Document ready for review
        </h2>
        <p className="mt-2 text-sm leading-relaxed text-[var(--ink-secondary)]">
          Text extraction is complete. Select an engine and party perspective above, or start
          an immediate analysis now.
        </p>
        <button
          type="button"
          onClick={onQuickRun}
          className="mt-6 inline-flex items-center gap-2 rounded-[4px] bg-[var(--accent-brand)] px-5 py-2.5 text-sm font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)]"
        >
          <Sparkles className="h-4 w-4" />
          Analyze Contract Now
        </button>
      </div>
    );
  }

  const overallLevel = analysis.risks?.overall_risk_level ?? null;
  const overallStyle = overallLevel ? SEVERITY_STYLES[overallLevel] : null;
  const totalRisks = analysis.risks?.risks.length ?? 0;
  const totalClauses = analysis.clauses?.clauses.length ?? 0;

  const renderRiskCard = (risk: Risk, idx: number, prefix: string) => {
    const style = SEVERITY_STYLES[risk.severity];
    const statute = detectIndianStatute(risk.rule_id, risk.authority);
    const basisLabel = formatRiskBasis(risk.basis);
    const evidenceId = `${prefix}-${idx}-${risk.rule_id ?? risk.category}`;
    const isActive = activeEvidenceId === evidenceId;

    return (
      <article
        key={evidenceId}
        className={`rounded-[6px] border border-[var(--border-hairline)] border-l-4 bg-[var(--bg-surface)] p-4 transition-colors ${style.border} ${
          isActive ? "ring-2 ring-[var(--accent-statute)]/45" : "hover:border-[var(--border-strong)]"
        }`}
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={`rounded-[3px] border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${style.badge}`}
            >
              {style.label}
            </span>
            <span className="rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-[var(--ink-muted)]">
              {risk.category}
            </span>
            {basisLabel && (
              <span className="rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2 py-0.5 text-[10px] font-medium text-[var(--ink-secondary)]">
                {basisLabel}
              </span>
            )}
            {statute && (
              <span className="inline-flex items-center gap-1 rounded-[3px] border border-[var(--accent-statute-border)] bg-[var(--accent-statute-bg)] px-2 py-0.5 text-[10px] font-semibold text-[var(--accent-statute)]">
                <Scale className="h-3 w-3" />
                {statute}
              </span>
            )}
          </div>

          {risk.clause_number ? (
            <button
              type="button"
              onClick={() =>
                onSelectEvidence({
                  id: evidenceId,
                  label: `Risk · Clause ${risk.clause_number}`,
                  charStart: null,
                  charEnd: null,
                  clauseNumber: risk.clause_number,
                  page: null,
                })
              }
              className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2 py-1 text-[11px] font-medium text-[var(--accent-statute)] transition-colors hover:border-[var(--accent-statute)] hover:bg-[var(--accent-statute-bg)]"
            >
              <MapPin className="h-3 w-3" />
              <span>Locate Clause {risk.clause_number}</span>
            </button>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2 py-0.5 text-[10px] font-medium text-[var(--ink-muted)]">
              <ShieldAlert className="h-3 w-3" />
              Missing Protection
            </span>
          )}
        </div>

        <h3 className="mt-2.5 text-sm font-semibold leading-snug text-[var(--ink-primary)]">
          {risk.description}
        </h3>

        <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
          {risk.explanation}
        </p>

        <div className="mt-3 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-3 py-2.5 text-xs">
          <span className="font-semibold text-[var(--ink-primary)]">
            Recommended Mitigation:{" "}
          </span>
          <span className="text-[var(--ink-secondary)]">{risk.mitigation}</span>
        </div>

        {(risk.rule_id || (risk.authority && !statute)) && (
          <div className="mt-2 flex flex-wrap items-center gap-3 font-mono-code text-[10px] text-[var(--ink-subtle)]">
            {risk.rule_id && <span>rule: {risk.rule_id}</span>}
            {risk.authority && !statute && <span>basis: {risk.authority}</span>}
          </div>
        )}
      </article>
    );
  };

  return (
    <div className="flex h-full flex-col bg-[var(--bg-canvas)]">
      {/* Live re-run indicator strip */}
      {status?.state === "in_progress" && (
        <div className="animate-fade-in relative overflow-hidden border-b border-[var(--sev-medium-border)] bg-[var(--sev-medium-bg)] px-5 py-2 text-xs font-medium text-[var(--sev-medium-ink)]">
          <div className="flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            <span>
              New analysis run in progress — results will refresh automatically when complete.
            </span>
          </div>
          <div className="absolute bottom-0 left-0 h-0.5 w-full bg-[var(--sev-medium-border)]">
            <div className="animate-shimmer-bar h-full w-1/3 bg-[var(--sev-medium-dot)]" />
          </div>
        </div>
      )}

      {/* Workspace Tabs */}
      <div className="flex items-center gap-1 overflow-x-auto border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 sm:px-5">
        {(
          [
            { id: "overview", label: "Overview", count: null },
            { id: "risks", label: "Risks & Gaps", count: totalRisks },
            { id: "clauses", label: "Extracted Clauses", count: totalClauses },
            { id: "history", label: "Runs & Diff", count: runs.length },
          ] as const
        ).map((tab) => {
          const isActive = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`relative flex shrink-0 items-center gap-2 border-b-2 px-3 py-2.5 text-xs font-medium transition-colors ${
                isActive
                  ? "border-[var(--accent-brand)] text-[var(--ink-primary)]"
                  : "border-transparent text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
              }`}
            >
              <span>{tab.label}</span>
              {tab.count !== null && (
                <span
                  className={`font-mono-code tabular-nums rounded-[3px] px-1.5 py-0.5 text-[10px] ${
                    isActive
                      ? "bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                      : "bg-[var(--bg-surface-subtle)] text-[var(--ink-muted)]"
                  }`}
                >
                  {tab.count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* Tab Body */}
      <div
        key={activeTab}
        className="animate-fade-in flex-1 overflow-y-auto px-4 py-5 sm:px-5"
      >
        {/* ======================== OVERVIEW TAB ======================== */}
        {activeTab === "overview" && (
          <div className="space-y-5">
            {/* Executive Risk Summary + Proportional Breakdown */}
            {overallLevel && overallStyle && analysis.risks && (
              <section className={`rounded-[6px] border p-4 sm:p-5 ${overallStyle.bannerBg}`}>
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-[3px] border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wider ${overallStyle.badge}`}
                      >
                        <span className={`h-1.5 w-1.5 rounded-full ${overallStyle.dot}`} />
                        {overallStyle.label} Overall Risk
                      </span>
                      {analysis.perspective && (
                        <span className="rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)]">
                          Perspective: {analysis.perspective}
                        </span>
                      )}
                    </div>
                    <p className={`mt-2.5 text-sm leading-relaxed ${overallStyle.bannerText}`}>
                      {analysis.risks.overall_rationale}
                    </p>
                  </div>

                  {/* Verified KPI Trio */}
                  <div className="flex items-center gap-3 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3.5 py-2 text-center">
                    <div>
                      <div className="font-mono-code tabular-nums text-base font-semibold text-[var(--ink-primary)]">
                        {totalRisks}
                      </div>
                      <div className="text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                        Findings
                      </div>
                    </div>
                    <div className="h-6 w-px bg-[var(--border-hairline)]" />
                    <div>
                      <div className="font-mono-code tabular-nums text-base font-semibold text-[var(--ink-primary)]">
                        {totalClauses}
                      </div>
                      <div className="text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                        Clauses
                      </div>
                    </div>
                    <div className="h-6 w-px bg-[var(--border-hairline)]" />
                    <div>
                      <div className="font-mono-code tabular-nums text-base font-semibold text-[var(--sev-low-ink)]">
                        {groundedCount.total > 0
                          ? `${Math.round((groundedCount.grounded / groundedCount.total) * 100)}%`
                          : "—"}
                      </div>
                      <div className="text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                        Grounded
                      </div>
                    </div>
                  </div>
                </div>

                {/* Severity Distribution Bar */}
                {totalRisks > 0 && (
                  <div className="mt-4 border-t border-[var(--border-hairline)]/60 pt-3">
                    <ProportionalBar
                      ariaLabel="Risk findings distribution by severity"
                      height={6}
                      segments={SEVERITY_ORDER.map((sev) => ({
                        id: sev,
                        label: SEVERITY_STYLES[sev].label,
                        count: severityCounts[sev],
                        color: SEVERITY_STYLES[sev].barColor,
                      }))}
                    />
                    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono-code text-[11px] text-[var(--ink-secondary)] tabular-nums">
                      {SEVERITY_ORDER.map((sev) => (
                        <span key={sev} className="inline-flex items-center gap-1.5">
                          <span
                            className={`h-2 w-2 rounded-full ${SEVERITY_STYLES[sev].dot}`}
                          />
                          <span>
                            {SEVERITY_STYLES[sev].label}: {severityCounts[sev]}
                          </span>
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </section>
            )}

            {/* Provenance & Telemetry Strip */}
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--ink-muted)]">
              <span className="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1 font-medium text-[var(--ink-primary)]">
                Engine: {formatEngineLabel(analysis.engine ?? "unknown")}
              </span>
              {analysis.model && analysis.model !== analysis.engine && (
                <span className="font-mono-code rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1">
                  {analysis.model}
                </span>
              )}
              <span className="font-mono-code tabular-nums inline-flex items-center gap-1 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1">
                <Clock className="h-3 w-3" />
                {formatDuration(analysis.duration_seconds)}
              </span>
              {analysis.usage && analysis.usage.total_tokens > 0 && (
                <span className="font-mono-code tabular-nums rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1">
                  {analysis.usage.total_tokens.toLocaleString("en-IN")} tokens
                </span>
              )}
              {analysis.status === "partial" && (
                <span className="rounded-[4px] border border-[var(--sev-medium-border)] bg-[var(--sev-medium-bg)] px-2.5 py-1 font-medium text-[var(--sev-medium-ink)]">
                  Partial / Rules Fallback
                </span>
              )}
            </div>

            {/* Limitations & Verification Warnings */}
            {analysis.warnings.length > 0 && (
              <div className="rounded-[6px] border border-[var(--sev-medium-border)] bg-[var(--sev-medium-bg)] px-4 py-3 text-xs text-[var(--sev-medium-ink)]">
                <div className="flex items-center gap-1.5 font-semibold">
                  <FileWarning className="h-3.5 w-3.5 shrink-0" />
                  <span>Verification &amp; Scope Notes</span>
                </div>
                <ul className="mt-1.5 list-disc space-y-1 pl-4 leading-relaxed">
                  {analysis.warnings.map((warn, idx) => (
                    <li key={idx}>{warn}</li>
                  ))}
                </ul>
              </div>
            )}

            {/* Executive Overview Card */}
            {analysis.general && (
              <section className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h2 className="font-editorial text-xl font-medium text-[var(--ink-primary)]">
                    {analysis.general.contract_type || "Contract Overview"}
                  </h2>
                  {analysis.general.effective_date && (
                    <span className="font-mono-code text-xs text-[var(--ink-muted)]">
                      Effective: {analysis.general.effective_date}
                    </span>
                  )}
                </div>

                <p className="mt-3 text-sm leading-relaxed text-[var(--ink-secondary)]">
                  {analysis.general.plain_language_summary}
                </p>

                {analysis.general.parties.length > 0 && (
                  <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-4">
                    <Users className="h-4 w-4 text-[var(--accent-brand)]" />
                    {analysis.general.parties.map((party, idx) => (
                      <span
                        key={`${party.name}-${idx}`}
                        className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2.5 py-1 text-xs"
                      >
                        <span className="font-medium text-[var(--ink-primary)]">
                          {party.name}
                        </span>
                        {party.role && (
                          <span className="text-[var(--ink-muted)]">({party.role})</span>
                        )}
                      </span>
                    ))}
                  </div>
                )}

                {analysis.general.key_terms.length > 0 && (
                  <div className="mt-5">
                    <h3 className="text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]">
                      Key Commercial Terms
                    </h3>
                    <div className="mt-2 overflow-x-auto rounded-[4px] border border-[var(--border-hairline)]">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead>
                          <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] text-[11px] font-semibold text-[var(--ink-muted)]">
                            <th className="px-3 py-2">Term</th>
                            <th className="px-3 py-2">Details</th>
                            <th className="px-3 py-2 text-right">Clause</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border-subtle)]">
                          {analysis.general.key_terms.map((kt, idx) => (
                            <tr
                              key={idx}
                              className="transition-colors hover:bg-[var(--bg-surface-hover)]"
                            >
                              <td className="px-3 py-2 font-medium text-[var(--ink-primary)]">
                                {kt.term}
                              </td>
                              <td className="px-3 py-2 text-[var(--ink-secondary)]">
                                {kt.details}
                              </td>
                              <td className="px-3 py-2 text-right">
                                {kt.clause_reference ? (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      onSelectEvidence({
                                        id: `term-${idx}`,
                                        label: `${kt.term} (Clause ${kt.clause_reference})`,
                                        charStart: null,
                                        charEnd: null,
                                        clauseNumber: kt.clause_reference,
                                        page: null,
                                      })
                                    }
                                    className="font-mono-code rounded-[3px] border border-[var(--accent-statute-border)] bg-[var(--accent-statute-bg)] px-1.5 py-0.5 text-[11px] text-[var(--accent-statute)] hover:opacity-85"
                                  >
                                    § {kt.clause_reference}
                                  </button>
                                ) : (
                                  <span className="text-[var(--ink-subtle)]">—</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </section>
            )}

            {/* Obligations & Execution Check */}
            {analysis.summary && (
              <section className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5">
                <h2 className="font-editorial text-xl font-medium text-[var(--ink-primary)]">
                  Obligations &amp; Execution Summary
                </h2>
                <p className="mt-2 text-sm leading-relaxed text-[var(--ink-secondary)]">
                  {analysis.summary.overview}
                </p>

                {analysis.summary.obligations.length > 0 && (
                  <div className="mt-4 grid gap-3 sm:grid-cols-2">
                    {analysis.summary.obligations.map((group) => (
                      <div
                        key={group.party}
                        className="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] p-3.5"
                      >
                        <div className="text-xs font-semibold text-[var(--ink-primary)]">
                          {group.party}
                        </div>
                        <ul className="mt-2 list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-[var(--ink-secondary)]">
                          {group.obligations.map((duty, i) => (
                            <li key={i}>{duty}</li>
                          ))}
                        </ul>
                      </div>
                    ))}
                  </div>
                )}

                {analysis.summary.signatures_and_execution && (
                  <div className="mt-4 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-3.5 py-2.5 text-xs text-[var(--ink-secondary)]">
                    <span className="font-semibold text-[var(--ink-primary)]">
                      Execution Check:{" "}
                    </span>
                    {analysis.summary.signatures_and_execution}
                  </div>
                )}
              </section>
            )}

            {/* Per-Section Provenance */}
            {Object.keys(analysis.section_meta).length > 0 && (
              <section className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
                <h3 className="text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]">
                  Per-Section Engine Provenance
                </h3>
                <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
                  {Object.entries(analysis.section_meta).map(([section, meta]) => (
                    <div
                      key={section}
                      className="flex items-center justify-between rounded-[4px] border border-[var(--border-subtle)] bg-[var(--bg-surface-subtle)] px-3 py-2 text-xs"
                    >
                      <span className="font-medium capitalize text-[var(--ink-primary)]">
                        {section}
                      </span>
                      <span className="font-mono-code text-[11px] text-[var(--ink-muted)]">
                        {meta.engine} · {meta.model}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}

        {/* ======================== RISKS & GAPS TAB ======================== */}
        {activeTab === "risks" && (
          <div className="space-y-5">
            {/* Severity Filter Strip */}
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setSeverityFilter("all")}
                className={`rounded-[4px] border px-3 py-1.5 text-xs font-medium transition-colors ${
                  severityFilter === "all"
                    ? "border-[var(--accent-brand)] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                    : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                }`}
              >
                All Findings ({totalRisks})
              </button>
              {SEVERITY_ORDER.map((sev) => {
                const style = SEVERITY_STYLES[sev];
                const isSelected = severityFilter === sev;
                return (
                  <button
                    key={sev}
                    type="button"
                    onClick={() => setSeverityFilter(isSelected ? "all" : sev)}
                    className={`inline-flex items-center gap-1.5 rounded-[4px] border px-3 py-1.5 text-xs font-medium transition-colors ${
                      isSelected
                        ? "ring-1 ring-[var(--ink-primary)] " + style.badge
                        : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                    }`}
                  >
                    <span className={`h-2 w-2 rounded-full ${style.dot}`} />
                    <span>{style.label}</span>
                    <span className="font-mono-code tabular-nums text-[11px]">
                      {severityCounts[sev]}
                    </span>
                  </button>
                );
              })}
            </div>

            {/* Epistemic Legend */}
            <div className="flex items-start gap-2 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-[11px] leading-relaxed text-[var(--ink-muted)]">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent-brand)]" />
              <span>
                Findings distinguish{" "}
                <strong className="font-medium text-[var(--ink-primary)]">
                  Statutory Requirements
                </strong>
                ,{" "}
                <strong className="font-medium text-[var(--ink-primary)]">
                  Commercial Best Practices
                </strong>
                , and{" "}
                <strong className="font-medium text-[var(--ink-primary)]">
                  Heuristic Indicators
                </strong>
                . Confirm jurisdiction-specific exceptions with qualified counsel.
              </span>
            </div>

            {filteredRisks.length === 0 ? (
              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-8 text-center">
                <CheckCircle2 className="mx-auto h-6 w-6 text-[var(--sev-low-ink)]" />
                <p className="mt-2 text-sm font-medium text-[var(--ink-primary)]">
                  No risks match this severity filter.
                </p>
              </div>
            ) : (
              <div className="space-y-6">
                {clauseAnchoredRisks.length > 0 && (
                  <section className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]">
                        Clause-Anchored Risks ({clauseAnchoredRisks.length})
                      </h3>
                    </div>
                    <div className="space-y-3">
                      {clauseAnchoredRisks.map((risk, idx) =>
                        renderRiskCard(risk, idx, "anchored"),
                      )}
                    </div>
                  </section>
                )}

                {missingProtectionRisks.length > 0 && (
                  <section className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]">
                        Missing Contractual Protections ({missingProtectionRisks.length})
                      </h3>
                    </div>
                    <div className="space-y-3">
                      {missingProtectionRisks.map((risk, idx) =>
                        renderRiskCard(risk, idx, "missing"),
                      )}
                    </div>
                  </section>
                )}
              </div>
            )}
          </div>
        )}

        {/* ======================== CLAUSES TAB ======================== */}
        {activeTab === "clauses" && (
          <div className="space-y-4">
            {analysis.clauses && analysis.clauses.missing_clause_types.length > 0 && (
              <div className="rounded-[6px] border border-[var(--sev-high-border)] bg-[var(--sev-high-bg)] px-4 py-3 text-xs text-[var(--sev-high-ink)]">
                <div className="font-semibold">Missing Standard Clause Categories</div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {analysis.clauses.missing_clause_types.map((ct) => (
                    <span
                      key={ct}
                      className="rounded-[3px] border border-[var(--sev-high-border)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--sev-high-ink)]"
                    >
                      {formatClauseType(ct)}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setClauseFilter("all")}
                className={`rounded-[4px] border px-2.5 py-1 text-xs font-medium transition-colors ${
                  clauseFilter === "all"
                    ? "border-[var(--accent-brand)] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                    : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                }`}
              >
                All ({totalClauses})
              </button>
              {(
                [
                  "payment",
                  "termination",
                  "confidentiality",
                  "liability_indemnification",
                  "force_majeure",
                  "governing_law_jurisdiction",
                ] as ClauseType[]
              ).map((ct) => {
                const count = (analysis.clauses?.clauses ?? []).filter(
                  (c) => c.clause_type === ct,
                ).length;
                if (count === 0) return null;
                return (
                  <button
                    key={ct}
                    type="button"
                    onClick={() => setClauseFilter(clauseFilter === ct ? "all" : ct)}
                    className={`rounded-[4px] border px-2.5 py-1 text-xs font-medium transition-colors ${
                      clauseFilter === ct
                        ? "border-[var(--accent-brand)] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                        : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                    }`}
                  >
                    {formatClauseType(ct)} ({count})
                  </button>
                );
              })}
            </div>

            {filteredClauses.length === 0 ? (
              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-8 text-center text-sm text-[var(--ink-muted)]">
                No extracted clauses for this selection.
              </div>
            ) : (
              <div className="space-y-3">
                {filteredClauses.map((clause, idx) => {
                  const evidenceId = `clause-${idx}-${clause.clause_type}`;
                  const isActive = activeEvidenceId === evidenceId;
                  const isGrounded = clause.char_start != null && clause.char_end != null;
                  const statute = detectIndianStatute(clause.rule_id);

                  return (
                    <article
                      key={evidenceId}
                      className={`rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 transition-colors ${
                        isActive
                          ? "border-[var(--accent-statute)] ring-2 ring-[var(--accent-statute)]/35"
                          : "hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded-[3px] bg-[var(--accent-brand)] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--accent-brand-ink)]">
                            {formatClauseType(clause.clause_type)}
                          </span>
                          {clause.clause_number && (
                            <span className="font-mono-code rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-primary)]">
                              Clause {clause.clause_number}
                            </span>
                          )}
                          {statute && (
                            <span className="rounded-[3px] border border-[var(--accent-statute-border)] bg-[var(--accent-statute-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--accent-statute)]">
                              {statute}
                            </span>
                          )}
                          {isGrounded ? (
                            <span className="inline-flex items-center gap-1 rounded-[3px] border border-[var(--sev-low-border)] bg-[var(--sev-low-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--sev-low-ink)]">
                              <CheckCircle2 className="h-3 w-3" />
                              Verbatim Verified
                              {clause.page != null ? ` · p.${clause.page}` : ""}
                            </span>
                          ) : (
                            <span className="rounded-[3px] border border-[var(--sev-medium-border)] bg-[var(--sev-medium-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--sev-medium-ink)]">
                              Unverified Offset
                            </span>
                          )}
                        </div>

                        <button
                          type="button"
                          onClick={() =>
                            onSelectEvidence({
                              id: evidenceId,
                              label: `${formatClauseType(clause.clause_type)}${
                                clause.clause_number ? ` · Clause ${clause.clause_number}` : ""
                              }`,
                              charStart: clause.char_start ?? null,
                              charEnd: clause.char_end ?? null,
                              clauseNumber: clause.clause_number,
                              page: clause.page ?? null,
                              quote: clause.clause_text,
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent-statute)] transition-colors hover:border-[var(--accent-statute)] hover:bg-[var(--accent-statute-bg)]"
                        >
                          <MapPin className="h-3 w-3" />
                          <span>Highlight in Source</span>
                        </button>
                      </div>

                      <p className="mt-2.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                        {clause.description}
                      </p>

                      <blockquote className="mt-3 rounded-[4px] border-l-2 border-[var(--border-strong)] bg-[var(--bg-surface-subtle)] px-3.5 py-2.5 font-sans text-xs leading-relaxed text-[var(--ink-primary)]">
                        {clause.clause_text}
                      </blockquote>

                      {(isGrounded || clause.rule_id) && (
                        <div className="mt-2.5 flex flex-wrap items-center gap-3 font-mono-code text-[10px] text-[var(--ink-subtle)]">
                          {isGrounded && (
                            <span>
                              offsets: {clause.char_start}–{clause.char_end}
                            </span>
                          )}
                          {clause.rule_id && <span>rule: {clause.rule_id}</span>}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* ======================== RUNS & DIFF TAB ======================== */}
        {activeTab === "history" && (
          <div className="space-y-5">
            <section className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]">
                <GitCompare className="h-4 w-4 text-[var(--accent-brand)]" />
                <span>Compare Immutable Runs</span>
              </div>
              <p className="mt-1 text-xs text-[var(--ink-muted)]">
                Re-run this contract with a different perspective (e.g., Client vs. Vendor) or
                engine (e.g., Rules vs. Hybrid AI) and inspect structured diffs.
              </p>

              {runs.length < 2 ? (
                <div className="mt-3 rounded-[4px] border border-dashed border-[var(--border-strong)] bg-[var(--bg-canvas)] px-4 py-3 text-xs text-[var(--ink-muted)]">
                  At least 2 completed runs are needed to compute a diff. Currently recorded:{" "}
                  <span className="font-mono-code font-medium text-[var(--ink-primary)]">
                    {runs.length}
                  </span>
                  .
                </div>
              ) : (
                <div className="mt-3 flex flex-wrap items-end gap-2.5">
                  <div className="min-w-[180px] flex-1">
                    <label
                      htmlFor="compare-run-a"
                      className="block text-[11px] font-medium text-[var(--ink-muted)]"
                    >
                      Baseline Run A
                    </label>
                    <select
                      id="compare-run-a"
                      value={effectiveRunA}
                      onChange={(event) => setSelectedRunA(event.target.value)}
                      className="mt-1 w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
                    >
                      {runs.map((r) => (
                        <option key={r.run_id} value={r.run_id}>
                          {formatEngineLabel(r.engine ?? "unknown")} ·{" "}
                          {r.perspective || "Neutral"} ({formatTimestamp(r.analyzed_at)})
                        </option>
                      ))}
                    </select>
                  </div>

                  <ArrowLeftRight className="mb-2 hidden h-4 w-4 text-[var(--ink-subtle)] sm:block" />

                  <div className="min-w-[180px] flex-1">
                    <label
                      htmlFor="compare-run-b"
                      className="block text-[11px] font-medium text-[var(--ink-muted)]"
                    >
                      Comparison Run B
                    </label>
                    <select
                      id="compare-run-b"
                      value={effectiveRunB}
                      onChange={(event) => setSelectedRunB(event.target.value)}
                      className="mt-1 w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
                    >
                      {runs.map((r) => (
                        <option key={r.run_id} value={r.run_id}>
                          {formatEngineLabel(r.engine ?? "unknown")} ·{" "}
                          {r.perspective || "Neutral"} ({formatTimestamp(r.analyzed_at)})
                        </option>
                      ))}
                    </select>
                  </div>

                  <button
                    type="button"
                    disabled={
                      comparing ||
                      !effectiveRunA ||
                      !effectiveRunB ||
                      effectiveRunA === effectiveRunB
                    }
                    onClick={() => onCompareRuns(effectiveRunA, effectiveRunB)}
                    className="inline-flex items-center gap-1.5 rounded-[4px] bg-[var(--accent-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)] disabled:opacity-50"
                  >
                    {comparing ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <GitCompare className="h-3.5 w-3.5" />
                    )}
                    <span>Diff Runs</span>
                  </button>
                </div>
              )}

              {comparison && (
                <div className="animate-fade-in mt-4 space-y-3 border-t border-[var(--border-hairline)] pt-4 text-xs">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] p-3">
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                        Run A · {comparison.run_a.engine} (
                        {comparison.run_a.perspective || "Neutral"})
                      </div>
                      <div className="mt-1.5 flex items-baseline justify-between">
                        <span className="font-semibold uppercase text-[var(--ink-primary)]">
                          {comparison.overall_risk_level_a ?? "—"} risk
                        </span>
                        <span className="font-mono-code tabular-nums text-[var(--ink-muted)]">
                          {comparison.risk_count_a} findings
                        </span>
                      </div>
                      <div className="mt-2 flex gap-2 font-mono-code text-[10px] text-[var(--ink-muted)]">
                        <span>C:{comparison.severity_counts_a.critical}</span>
                        <span>H:{comparison.severity_counts_a.high}</span>
                        <span>M:{comparison.severity_counts_a.medium}</span>
                        <span>L:{comparison.severity_counts_a.low}</span>
                      </div>
                    </div>

                    <div className="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] p-3">
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                        Run B · {comparison.run_b.engine} (
                        {comparison.run_b.perspective || "Neutral"})
                      </div>
                      <div className="mt-1.5 flex items-baseline justify-between">
                        <span className="font-semibold uppercase text-[var(--ink-primary)]">
                          {comparison.overall_risk_level_b ?? "—"} risk
                        </span>
                        <span className="font-mono-code tabular-nums text-[var(--ink-muted)]">
                          {comparison.risk_count_b} findings
                        </span>
                      </div>
                      <div className="mt-2 flex gap-2 font-mono-code text-[10px] text-[var(--ink-muted)]">
                        <span>C:{comparison.severity_counts_b.critical}</span>
                        <span>H:{comparison.severity_counts_b.high}</span>
                        <span>M:{comparison.severity_counts_b.medium}</span>
                        <span>L:{comparison.severity_counts_b.low}</span>
                      </div>
                    </div>
                  </div>

                  {(comparison.risk_descriptions_only_in_a.length > 0 ||
                    comparison.risk_descriptions_only_in_b.length > 0) && (
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="rounded-[4px] border border-[var(--border-hairline)] p-3">
                        <div className="font-semibold text-[var(--ink-primary)]">
                          Unique to Run A
                        </div>
                        {comparison.risk_descriptions_only_in_a.length === 0 ? (
                          <p className="mt-1 text-[var(--ink-subtle)]">None</p>
                        ) : (
                          <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[var(--ink-secondary)]">
                            {comparison.risk_descriptions_only_in_a.map((d, i) => (
                              <li key={i}>{d}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                      <div className="rounded-[4px] border border-[var(--border-hairline)] p-3">
                        <div className="font-semibold text-[var(--ink-primary)]">
                          Unique to Run B
                        </div>
                        {comparison.risk_descriptions_only_in_b.length === 0 ? (
                          <p className="mt-1 text-[var(--ink-subtle)]">None</p>
                        ) : (
                          <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[var(--ink-secondary)]">
                            {comparison.risk_descriptions_only_in_b.map((d, i) => (
                              <li key={i}>{d}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>

            <section className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]">
                <History className="h-4 w-4 text-[var(--accent-brand)]" />
                <span>Immutable Run Audit Log</span>
              </div>

              {runs.length === 0 ? (
                <p className="mt-3 text-xs text-[var(--ink-muted)]">
                  No persisted runs recorded yet.
                </p>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border-hairline)] text-[11px] font-semibold text-[var(--ink-muted)]">
                        <th className="py-2 pr-3">Engine</th>
                        <th className="py-2 pr-3">Perspective</th>
                        <th className="py-2 pr-3">Status</th>
                        <th className="py-2 pr-3">Latency</th>
                        <th className="py-2 text-right">Analyzed</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-subtle)]">
                      {runs.map((run) => (
                        <tr key={run.run_id}>
                          <td className="py-2.5 pr-3 font-medium text-[var(--ink-primary)]">
                            {formatEngineLabel(run.engine ?? "unknown")}
                          </td>
                          <td className="py-2.5 pr-3 text-[var(--ink-secondary)]">
                            {run.perspective || "Neutral"}
                          </td>
                          <td className="py-2.5 pr-3">
                            <span className="font-mono-code rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-1.5 py-0.5 text-[10px] uppercase text-[var(--ink-secondary)]">
                              {run.status ?? "unknown"}
                            </span>
                          </td>
                          <td className="font-mono-code tabular-nums py-2.5 pr-3 text-[var(--ink-muted)]">
                            {formatDuration(run.duration_seconds)}
                          </td>
                          <td className="py-2.5 text-right text-[var(--ink-muted)] tabular-nums">
                            {formatTimestamp(run.analyzed_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </div>
        )}
      </div>
    </div>
  );
}