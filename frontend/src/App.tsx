import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  ChevronRight,
  Menu,
  PanelRightClose,
  PanelRightOpen,
  X,
} from "lucide-react";
import { AnalysisWorkspace } from "./components/AnalysisWorkspace";
import { DashboardView } from "./components/DashboardView";
import { DocumentViewer } from "./components/DocumentViewer";
import { LandingPage } from "./components/LandingPage";
import { MatterSidebar } from "./components/MatterSidebar";
import { RunControlBar } from "./components/RunControlBar";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { ThemeToggle } from "./components/ui/BrandMark";
import {
  ApiError,
  type ClientAuthConfig,
  compareAnalysisRuns,
  deleteContract,
  downloadAnalysisExport,
  fetchAnalysis,
  fetchAnalysisRuns,
  fetchAnalysisStatus,
  fetchCapabilities,
  fetchContractContent,
  fetchContracts,
  fetchSamples,
  importSampleContract,
  startAnalysisJob,
  streamAnalysisEvents,
  uploadContractFile,
} from "./lib/api";
import { type ByokConfig, getProviderPreset } from "./lib/providers";
import { useHashRoute } from "./lib/router";
import {
  getOrCreateWorkspaceId,
  getStoredApiKey,
  rotateWorkspaceId,
  setStoredApiKey,
} from "./lib/storage";
import { useTheme } from "./lib/theme";
import type {
  AnalysisComparisonResponse,
  AnalysisPublic,
  AnalysisRunRecord,
  AnalysisStatusPublic,
  AnalysisType,
  CapabilitiesPublic,
  ContractContentPublic,
  ContractPublic,
  EngineName,
  EvidenceSelection,
  SampleContract,
} from "./types/api";

interface BannerNotice {
  kind: "error" | "info";
  message: string;
  requestId?: string | null;
}

const DEFAULT_SECTIONS: AnalysisType[] = ["general", "clauses", "risks", "summary"];

const INITIAL_BYOK: ByokConfig = {
  active: false,
  providerId: "gemini",
  apiKey: "",
  model: "gemini-2.5-flash",
  clearAfterRun: false,
};

export default function App() {
  const { route, navigate } = useHashRoute();
  const { theme, toggleTheme } = useTheme();

  const [workspaceId, setWorkspaceId] = useState<string>(() => getOrCreateWorkspaceId());
  const [apiKey, setApiKey] = useState<string>(() => getStoredApiKey());
  const [byok, setByok] = useState<ByokConfig>(INITIAL_BYOK);

  const selectedContractId = route.page === "workspace" ? route.contractId : null;

  const sessionAuth = useMemo<ClientAuthConfig>(
    () => ({ workspaceId, apiKey }),
    [workspaceId, apiKey],
  );

  const auth = useMemo<ClientAuthConfig>(() => {
    if (!byok.active || !byok.apiKey.trim()) {
      return sessionAuth;
    }
    const preset = getProviderPreset(byok.providerId);
    return {
      workspaceId,
      apiKey,
      llmApiKey: byok.apiKey.trim(),
      llmBaseUrl: preset.baseUrl || undefined,
      llmModel: byok.model.trim() || preset.defaultModel,
    };
  }, [sessionAuth, workspaceId, apiKey, byok]);

  // Platform & Vault state
  const [capabilities, setCapabilities] = useState<CapabilitiesPublic | null>(null);
  const [samples, setSamples] = useState<SampleContract[]>([]);
  const [contracts, setContracts] = useState<ContractPublic[]>([]);

  // Active contract workstation state
  const [content, setContent] = useState<ContractContentPublic | null>(null);
  const [loadingContent, setLoadingContent] = useState(false);
  const [analysis, setAnalysis] = useState<AnalysisPublic | null>(null);
  const [status, setStatus] = useState<AnalysisStatusPublic | null>(null);
  const [runs, setRuns] = useState<AnalysisRunRecord[]>([]);
  const [comparison, setComparison] = useState<AnalysisComparisonResponse | null>(null);
  const [loadingAnalysis, setLoadingAnalysis] = useState(false);

  // Run controls & evidence selection
  const [engine, setEngine] = useState<EngineName>("rules");
  const [perspective, setPerspective] = useState<string>("");
  const [selectedTypes, setSelectedTypes] = useState<AnalysisType[]>(DEFAULT_SECTIONS);
  const [evidence, setEvidence] = useState<EvidenceSelection | null>(null);

  // Busy flags & UI overlays
  const [uploading, setUploading] = useState(false);
  const [importingSampleId, setImportingSampleId] = useState<string | null>(null);
  const [startingJob, setStartingJob] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"markdown" | "json" | null>(null);
  const [notice, setNotice] = useState<BannerNotice | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [showSourcePane, setShowSourcePane] = useState(true);
  const [mobilePane, setMobilePane] = useState<"review" | "source">("review");

  const streamAbortRef = useRef<AbortController | null>(null);

  const availableEngines = useMemo<EngineName[]>(() => {
    const set = new Set<EngineName>(capabilities?.available_engines ?? ["rules"]);
    if (byok.active && byok.apiKey.trim()) {
      const preset = getProviderPreset(byok.providerId);
      set.add("hybrid");
      set.add(preset.engine);
    }
    const order: EngineName[] = ["hybrid", "gemini", "openai_compat", "rules"];
    return order.filter((e) => set.has(e));
  }, [capabilities, byok]);

  const selectedContract = useMemo(
    () => contracts.find((c) => c.id === selectedContractId) ?? null,
    [contracts, selectedContractId],
  );

  const reportError = useCallback((err: unknown, fallback: string) => {
    if (err instanceof ApiError) {
      setNotice({
        kind: "error",
        message: err.message,
        requestId: err.requestId,
      });
      if (err.status === 401) {
        setSettingsOpen(true);
      }
      return;
    }
    if (err instanceof Error && err.name === "AbortError") {
      return;
    }
    setNotice({
      kind: "error",
      message: err instanceof Error ? err.message : fallback,
    });
  }, []);

  const refreshContracts = useCallback(
    async (authOverride?: ClientAuthConfig) => {
      const activeAuth = authOverride ?? sessionAuth;
      try {
        const res = await fetchContracts(activeAuth);
        setContracts(res.contracts);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setContracts([]);
          setNotice({
            kind: "error",
            message: "API key required. Open Config to enter your X-API-Key.",
            requestId: err.requestId,
          });
          setSettingsOpen(true);
        } else {
          reportError(err, "Could not load contract list.");
        }
      }
    },
    [sessionAuth, reportError],
  );

  useEffect(() => {
    let cancelled = false;

    async function init() {
      try {
        const [caps, sampleRes] = await Promise.all([
          fetchCapabilities(sessionAuth),
          fetchSamples(sessionAuth),
        ]);
        if (cancelled) return;
        setCapabilities(caps);
        setSamples(sampleRes.samples);
        if (caps.available_engines.includes(caps.default_engine as EngineName)) {
          setEngine(caps.default_engine as EngineName);
        } else if (caps.available_engines[0]) {
          setEngine(caps.available_engines[0]);
        }
      } catch (err) {
        if (!cancelled) {
          reportError(err, "Could not connect to the Vakeel backend API.");
        }
      }

      if (!cancelled) {
        await refreshContracts(sessionAuth);
      }
    }

    void init();
    return () => {
      cancelled = true;
    };
  }, [sessionAuth, refreshContracts, reportError]);

  const loadAnalysisBundle = useCallback(
    async (contractId: string) => {
      setLoadingAnalysis(true);
      try {
        const [analysisRes, statusRes, runsRes] = await Promise.all([
          fetchAnalysis(contractId, sessionAuth),
          fetchAnalysisStatus(contractId, sessionAuth),
          fetchAnalysisRuns(contractId, sessionAuth),
        ]);
        setAnalysis(analysisRes);
        setStatus(statusRes);
        setRuns(runsRes.runs);
        return statusRes;
      } catch (err) {
        reportError(err, "Could not load contract analysis.");
        return null;
      } finally {
        setLoadingAnalysis(false);
      }
    },
    [sessionAuth, reportError],
  );

  const subscribeToEvents = useCallback(
    async (contractId: string) => {
      streamAbortRef.current?.abort();
      const controller = new AbortController();
      streamAbortRef.current = controller;

      try {
        const finalStatus = await streamAnalysisEvents(
          contractId,
          sessionAuth,
          {
            onStatus: (nextStatus) => {
              setStatus(nextStatus);
            },
            onTimeout: () => {
              setNotice({
                kind: "info",
                message: "Live stream timed out; checking latest job status…",
              });
            },
          },
          controller.signal,
        );

        if (controller.signal.aborted) return;

        if (finalStatus && finalStatus.state !== "in_progress") {
          await Promise.all([loadAnalysisBundle(contractId), refreshContracts()]);
        } else {
          const polled = await fetchAnalysisStatus(contractId, sessionAuth);
          setStatus(polled);
          if (polled.state !== "in_progress") {
            await Promise.all([loadAnalysisBundle(contractId), refreshContracts()]);
          }
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          reportError(err, "Lost connection while streaming analysis progress.");
        }
      }
    },
    [sessionAuth, loadAnalysisBundle, refreshContracts, reportError],
  );

  useEffect(() => {
    streamAbortRef.current?.abort();
    setEvidence(null);
    setComparison(null);

    if (!selectedContractId) {
      setContent(null);
      setAnalysis(null);
      setStatus(null);
      setRuns([]);
      return;
    }

    let cancelled = false;
    const contractId = selectedContractId;

    async function loadSelected() {
      setLoadingContent(true);
      try {
        const [docContent, currentStatus] = await Promise.all([
          fetchContractContent(contractId, sessionAuth),
          loadAnalysisBundle(contractId),
        ]);
        if (cancelled) return;
        setContent(docContent);
        if (currentStatus?.state === "in_progress") {
          void subscribeToEvents(contractId);
        }
      } catch (err) {
        if (!cancelled) {
          reportError(err, "Could not load contract content.");
        }
      } finally {
        if (!cancelled) {
          setLoadingContent(false);
        }
      }
    }

    void loadSelected();
    return () => {
      cancelled = true;
      streamAbortRef.current?.abort();
    };
  }, [selectedContractId, sessionAuth, loadAnalysisBundle, reportError, subscribeToEvents]);

  const fallbackServerEngine = useCallback((): EngineName => {
    const serverEngines = capabilities?.available_engines ?? ["rules"];
    if (
      capabilities &&
      serverEngines.includes(capabilities.default_engine as EngineName)
    ) {
      return capabilities.default_engine as EngineName;
    }
    return "rules";
  }, [capabilities]);

  const triggerJob = useCallback(
    async (
      contractId: string,
      opts?: { perspective?: string; engine?: EngineName; types?: AnalysisType[] },
    ) => {
      setStartingJob(true);
      setNotice(null);
      const chosenEngine = opts?.engine ?? engine;
      try {
        await startAnalysisJob(
          contractId,
          {
            engine: chosenEngine,
            perspective: opts?.perspective !== undefined ? opts.perspective : perspective,
            types: opts?.types ?? selectedTypes,
          },
          auth,
        );

        // If user enabled auto-clear after run, wipe key from browser RAM right after dispatch.
        if (chosenEngine !== "rules" && byok.active && byok.clearAfterRun) {
          setByok(INITIAL_BYOK);
          setEngine(fallbackServerEngine());
          setNotice({
            kind: "info",
            message:
              "AI job dispatched. Your API key was automatically cleared from browser memory.",
          });
        }

        setStatus((prev) => ({
          contract_id: contractId,
          state: "in_progress",
          failure: null,
          last_run: prev?.last_run ?? null,
        }));
        await refreshContracts();
        void subscribeToEvents(contractId);
      } catch (err) {
        reportError(err, "Could not start analysis job.");
      } finally {
        setStartingJob(false);
      }
    },
    [
      auth,
      byok.active,
      byok.clearAfterRun,
      engine,
      fallbackServerEngine,
      perspective,
      refreshContracts,
      reportError,
      selectedTypes,
      subscribeToEvents,
    ],
  );

  const handleActivateByok = (next: ByokConfig) => {
    setByok(next);
    setEngine("hybrid");
    const preset = getProviderPreset(next.providerId);
    setNotice({
      kind: "info",
      message: `${preset.label} (${next.model}) connected in browser memory. Engine set to Hybrid (Rules + LLM).`,
    });
  };

  const handleClearByok = () => {
    setByok(INITIAL_BYOK);
    setEngine(fallbackServerEngine());
    setNotice({
      kind: "info",
      message: "Cleared custom API key and returned to server default engine.",
    });
  };

  const handleUploadFile = async (file: File) => {
    setUploading(true);
    setNotice(null);
    try {
      const uploaded = await uploadContractFile(file, sessionAuth);
      await refreshContracts();
      navigate({ page: "workspace", contractId: uploaded.contract_id });
      if (uploaded.duplicate) {
        setNotice({
          kind: "info",
          message:
            "Identical document already exists in this workspace; opened existing matter.",
        });
      }
    } catch (err) {
      reportError(err, "Could not upload contract.");
    } finally {
      setUploading(false);
    }
  };

  const handleImportSample = async (sample: SampleContract) => {
    setImportingSampleId(sample.id);
    setNotice(null);
    try {
      const imported = await importSampleContract(sample.id, sessionAuth);
      setPerspective(sample.recommended_perspective);
      await refreshContracts();
      navigate({ page: "workspace", contractId: imported.contract_id });

      if (imported.status !== "processed") {
        await triggerJob(imported.contract_id, {
          perspective: sample.recommended_perspective,
          engine,
          types: DEFAULT_SECTIONS,
        });
      }
    } catch (err) {
      reportError(err, "Could not load sample contract.");
    } finally {
      setImportingSampleId(null);
    }
  };

  const handleDeleteContract = async (contractId: string) => {
    setDeletingId(contractId);
    setNotice(null);
    try {
      await deleteContract(contractId, sessionAuth);
      if (selectedContractId === contractId) {
        navigate({ page: "dashboard" });
      }
      await refreshContracts();
    } catch (err) {
      reportError(err, "Could not delete contract.");
    } finally {
      setDeletingId(null);
    }
  };

  const handleToggleSection = (type: AnalysisType) => {
    setSelectedTypes((prev) =>
      prev.includes(type) ? prev.filter((item) => item !== type) : [...prev, type],
    );
  };

  const handleCompareRuns = async (runA: string, runB: string) => {
    if (!selectedContractId) return;
    setComparing(true);
    setNotice(null);
    try {
      const diff = await compareAnalysisRuns(selectedContractId, runA, runB, sessionAuth);
      setComparison(diff);
    } catch (err) {
      reportError(err, "Could not compare analysis runs.");
    } finally {
      setComparing(false);
    }
  };

  const handleExport = async (format: "markdown" | "json") => {
    if (!selectedContractId) return;
    setExporting(format);
    setNotice(null);
    try {
      await downloadAnalysisExport(selectedContractId, format, sessionAuth);
    } catch (err) {
      reportError(err, "Could not export contract review.");
    } finally {
      setExporting(null);
    }
  };

  const handleSelectEvidence = (selection: EvidenceSelection) => {
    setEvidence(selection);
    setShowSourcePane(true);
    setMobilePane("source");
  };

  const handleRotateWorkspace = () => {
    const fresh = rotateWorkspaceId();
    setWorkspaceId(fresh);
    setContracts([]);
    if (route.page === "workspace") {
      navigate({ page: "dashboard" });
    }
    setNotice({
      kind: "info",
      message: "Switched to a fresh isolated workspace.",
    });
  };

  const handleApiKeyChange = (value: string) => {
    setApiKey(value);
    setStoredApiKey(value);
  };

  const settingsDrawer = (
    <SettingsDrawer
      open={settingsOpen}
      onClose={() => setSettingsOpen(false)}
      capabilities={capabilities}
      workspaceId={workspaceId}
      onRotateWorkspace={handleRotateWorkspace}
      apiKey={apiKey}
      onChangeApiKey={handleApiKeyChange}
      byok={byok}
      onActivateByok={handleActivateByok}
      onClearByok={handleClearByok}
    />
  );

  // Page 1: Standalone Product Landing Page (#/)
  if (route.page === "landing") {
    return (
      <>
        {notice && (
          <div
            role="alert"
            className={`flex items-center justify-between gap-3 border-b px-5 py-2.5 text-xs ${
              notice.kind === "error"
                ? "border-[var(--sev-critical-border)] bg-[var(--sev-critical-bg)] text-[var(--sev-critical-ink)]"
                : "border-[var(--border-hairline)] bg-[var(--bg-chrome)] text-[var(--ink-secondary)]"
            }`}
          >
            <div className="flex min-w-0 items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span className="truncate">{notice.message}</span>
            </div>
            <button
              type="button"
              onClick={() => setNotice(null)}
              aria-label="Dismiss message"
              className="shrink-0 rounded-[3px] p-0.5 hover:opacity-75"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
        <LandingPage
          capabilities={capabilities}
          samples={samples}
          byok={byok}
          theme={theme}
          onToggleTheme={toggleTheme}
          importingSampleId={importingSampleId}
          onOpenDashboard={() => {
            setNotice(null);
            navigate({ page: "dashboard" });
          }}
          onImportSample={handleImportSample}
          onOpenSettings={() => setSettingsOpen(true)}
        />
        {settingsDrawer}
      </>
    );
  }

  // Pages 2 & 3: Persistent App Shell (Dashboard & Split-Screen Contract Workspace)
  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      <MatterSidebar
        contracts={contracts}
        activePage={route.page}
        selectedContractId={selectedContractId}
        onGoLanding={() => {
          setNotice(null);
          navigate({ page: "landing" });
        }}
        onGoDashboard={() => {
          setNotice(null);
          navigate({ page: "dashboard" });
        }}
        onSelectContract={(id) => {
          setNotice(null);
          navigate({ page: "workspace", contractId: id });
        }}
        onDeleteContract={(id) => void handleDeleteContract(id)}
        onOpenSettings={() => setSettingsOpen(true)}
        deletingId={deletingId}
        workspaceId={workspaceId}
        authEnabled={Boolean(capabilities?.auth_enabled)}
        byokActive={byok.active}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {/* Top Application Header */}
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 sm:px-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              className="rounded-[4px] p-1.5 text-[var(--ink-secondary)] hover:bg-[var(--bg-chrome-hover)] lg:hidden"
              aria-label="Open matter navigation"
            >
              <Menu className="h-5 w-5" />
            </button>

            {route.page === "workspace" ? (
              <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-xs">
                <button
                  type="button"
                  onClick={() => navigate({ page: "dashboard" })}
                  className="shrink-0 font-medium text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                >
                  Dashboard
                </button>
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--ink-subtle)]" />
                <h1 className="font-editorial truncate text-base font-medium text-[var(--ink-primary)] sm:text-lg">
                  {selectedContract?.filename ?? content?.filename ?? "Contract Review"}
                </h1>
              </nav>
            ) : (
              <span className="text-xs font-semibold uppercase tracking-[0.1em] text-[var(--ink-muted)]">
                Workspace Dashboard
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {route.page === "workspace" && (
              <>
                <div className="flex rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-chrome)] p-0.5 xl:hidden">
                  <button
                    type="button"
                    onClick={() => setMobilePane("review")}
                    className={`rounded-[3px] px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      mobilePane === "review"
                        ? "bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                        : "text-[var(--ink-muted)]"
                    }`}
                  >
                    Review
                  </button>
                  <button
                    type="button"
                    onClick={() => setMobilePane("source")}
                    className={`inline-flex items-center gap-1 rounded-[3px] px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      mobilePane === "source"
                        ? "bg-[var(--accent-brand)] text-[var(--accent-brand-ink)]"
                        : "text-[var(--ink-muted)]"
                    }`}
                  >
                    <BookOpen className="h-3 w-3" />
                    Source
                  </button>
                </div>

                <button
                  type="button"
                  onClick={() => setShowSourcePane((prev) => !prev)}
                  className="hidden items-center gap-1.5 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] xl:inline-flex"
                >
                  {showSourcePane ? (
                    <>
                      <PanelRightClose className="h-3.5 w-3.5" />
                      <span>Hide Source</span>
                    </>
                  ) : (
                    <>
                      <PanelRightOpen className="h-3.5 w-3.5" />
                      <span>Show Source</span>
                    </>
                  )}
                </button>
              </>
            )}

            <ThemeToggle theme={theme} onToggle={toggleTheme} />

            <span className="hidden rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2.5 py-1 text-[10px] font-medium text-[var(--ink-muted)] md:inline-block">
              Informational review · Not legal advice
            </span>
          </div>
        </header>

        {/* Diagnostic Notice Banner */}
        {notice && (
          <div
            role="alert"
            className={`animate-fade-in flex items-center justify-between gap-3 border-b px-4 py-2 text-xs sm:px-5 ${
              notice.kind === "error"
                ? "border-[var(--sev-critical-border)] bg-[var(--sev-critical-bg)] text-[var(--sev-critical-ink)]"
                : "border-[var(--border-hairline)] bg-[var(--bg-chrome)] text-[var(--ink-secondary)]"
            }`}
          >
            <div className="flex min-w-0 items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span className="truncate">{notice.message}</span>
              {notice.requestId && (
                <span className="font-mono-code hidden shrink-0 rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px] sm:inline">
                  req:{notice.requestId.slice(0, 10)}
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="shrink-0 rounded-[3px] p-0.5 hover:opacity-75"
              aria-label="Dismiss message"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Active View */}
        {route.page === "dashboard" ? (
          <main className="flex-1 overflow-y-auto">
            <DashboardView
              capabilities={capabilities}
              contracts={contracts}
              samples={samples}
              byok={byok}
              uploading={uploading}
              importingSampleId={importingSampleId}
              deletingId={deletingId}
              onUploadFile={handleUploadFile}
              onImportSample={handleImportSample}
              onOpenContract={(id) => {
                setNotice(null);
                navigate({ page: "workspace", contractId: id });
              }}
              onDeleteContract={(id) => void handleDeleteContract(id)}
              onOpenSettings={() => setSettingsOpen(true)}
            />
          </main>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <RunControlBar
              availableEngines={availableEngines}
              engine={engine}
              onChangeEngine={setEngine}
              perspective={perspective}
              onChangePerspective={setPerspective}
              selectedTypes={selectedTypes}
              onToggleType={handleToggleSection}
              byok={byok}
              onOpenSettings={() => setSettingsOpen(true)}
              jobState={status?.state ?? "idle"}
              running={startingJob}
              hasAnalysis={Boolean(analysis)}
              exporting={exporting}
              onRunAnalysis={() => selectedContractId && void triggerJob(selectedContractId)}
              onExport={(fmt) => void handleExport(fmt)}
            />

            <div className="flex min-h-0 flex-1 overflow-hidden">
              <main
                className={`min-w-0 flex-1 overflow-hidden ${
                  mobilePane === "source" ? "hidden xl:block" : "block"
                }`}
              >
                <AnalysisWorkspace
                  analysis={analysis}
                  status={status}
                  runs={runs}
                  comparison={comparison}
                  comparing={comparing}
                  loadingAnalysis={loadingAnalysis}
                  activeEvidenceId={evidence?.id ?? null}
                  onSelectEvidence={handleSelectEvidence}
                  onCompareRuns={(a, b) => void handleCompareRuns(a, b)}
                  onQuickRun={() => selectedContractId && void triggerJob(selectedContractId)}
                />
              </main>

              {showSourcePane && (
                <div
                  className={`min-h-0 shrink-0 overflow-hidden ${
                    mobilePane === "source"
                      ? "w-full xl:w-[47%]"
                      : "hidden xl:block xl:w-[47%]"
                  }`}
                >
                  <DocumentViewer
                    content={content}
                    loading={loadingContent}
                    clauses={analysis?.clauses?.clauses ?? []}
                    selection={evidence}
                    onSelectEvidence={handleSelectEvidence}
                    onClearSelection={() => setEvidence(null)}
                  />
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {settingsDrawer}
    </div>
  );
}