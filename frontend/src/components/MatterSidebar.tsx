import {
  FileText,
  Home,
  LayoutDashboard,
  Settings,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type { ContractPublic } from "../types/api";
import { formatBytes, formatTimestamp } from "../lib/format";
import { BrandMark } from "./ui/BrandMark";

interface MatterSidebarProps {
  contracts: ContractPublic[];
  activePage: "dashboard" | "workspace";
  selectedContractId: string | null;
  onGoLanding: () => void;
  onGoDashboard: () => void;
  onSelectContract: (id: string) => void;
  onDeleteContract: (id: string) => void;
  onOpenSettings: () => void;
  deletingId: string | null;
  workspaceId: string;
  authEnabled: boolean;
  byokActive: boolean;
  mobileOpen: boolean;
  onCloseMobile: () => void;
}

function statusDotClass(status: string): string {
  switch (status) {
    case "processed":
      return "bg-[var(--sev-low-dot)]";
    case "in_progress":
      return "bg-[var(--sev-medium-dot)] animate-pulse";
    case "failed":
      return "bg-[var(--sev-critical-dot)]";
    default:
      return "bg-[var(--ink-subtle)]";
  }
}

export function MatterSidebar({
  contracts,
  activePage,
  selectedContractId,
  onGoLanding,
  onGoDashboard,
  onSelectContract,
  onDeleteContract,
  onOpenSettings,
  deletingId,
  workspaceId,
  authEnabled,
  byokActive,
  mobileOpen,
  onCloseMobile,
}: MatterSidebarProps) {
  const rail = (
    <aside className="flex h-full w-64 flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-chrome)] text-[var(--ink-primary)]">
      {/* Brand Header */}
      <div className="flex h-14 items-center justify-between border-b border-[var(--border-hairline)] px-4">
        <BrandMark
          onClick={() => {
            onGoLanding();
            onCloseMobile();
          }}
        />
        <button
          type="button"
          onClick={onCloseMobile}
          className="rounded-[4px] p-1.5 text-[var(--ink-muted)] hover:bg-[var(--bg-chrome-hover)] lg:hidden"
          aria-label="Close navigation"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Primary Workspace Links */}
      <div className="space-y-1 border-b border-[var(--border-hairline)] p-3">
        <button
          type="button"
          onClick={() => {
            onGoDashboard();
            onCloseMobile();
          }}
          className={`flex w-full items-center gap-2.5 rounded-[4px] px-2.5 py-2 text-xs font-medium transition-colors ${
            activePage === "dashboard"
              ? "bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
              : "text-[var(--ink-secondary)] hover:bg-[var(--bg-chrome-hover)] hover:text-[var(--ink-primary)]"
          }`}
        >
          <LayoutDashboard className="h-3.5 w-3.5" />
          <span>Matter Dashboard</span>
        </button>

        <button
          type="button"
          onClick={() => {
            onGoLanding();
            onCloseMobile();
          }}
          className="flex w-full items-center gap-2.5 rounded-[4px] px-2.5 py-2 text-xs font-medium text-[var(--ink-secondary)] transition-colors hover:bg-[var(--bg-chrome-hover)] hover:text-[var(--ink-primary)]"
        >
          <Home className="h-3.5 w-3.5" />
          <span>Overview &amp; Security</span>
        </button>
      </div>

      {/* Matter Vault List */}
      <div className="flex items-center justify-between px-4 pb-2 pt-3">
        <span className="text-[10px] font-semibold uppercase tracking-[0.1em] text-[var(--ink-muted)]">
          Matter Vault
        </span>
        <span className="font-mono-code tabular-nums text-[11px] text-[var(--ink-subtle)]">
          {contracts.length}
        </span>
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 pb-4" aria-label="Uploaded contracts">
        {contracts.length === 0 ? (
          <div className="mx-1 rounded-[4px] border border-dashed border-[var(--border-strong)] bg-[var(--bg-canvas)]/50 px-3 py-4 text-center">
            <FileText className="mx-auto h-4 w-4 text-[var(--ink-subtle)]" />
            <p className="mt-1.5 text-xs font-medium text-[var(--ink-secondary)]">
              No matters yet
            </p>
            <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
              Upload a document or import a sample from Dashboard.
            </p>
          </div>
        ) : (
          <ul className="space-y-1">
            {contracts.map((contract) => {
              const isSelected =
                activePage === "workspace" && contract.id === selectedContractId;
              const isDeleting = deletingId === contract.id;
              return (
                <li key={contract.id} className="group relative">
                  <button
                    type="button"
                    onClick={() => {
                      onSelectContract(contract.id);
                      onCloseMobile();
                    }}
                    className={`w-full rounded-[4px] border px-2.5 py-2 pr-8 text-left transition-colors ${
                      isSelected
                        ? "border-[var(--border-strong)] bg-[var(--bg-surface)] text-[var(--ink-primary)]"
                        : "border-transparent text-[var(--ink-secondary)] hover:bg-[var(--bg-chrome-hover)] hover:text-[var(--ink-primary)]"
                    }`}
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusDotClass(
                          contract.status,
                        )}`}
                        title={`Status: ${contract.status}`}
                      />
                      <span className="truncate text-xs font-medium">
                        {contract.filename}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center gap-1.5 pl-3.5 text-[10px] text-[var(--ink-muted)] tabular-nums">
                      <span>{formatBytes(contract.size_bytes)}</span>
                      <span>·</span>
                      <span>{formatTimestamp(contract.created_at)}</span>
                    </div>
                  </button>

                  <button
                    type="button"
                    disabled={isDeleting}
                    onClick={(event) => {
                      event.stopPropagation();
                      onDeleteContract(contract.id);
                    }}
                    title="Delete contract"
                    aria-label={`Delete ${contract.filename}`}
                    className="absolute right-1.5 top-2 rounded-[3px] p-1 text-[var(--ink-subtle)] opacity-0 transition-opacity hover:bg-[var(--sev-critical-bg)] hover:text-[var(--sev-critical-ink)] focus:opacity-100 group-hover:opacity-100 disabled:opacity-40"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </nav>

      {/* Footer: Workspace + AI Config */}
      <div className="border-t border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-3.5 py-3">
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--ink-muted)]">
              <span>{authEnabled ? "API Key Scope" : "Workspace"}</span>
              {byokActive && (
                <span className="inline-flex items-center gap-0.5 text-[var(--sev-low-ink)]">
                  <Sparkles className="h-2.5 w-2.5" />
                  AI
                </span>
              )}
            </div>
            <div className="font-mono-code truncate text-[11px] text-[var(--ink-secondary)]">
              {workspaceId}
            </div>
          </div>

          <button
            type="button"
            onClick={onOpenSettings}
            className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            aria-label="Open workspace and AI provider settings"
          >
            <Settings className="h-3.5 w-3.5" />
            <span>Config</span>
          </button>
        </div>
      </div>
    </aside>
  );

  return (
    <>
      <div className="hidden h-full shrink-0 lg:block">{rail}</div>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="animate-fade-in fixed inset-0 bg-[var(--bg-overlay)]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <div className="relative z-10 h-full">{rail}</div>
        </div>
      )}
    </>
  );
}