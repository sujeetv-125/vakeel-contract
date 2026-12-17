import { useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  FileText,
  FileUp,
  KeyRound,
  Loader2,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type {
  CapabilitiesPublic,
  ContractPublic,
  SampleContract,
} from "../types/api";
import { formatBytes, formatEngineLabel, formatTimestamp } from "../lib/format";
import { type ByokConfig, getProviderPreset } from "../lib/providers";
import { ProportionalBar } from "./ui/ProportionalBar";

interface DashboardViewProps {
  capabilities: CapabilitiesPublic | null;
  contracts: ContractPublic[];
  samples: SampleContract[];
  byok: ByokConfig;
  uploading: boolean;
  importingSampleId: string | null;
  deletingId: string | null;
  onUploadFile: (file: File) => Promise<void>;
  onImportSample: (sample: SampleContract) => Promise<void>;
  onOpenContract: (id: string) => void;
  onDeleteContract: (id: string) => void;
  onOpenSettings: () => void;
}

type StatusFilter = "all" | "processed" | "uploaded" | "in_progress" | "failed";

function statusBadgeStyle(status: string): { label: string; cls: string; dot: string } {
  switch (status) {
    case "processed":
      return {
        label: "Analyzed",
        cls: "border-[var(--sev-low-border)] bg-[var(--sev-low-bg)] text-[var(--sev-low-ink)]",
        dot: "bg-[var(--sev-low-dot)]",
      };
    case "in_progress":
      return {
        label: "In Progress",
        cls: "border-[var(--sev-medium-border)] bg-[var(--sev-medium-bg)] text-[var(--sev-medium-ink)]",
        dot: "bg-[var(--sev-medium-dot)] animate-pulse",
      };
    case "failed":
      return {
        label: "Failed",
        cls: "border-[var(--sev-critical-border)] bg-[var(--sev-critical-bg)] text-[var(--sev-critical-ink)]",
        dot: "bg-[var(--sev-critical-dot)]",
      };
    default:
      return {
        label: "Ready",
        cls: "border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] text-[var(--ink-secondary)]",
        dot: "bg-[var(--ink-subtle)]",
      };
  }
}

export function DashboardView({
  capabilities,
  contracts,
  samples,
  byok,
  uploading,
  importingSampleId,
  deletingId,
  onUploadFile,
  onImportSample,
  onOpenContract,
  onDeleteContract,
  onOpenSettings,
}: DashboardViewProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");

  const counts = useMemo(() => {
    const map = { processed: 0, uploaded: 0, in_progress: 0, failed: 0 };
    for (const c of contracts) {
      if (c.status === "processed") map.processed += 1;
      else if (c.status === "in_progress") map.in_progress += 1;
      else if (c.status === "failed") map.failed += 1;
      else map.uploaded += 1;
    }
    return map;
  }, [contracts]);

  const filteredContracts = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return contracts.filter((c) => {
      if (statusFilter !== "all") {
        const normalized =
          c.status === "processed" || c.status === "in_progress" || c.status === "failed"
            ? c.status
            : "uploaded";
        if (normalized !== statusFilter) return false;
      }
      if (needle && !c.filename.toLowerCase().includes(needle)) {
        return false;
      }
      return true;
    });
  }, [contracts, query, statusFilter]);

  const acceptList = capabilities?.allowed_extensions.join(",") ?? ".pdf,.docx,.txt";
  const maxMb = capabilities?.max_file_size_mb ?? 10;
  const activePreset = getProviderPreset(byok.providerId);

  const handleFiles = async (fileList: FileList | null) => {
    const file = fileList?.[0];
    if (!file) return;
    await onUploadFile(file);
    if (inputRef.current) inputRef.current.value = "";
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 px-5 py-7 sm:px-8">
      {/* Page Title */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-editorial text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
            Matter Dashboard
          </h1>
          <p className="mt-1 text-xs text-[var(--ink-muted)]">
            Manage uploaded contracts, track analysis coverage, and launch evidence-grounded reviews.
          </p>
        </div>

        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          disabled={uploading}
          className="inline-flex items-center gap-2 rounded-[4px] bg-[var(--accent-brand)] px-4 py-2 text-xs font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)] disabled:opacity-60"
        >
          {uploading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <FileUp className="h-3.5 w-3.5" />
          )}
          <span>Upload Contract</span>
        </button>
      </div>

      {/* Real Operational Summary Row (Zero Synthetic Numbers) */}
      <section
        aria-label="Workspace portfolio summary"
        className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4"
      >
        <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
          <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
            Matters in Workspace
          </div>
          <div className="font-mono-code tabular-nums mt-2 text-2xl font-semibold text-[var(--ink-primary)]">
            {contracts.length}
          </div>
          <div className="mt-1 text-[11px] text-[var(--ink-muted)]">
            Deduplicated by SHA-256 hash
          </div>
        </div>

        <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
          <div className="flex items-baseline justify-between">
            <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              Analysis Coverage
            </span>
            <span className="font-mono-code tabular-nums text-xs font-medium text-[var(--ink-primary)]">
              {counts.processed}/{contracts.length}
            </span>
          </div>
          <div className="mt-3">
            <ProportionalBar
              ariaLabel="Contract analysis status distribution"
              height={7}
              segments={[
                {
                  id: "processed",
                  label: "Analyzed",
                  count: counts.processed,
                  color: "var(--sev-low-dot)",
                },
                {
                  id: "in_progress",
                  label: "In Progress",
                  count: counts.in_progress,
                  color: "var(--sev-medium-dot)",
                },
                {
                  id: "uploaded",
                  label: "Ready",
                  count: counts.uploaded,
                  color: "var(--border-strong)",
                },
                {
                  id: "failed",
                  label: "Failed",
                  count: counts.failed,
                  color: "var(--sev-critical-dot)",
                },
              ]}
            />
          </div>
          <div className="mt-2.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--ink-muted)] tabular-nums">
            <span>{counts.processed} analyzed</span>
            <span>{counts.uploaded} ready</span>
            {counts.in_progress > 0 && <span>{counts.in_progress} running</span>}
            {counts.failed > 0 && <span>{counts.failed} failed</span>}
          </div>
        </div>

        <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              Active Engine
            </span>
            {byok.active ? (
              <Sparkles className="h-3.5 w-3.5 text-[var(--sev-low-ink)]" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent-brand)]" />
            )}
          </div>
          <div className="mt-2 truncate text-sm font-semibold text-[var(--ink-primary)]">
            {byok.active
              ? `Hybrid · ${activePreset.label}`
              : formatEngineLabel(capabilities?.default_engine ?? "rules")}
          </div>
          <div className="mt-1 truncate font-mono-code text-[11px] text-[var(--ink-muted)]">
            {byok.active
              ? byok.model
              : capabilities?.rule_packs.join(" · ") || "core + in rules"}
          </div>
        </div>

        <div className="flex flex-col justify-between rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              AI &amp; Privacy Posture
            </div>
            <div className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
              {byok.active
                ? "Your API key is active in browser RAM only (never stored)."
                : "Offline rules active. Add any LLM API key for semantic Hybrid verification."}
            </div>
          </div>
          <button
            type="button"
            onClick={onOpenSettings}
            className="mt-2.5 inline-flex w-fit items-center gap-1.5 text-xs font-medium text-[var(--accent-brand)] hover:underline"
          >
            <KeyRound className="h-3.5 w-3.5" />
            <span>{byok.active ? "Manage AI Provider" : "Connect AI API Key"}</span>
          </button>
        </div>
      </section>

      {/* Intake Dropzone + Instant Demo Matters */}
      <section className="grid gap-5 lg:grid-cols-12">
        {/* Upload Dropzone */}
        <div className="lg:col-span-5">
          <div
            role="button"
            tabIndex={0}
            onClick={() => !uploading && inputRef.current?.click()}
            onKeyDown={(event) => {
              if ((event.key === "Enter" || event.key === " ") && !uploading) {
                event.preventDefault();
                inputRef.current?.click();
              }
            }}
            onDragOver={(event) => {
              event.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragActive(false);
              if (!uploading) void handleFiles(event.dataTransfer.files);
            }}
            className={`flex h-full cursor-pointer flex-col justify-between rounded-[6px] border border-dashed p-5 transition-colors ${
              dragActive
                ? "border-[var(--accent-brand)] bg-[var(--accent-brand-soft)]"
                : "border-[var(--border-strong)] bg-[var(--bg-surface)] hover:border-[var(--accent-brand)]"
            }`}
          >
            <input
              ref={inputRef}
              type="file"
              accept={acceptList}
              className="hidden"
              onChange={(event) => void handleFiles(event.target.files)}
              aria-label="Upload contract document"
            />

            <div>
              <div className="flex items-center gap-2.5">
                <span className="flex h-9 w-9 items-center justify-center rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] text-[var(--ink-primary)]">
                  {uploading ? (
                    <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-brand)]" />
                  ) : (
                    <FileUp className="h-4 w-4" />
                  )}
                </span>
                <div>
                  <div className="text-sm font-semibold text-[var(--ink-primary)]">
                    {uploading ? "Verifying signature & extracting text…" : "Upload a Contract"}
                  </div>
                  <div className="text-xs text-[var(--ink-muted)]">
                    Drag &amp; drop or browse · PDF, DOCX, TXT up to {maxMb} MB
                  </div>
                </div>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1.5 border-t border-[var(--border-subtle)] pt-3 text-[11px] text-[var(--ink-muted)]">
              <span className="inline-flex items-center gap-1">
                <CheckCircle2 className="h-3 w-3 text-[var(--sev-low-ink)]" />
                Magic-byte &amp; XXE checked
              </span>
              <span className="inline-flex items-center gap-1">
                <CheckCircle2 className="h-3 w-3 text-[var(--sev-low-ink)]" />
                Original file not kept on disk
              </span>
            </div>
          </div>
        </div>

        {/* One-Click Demo Samples */}
        <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 lg:col-span-7">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[var(--ink-primary)]">
                Curated Sample Matters
              </h2>
              <p className="text-[11px] text-[var(--ink-muted)]">
                Import and run an immediate analysis without uploading a file.
              </p>
            </div>
          </div>

          <div className="mt-3 grid gap-2.5 sm:grid-cols-3">
            {samples.map((sample) => {
              const isBusy = importingSampleId === sample.id;
              return (
                <button
                  key={sample.id}
                  type="button"
                  disabled={Boolean(importingSampleId) || uploading}
                  onClick={() => void onImportSample(sample)}
                  className="group flex flex-col justify-between rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3 text-left transition-colors hover:border-[var(--accent-brand)] hover:bg-[var(--bg-surface-hover)] disabled:opacity-60"
                >
                  <div>
                    <div className="flex items-center justify-between gap-1">
                      <span className="font-mono-code text-[10px] uppercase text-[var(--ink-muted)]">
                        {sample.jurisdiction.split("(")[0].trim()}
                      </span>
                      {isBusy ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent-brand)]" />
                      ) : (
                        <ArrowRight className="h-3.5 w-3.5 text-[var(--ink-subtle)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent-brand)]" />
                      )}
                    </div>
                    <div className="mt-1.5 text-xs font-semibold leading-snug text-[var(--ink-primary)]">
                      {sample.title}
                    </div>
                  </div>
                  <div className="mt-2 truncate text-[10px] text-[var(--ink-muted)]">
                    {sample.highlights.slice(0, 2).join(" · ")}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* Operational Matter Table */}
      <section className="overflow-hidden rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
        {/* Table Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-hairline)] px-4 py-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: "all", label: "All", count: contracts.length },
                { id: "processed", label: "Analyzed", count: counts.processed },
                { id: "uploaded", label: "Ready", count: counts.uploaded },
                { id: "in_progress", label: "Running", count: counts.in_progress },
                { id: "failed", label: "Failed", count: counts.failed },
              ] as const
            ).map((tab) => {
              if (tab.id !== "all" && tab.count === 0) return null;
              const active = statusFilter === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setStatusFilter(tab.id)}
                  className={`inline-flex items-center gap-1.5 rounded-[4px] border px-2.5 py-1 text-xs font-medium transition-colors ${
                    active
                      ? "border-[var(--accent-brand)] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                      : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <span>{tab.label}</span>
                  <span className="font-mono-code tabular-nums text-[10px] opacity-80">
                    {tab.count}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="relative w-full sm:w-60">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--ink-subtle)]" />
            <input
              type="text"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Filter matters by filename…"
              aria-label="Filter matters by filename"
              className="w-full rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] py-1.5 pl-8 pr-7 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-subtle)] focus:border-[var(--accent-brand)] focus:bg-[var(--bg-surface)] focus:outline-none"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery("")}
                aria-label="Clear filter"
                className="absolute right-2 top-2 text-[var(--ink-subtle)] hover:text-[var(--ink-primary)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Table Content */}
        {filteredContracts.length === 0 ? (
          <div className="px-6 py-12 text-center">
            <FileText className="mx-auto h-6 w-6 text-[var(--ink-subtle)]" />
            <p className="mt-2.5 text-sm font-medium text-[var(--ink-primary)]">
              {contracts.length === 0
                ? "No contracts in this workspace yet"
                : "No contracts match your filter"}
            </p>
            <p className="mt-1 text-xs text-[var(--ink-muted)]">
              {contracts.length === 0
                ? "Upload a PDF, DOCX, or TXT file above, or click one of the curated sample matters."
                : "Try clearing the search query or switching status tabs."}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] text-[11px] font-semibold uppercase tracking-[0.04em] text-[var(--ink-muted)]">
                  <th className="px-4 py-2.5">Contract / Matter</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Size</th>
                  <th className="px-4 py-2.5">Uploaded</th>
                  <th className="px-4 py-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {filteredContracts.map((contract) => {
                  const badge = statusBadgeStyle(contract.status);
                  const isDeleting = deletingId === contract.id;
                  return (
                    <tr
                      key={contract.id}
                      onClick={() => onOpenContract(contract.id)}
                      className="cursor-pointer transition-colors hover:bg-[var(--bg-surface-hover)]"
                    >
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-2.5">
                          <FileText className="h-4 w-4 shrink-0 text-[var(--ink-muted)]" />
                          <div className="min-w-0">
                            <div className="truncate font-medium text-[var(--ink-primary)]">
                              {contract.filename}
                            </div>
                            {contract.sha256 && (
                              <div className="font-mono-code text-[10px] text-[var(--ink-subtle)]">
                                sha256:{contract.sha256.slice(0, 12)}
                              </div>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex items-center gap-1.5 rounded-[3px] border px-2 py-0.5 text-[11px] font-medium ${badge.cls}`}
                        >
                          <span className={`h-1.5 w-1.5 rounded-full ${badge.dot}`} />
                          {badge.label}
                        </span>
                      </td>
                      <td className="font-mono-code tabular-nums px-4 py-3 text-[var(--ink-secondary)]">
                        {formatBytes(contract.size_bytes)}
                      </td>
                      <td className="tabular-nums px-4 py-3 text-[var(--ink-muted)]">
                        {formatTimestamp(contract.created_at)}
                      </td>
                      <td
                        className="px-4 py-3 text-right"
                        onClick={(event) => event.stopPropagation()}
                      >
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onOpenContract(contract.id)}
                            className="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-primary)] transition-colors hover:border-[var(--accent-brand)] hover:text-[var(--accent-brand)]"
                          >
                            Review
                          </button>
                          <button
                            type="button"
                            disabled={isDeleting}
                            onClick={() => onDeleteContract(contract.id)}
                            aria-label={`Delete ${contract.filename}`}
                            title="Permanently delete contract, analysis, and run history"
                            className="rounded-[4px] p-1.5 text-[var(--ink-subtle)] transition-colors hover:bg-[var(--sev-critical-bg)] hover:text-[var(--sev-critical-ink)] disabled:opacity-40"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}