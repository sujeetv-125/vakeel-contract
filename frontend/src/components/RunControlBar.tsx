import { useState } from "react";
import {
  Check,
  ChevronDown,
  Download,
  FileJson,
  FileText,
  KeyRound,
  Loader2,
  Play,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import type { AnalysisType, EngineName, JobState } from "../types/api";
import { formatEngineLabel } from "../lib/format";
import { type ByokConfig, getProviderPreset } from "../lib/providers";

interface RunControlBarProps {
  availableEngines: EngineName[];
  engine: EngineName;
  onChangeEngine: (engine: EngineName) => void;
  perspective: string;
  onChangePerspective: (value: string) => void;
  selectedTypes: AnalysisType[];
  onToggleType: (type: AnalysisType) => void;
  byok: ByokConfig;
  onOpenSettings: () => void;
  jobState: JobState;
  running: boolean;
  hasAnalysis: boolean;
  exporting: "markdown" | "json" | null;
  onRunAnalysis: () => void;
  onExport: (format: "markdown" | "json") => void;
}

const ALL_SECTIONS: { id: AnalysisType; label: string }[] = [
  { id: "general", label: "Overview" },
  { id: "clauses", label: "Clauses" },
  { id: "risks", label: "Risks" },
  { id: "summary", label: "Summary" },
];

const PERSPECTIVE_PRESETS = [
  { label: "Neutral", value: "" },
  { label: "Client", value: "the Client" },
  { label: "Vendor", value: "the Vendor" },
  { label: "Employee", value: "the Employee" },
  { label: "Receiving Party", value: "the Receiving Party" },
];

export function RunControlBar({
  availableEngines,
  engine,
  onChangeEngine,
  perspective,
  onChangePerspective,
  selectedTypes,
  onToggleType,
  byok,
  onOpenSettings,
  jobState,
  running,
  hasAnalysis,
  exporting,
  onRunAnalysis,
  onExport,
}: RunControlBarProps) {
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showExportMenu, setShowExportMenu] = useState(false);

  const isBusy = running || jobState === "in_progress";
  const byokPreset = getProviderPreset(byok.providerId);

  return (
    <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-chrome)] px-4 py-2.5 sm:px-5">
      <div className="flex flex-wrap items-center gap-2">
        {/* Engine Selector */}
        <div className="flex items-center gap-1.5">
          <label
            htmlFor="vakeel-engine-select"
            className="text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]"
          >
            Engine
          </label>
          <select
            id="vakeel-engine-select"
            value={engine}
            disabled={isBusy}
            onChange={(event) => onChangeEngine(event.target.value as EngineName)}
            className="rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] transition-colors focus:border-[var(--accent-brand)] focus:outline-none disabled:opacity-55"
          >
            {availableEngines.map((eng) => (
              <option key={eng} value={eng}>
                {formatEngineLabel(eng)}
              </option>
            ))}
          </select>
        </div>

        {/* BYOK Status / Quick Provider Trigger */}
        <button
          type="button"
          onClick={onOpenSettings}
          className={`inline-flex items-center gap-1.5 rounded-[4px] border px-2.5 py-1.5 text-xs font-medium transition-colors ${
            byok.active
              ? "border-[var(--sev-low-border)] bg-[var(--sev-low-bg)] text-[var(--sev-low-ink)]"
              : "border-[var(--accent-statute-border)] bg-[var(--accent-statute-bg)] text-[var(--accent-statute)] hover:border-[var(--accent-statute)]"
          }`}
          title={
            byok.active
              ? `Using ${byokPreset.label} (${byok.model}) in memory`
              : "Attach an API key from Gemini, Groq, OpenAI, or OpenRouter for Hybrid AI"
          }
        >
          {byok.active ? (
            <>
              <Sparkles className="h-3.5 w-3.5" />
              <span>{byokPreset.label}</span>
            </>
          ) : (
            <>
              <KeyRound className="h-3.5 w-3.5" />
              <span>Use AI Key</span>
            </>
          )}
        </button>

        {/* Perspective Input */}
        <div className="flex items-center gap-1.5">
          <label
            htmlFor="vakeel-perspective-input"
            className="text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]"
          >
            Perspective
          </label>
          <input
            id="vakeel-perspective-input"
            type="text"
            value={perspective}
            disabled={isBusy}
            maxLength={120}
            onChange={(event) => onChangePerspective(event.target.value)}
            placeholder="Neutral (or e.g. the Vendor)"
            className="w-40 rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-subtle)] transition-colors focus:border-[var(--accent-brand)] focus:outline-none disabled:opacity-55 sm:w-48"
          />
        </div>

        {/* Sections Toggle */}
        <button
          type="button"
          onClick={() => setShowAdvanced((prev) => !prev)}
          aria-expanded={showAdvanced}
          className={`inline-flex items-center gap-1.5 rounded-[4px] border px-2.5 py-1.5 text-xs font-medium transition-colors ${
            showAdvanced
              ? "border-[var(--accent-brand)] bg-[var(--accent-brand-soft)] text-[var(--ink-primary)]"
              : "border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
          }`}
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          <span>Sections ({selectedTypes.length}/4)</span>
        </button>

        {/* Right-aligned Export & Run */}
        <div className="ml-auto flex items-center gap-2">
          {hasAnalysis && (
            <div className="relative">
              <button
                type="button"
                disabled={Boolean(exporting)}
                onClick={() => setShowExportMenu((prev) => !prev)}
                aria-expanded={showExportMenu}
                className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-surface-subtle)] disabled:opacity-55"
              >
                {exporting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                <span>Export</span>
                <ChevronDown className="h-3 w-3 text-[var(--ink-muted)]" />
              </button>

              {showExportMenu && (
                <>
                  <div
                    className="fixed inset-0 z-10"
                    onClick={() => setShowExportMenu(false)}
                    aria-hidden="true"
                  />
                  <div className="animate-fade-in absolute right-0 z-20 mt-1.5 w-52 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-1 shadow-lg">
                    <button
                      type="button"
                      onClick={() => {
                        setShowExportMenu(false);
                        onExport("markdown");
                      }}
                      className="flex w-full items-center gap-2.5 rounded-[4px] px-2.5 py-2 text-left text-xs font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-surface-subtle)]"
                    >
                      <FileText className="h-3.5 w-3.5 text-[var(--accent-brand)]" />
                      <div>
                        <div>Markdown Brief (.md)</div>
                        <div className="text-[10px] font-normal text-[var(--ink-muted)]">
                          Structured legal review brief
                        </div>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setShowExportMenu(false);
                        onExport("json");
                      }}
                      className="flex w-full items-center gap-2.5 rounded-[4px] px-2.5 py-2 text-left text-xs font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-surface-subtle)]"
                    >
                      <FileJson className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                      <div>
                        <div>Structured JSON (.json)</div>
                        <div className="text-[10px] font-normal text-[var(--ink-muted)]">
                          Full schema with char offsets
                        </div>
                      </div>
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

          <button
            type="button"
            disabled={isBusy || selectedTypes.length === 0}
            onClick={onRunAnalysis}
            className="inline-flex items-center gap-1.5 rounded-[4px] bg-[var(--accent-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isBusy ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>Analyzing…</span>
              </>
            ) : (
              <>
                <Play className="h-3.5 w-3.5 fill-current" />
                <span>{hasAnalysis ? "Re-run Analysis" : "Run Analysis"}</span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Expandable Sections & Quick Party Presets */}
      {showAdvanced && (
        <div className="animate-fade-in mt-2.5 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--border-hairline)] pt-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-[11px] font-medium text-[var(--ink-muted)]">
              Sections:
            </span>
            {ALL_SECTIONS.map((sec) => {
              const active = selectedTypes.includes(sec.id);
              return (
                <button
                  key={sec.id}
                  type="button"
                  disabled={isBusy}
                  onClick={() => onToggleType(sec.id)}
                  className={`inline-flex items-center gap-1 rounded-[4px] border px-2 py-1 text-[11px] font-medium transition-colors ${
                    active
                      ? "border-[var(--accent-brand)] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                      : "border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                  }`}
                >
                  {active && <Check className="h-3 w-3" />}
                  {sec.label}
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-[11px] font-medium text-[var(--ink-muted)]">
              Party preset:
            </span>
            {PERSPECTIVE_PRESETS.map((preset) => {
              const isSelected = perspective.trim() === preset.value;
              return (
                <button
                  key={preset.label}
                  type="button"
                  disabled={isBusy}
                  onClick={() => onChangePerspective(preset.value)}
                  className={`rounded-[4px] border px-2 py-0.5 text-[11px] transition-colors ${
                    isSelected
                      ? "border-[var(--accent-brand)] bg-[var(--accent-brand-soft)] font-medium text-[var(--ink-primary)]"
                      : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-muted)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}