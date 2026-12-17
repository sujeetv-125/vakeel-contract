import { useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  RefreshCw,
  Shield,
  Sparkles,
  Unplug,
  X,
} from "lucide-react";
import type { CapabilitiesPublic } from "../types/api";
import { formatEngineLabel } from "../lib/format";
import {
  BYOK_PROVIDERS,
  type ByokConfig,
  type ByokProviderId,
  getProviderPreset,
} from "../lib/providers";

interface SettingsDrawerProps {
  open: boolean;
  onClose: () => void;
  capabilities: CapabilitiesPublic | null;
  workspaceId: string;
  onRotateWorkspace: () => void;
  apiKey: string;
  onChangeApiKey: (value: string) => void;
  byok: ByokConfig;
  onActivateByok: (next: ByokConfig) => void;
  onClearByok: () => void;
}

function isInsecureNonLocalHttp(): boolean {
  try {
    const { protocol, hostname } = window.location;
    if (protocol !== "http:") return false;
    return hostname !== "localhost" && hostname !== "127.0.0.1" && hostname !== "::1";
  } catch {
    return false;
  }
}

export function SettingsDrawer({
  open,
  onClose,
  capabilities,
  workspaceId,
  onRotateWorkspace,
  apiKey,
  onChangeApiKey,
  byok,
  onActivateByok,
  onClearByok,
}: SettingsDrawerProps) {
  const [draftProvider, setDraftProvider] = useState<ByokProviderId>(byok.providerId);
  const [draftModel, setDraftModel] = useState<string>(byok.model);
  const [draftKey, setDraftKey] = useState<string>("");
  const [draftClearAfterRun, setDraftClearAfterRun] = useState<boolean>(byok.clearAfterRun);
  const [showKey, setShowKey] = useState(false);
  const [savedFeedback, setSavedFeedback] = useState(false);

  // Sync on open and wipe draftKey from local component memory on close.
  useEffect(() => {
    if (open) {
      setDraftProvider(byok.providerId);
      setDraftModel(byok.model || getProviderPreset(byok.providerId).defaultModel);
      setDraftKey(byok.apiKey);
      setDraftClearAfterRun(byok.clearAfterRun);
      setShowKey(false);
      setSavedFeedback(false);
    } else {
      setDraftKey("");
      setShowKey(false);
    }
  }, [open, byok]);

  if (!open) return null;

  const preset = getProviderPreset(draftProvider);
  const insecureTransport = isInsecureNonLocalHttp();

  const handleProviderChange = (nextId: ByokProviderId) => {
    setDraftProvider(nextId);
    setDraftModel(getProviderPreset(nextId).defaultModel);
    setSavedFeedback(false);
  };

  const handleActivate = () => {
    const cleanedKey = draftKey.trim();
    const cleanedModel = draftModel.trim() || preset.defaultModel;
    if (!cleanedKey) return;
    onActivateByok({
      active: true,
      providerId: draftProvider,
      apiKey: cleanedKey,
      model: cleanedModel,
      clearAfterRun: draftClearAfterRun,
    });
    setSavedFeedback(true);
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="animate-fade-in fixed inset-0 bg-[var(--bg-overlay)] backdrop-blur-[1px]"
        onClick={onClose}
        aria-hidden="true"
      />

      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        className="animate-drawer-right relative z-10 flex h-full w-full max-w-md flex-col border-l border-[var(--border-hairline)] bg-[var(--bg-canvas)] shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-4">
          <div>
            <h2
              id="settings-title"
              className="font-editorial text-xl font-medium text-[var(--ink-primary)]"
            >
              Workspace &amp; AI Provider
            </h2>
            <p className="text-xs text-[var(--ink-muted)]">
              In-memory BYOK credentials, workspace isolation, and runtime capabilities
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-[4px] p-1.5 text-[var(--ink-muted)] transition-colors hover:bg-[var(--bg-chrome-hover)] hover:text-[var(--ink-primary)]"
            aria-label="Close settings"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {insecureTransport && (
            <div
              role="alert"
              className="rounded-[6px] border border-[var(--sev-critical-border)] bg-[var(--sev-critical-bg)] p-3.5 text-xs text-[var(--sev-critical-ink)]"
            >
              <div className="flex items-center gap-2 font-semibold">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>Unencrypted HTTP Connection</span>
              </div>
              <p className="mt-1 leading-relaxed">
                This page is loaded over plain HTTP on a non-localhost host. Avoid entering
                production API keys until HTTPS is enabled.
              </p>
            </div>
          )}

          {/* BYOK Card */}
          <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]">
                <Sparkles className="h-3.5 w-3.5 text-[var(--accent-brand)]" />
                <span>Bring Your Own AI Key</span>
              </div>
              {byok.active && (
                <span className="inline-flex items-center gap-1 rounded-[3px] border border-[var(--sev-low-border)] bg-[var(--sev-low-bg)] px-2 py-0.5 text-[10px] font-semibold text-[var(--sev-low-ink)]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[var(--sev-low-dot)]" />
                  Active
                </span>
              )}
            </div>

            <div className="mt-2.5 flex items-start gap-2 rounded-[4px] border border-[var(--border-subtle)] bg-[var(--bg-surface-subtle)] p-2.5 text-[11px] leading-relaxed text-[var(--ink-secondary)]">
              <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--accent-brand)]" />
              <span>
                <strong>Zero-persistence guarantee:</strong> Your key stays strictly in browser
                RAM, is never written to{" "}
                <code className="font-mono-code">localStorage</code>,{" "}
                <code className="font-mono-code">sessionStorage</code>, cookies, or MongoDB, and
                is sent only on AI analysis jobs over allowlisted HTTPS provider hosts.
              </span>
            </div>

            <div className="mt-3.5">
              <label
                htmlFor="byok-provider"
                className="block text-[11px] font-medium text-[var(--ink-secondary)]"
              >
                Provider
              </label>
              <select
                id="byok-provider"
                value={draftProvider}
                onChange={(event) =>
                  handleProviderChange(event.target.value as ByokProviderId)
                }
                className="mt-1 w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 py-2 text-xs font-medium text-[var(--ink-primary)] focus:border-[var(--accent-brand)] focus:bg-[var(--bg-surface)] focus:outline-none"
              >
                {BYOK_PROVIDERS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
              <p className="mt-1 text-[11px] text-[var(--ink-muted)]">{preset.keyHint}</p>
            </div>

            <div className="mt-3">
              <label
                htmlFor="byok-model"
                className="block text-[11px] font-medium text-[var(--ink-secondary)]"
              >
                Model ID
              </label>
              <input
                id="byok-model"
                type="text"
                value={draftModel}
                spellCheck={false}
                onChange={(event) => {
                  setDraftModel(event.target.value);
                  setSavedFeedback(false);
                }}
                placeholder={preset.defaultModel}
                className="font-mono-code mt-1 w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-2.5 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--accent-brand)] focus:bg-[var(--bg-surface)] focus:outline-none"
              />
              {preset.suggestedModels.length > 1 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {preset.suggestedModels.map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => {
                        setDraftModel(m);
                        setSavedFeedback(false);
                      }}
                      className={`font-mono-code rounded-[3px] border px-1.5 py-0.5 text-[10px] transition-colors ${
                        draftModel === m
                          ? "border-[var(--accent-brand)] bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                          : "border-[var(--border-hairline)] bg-[var(--bg-canvas)] text-[var(--ink-muted)] hover:border-[var(--border-strong)]"
                      }`}
                    >
                      {m}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="mt-3">
              <label
                htmlFor="vakeel-byok-key"
                className="block text-[11px] font-medium text-[var(--ink-secondary)]"
              >
                API Key
              </label>
              <div className="relative mt-1">
                <input
                  id="vakeel-byok-key"
                  type={showKey ? "text" : "password"}
                  value={draftKey}
                  autoComplete="off"
                  spellCheck={false}
                  data-1p-ignore="true"
                  onChange={(event) => {
                    setDraftKey(event.target.value);
                    setSavedFeedback(false);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && draftKey.trim()) {
                      event.preventDefault();
                      handleActivate();
                    }
                  }}
                  placeholder={preset.keyPlaceholder}
                  className="font-mono-code w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] py-2 pl-3 pr-9 text-xs text-[var(--ink-primary)] focus:border-[var(--accent-brand)] focus:bg-[var(--bg-surface)] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowKey((prev) => !prev)}
                  className="absolute right-2.5 top-2 text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                  aria-label={showKey ? "Hide API key" : "Show API key"}
                >
                  {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>

            <label className="mt-3 flex cursor-pointer items-center gap-2 text-xs text-[var(--ink-secondary)]">
              <input
                type="checkbox"
                checked={draftClearAfterRun}
                onChange={(event) => {
                  setDraftClearAfterRun(event.target.checked);
                  setSavedFeedback(false);
                }}
                className="h-3.5 w-3.5 rounded-[2px] accent-[var(--accent-brand)]"
              />
              <span>Clear key from memory automatically after each run</span>
            </label>

            <div className="mt-4 flex items-center gap-2">
              <button
                type="button"
                disabled={!draftKey.trim()}
                onClick={handleActivate}
                className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-[4px] bg-[var(--accent-brand)] px-3.5 py-2 text-xs font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)] disabled:cursor-not-allowed disabled:opacity-45"
              >
                <Sparkles className="h-3.5 w-3.5" />
                <span>{byok.active ? "Update & Use Hybrid AI" : "Activate Hybrid AI"}</span>
              </button>

              {byok.active && (
                <button
                  type="button"
                  onClick={() => {
                    onClearByok();
                    setDraftKey("");
                    setSavedFeedback(false);
                  }}
                  className="inline-flex items-center gap-1 rounded-[4px] border border-[var(--sev-critical-border)] bg-[var(--sev-critical-bg)] px-3 py-2 text-xs font-medium text-[var(--sev-critical-ink)] transition-opacity hover:opacity-90"
                  title="Disconnect API key and return to offline rules"
                >
                  <Unplug className="h-3.5 w-3.5" />
                  <span>Clear</span>
                </button>
              )}
            </div>

            {savedFeedback && (
              <div className="animate-fade-in mt-3 flex items-center gap-2 rounded-[4px] border border-[var(--sev-low-border)] bg-[var(--sev-low-bg)] px-3 py-2 text-xs text-[var(--sev-low-ink)]">
                <CheckCircle2 className="h-4 w-4 shrink-0" />
                <span>
                  <strong>{preset.label}</strong> connected in memory. Engine switched to{" "}
                  <strong>Hybrid (Rules + LLM)</strong>.
                </span>
              </div>
            )}
          </div>

          {/* Workspace Isolation */}
          <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]">
              <Shield className="h-3.5 w-3.5 text-[var(--accent-brand)]" />
              <span>Workspace Isolation</span>
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
              Your browser sends an isolated <code className="font-mono-code">X-Workspace-ID</code>{" "}
              header hashed with SHA-256 on the server so your contracts stay private to this
              workspace.
            </p>
            <div className="mt-3 flex items-center gap-2">
              <code className="font-mono-code flex-1 truncate rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-2.5 py-1.5 text-xs text-[var(--ink-secondary)]">
                {workspaceId}
              </code>
              <button
                type="button"
                onClick={onRotateWorkspace}
                className="inline-flex items-center gap-1.5 rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-surface-subtle)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                New
              </button>
            </div>
          </div>

          {/* Server API Key (only shown when AUTH_ENABLED=true; memory-only) */}
          {capabilities?.auth_enabled && (
            <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
              <label
                htmlFor="vakeel-server-api-key"
                className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]"
              >
                <KeyRound className="h-3.5 w-3.5 text-[var(--accent-brand)]" />
                <span>Server API Key (X-API-Key)</span>
              </label>
              <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                This deployment enforces API-key authentication. Held strictly in tab memory and
                cleared on refresh.
              </p>
              <input
                id="vakeel-server-api-key"
                type="password"
                autoComplete="off"
                spellCheck={false}
                data-1p-ignore="true"
                value={apiKey}
                onChange={(event) => onChangeApiKey(event.target.value)}
                placeholder="Enter X-API-Key…"
                className="font-mono-code mt-3 w-full rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-canvas)] px-3 py-2 text-xs text-[var(--ink-primary)] focus:border-[var(--accent-brand)] focus:bg-[var(--bg-surface)] focus:outline-none"
              />
            </div>
          )}

          {/* Server Capabilities Telemetry */}
          {capabilities && (
            <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
              <div className="text-xs font-semibold uppercase tracking-[0.08em] text-[var(--ink-primary)]">
                Server Capabilities
              </div>
              <dl className="mt-3 space-y-2 text-xs">
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--ink-muted)]">Version</dt>
                  <dd className="font-mono-code text-[var(--ink-primary)]">
                    v{capabilities.version}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--ink-muted)]">Server Default</dt>
                  <dd className="font-medium text-[var(--ink-primary)]">
                    {formatEngineLabel(capabilities.default_engine)}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--ink-muted)]">Fallback to Rules</dt>
                  <dd className="font-mono-code text-[var(--ink-primary)]">
                    {capabilities.fallback_to_rules ? "enabled" : "disabled"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--ink-muted)]">Upload Bounds</dt>
                  <dd className="font-mono-code text-[var(--ink-primary)]">
                    {capabilities.max_file_size_mb} MB · {capabilities.max_pdf_pages} pages
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--ink-muted)]">Rule Packs</dt>
                  <dd className="font-mono-code text-right text-[var(--ink-primary)]">
                    {capabilities.rule_packs.join(", ") || "—"}
                  </dd>
                </div>
              </dl>
            </div>
          )}
        </div>
      </div>
    </div>
  );
} 