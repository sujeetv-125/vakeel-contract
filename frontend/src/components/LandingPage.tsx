import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  Database,
  FileSearch,
  GitCompare,
  KeyRound,
  Loader2,
  Lock,
  Scale,
  Server,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { CapabilitiesPublic, SampleContract } from "../types/api";
import type { ByokConfig } from "../lib/providers";
import type { ThemeMode } from "../lib/theme";
import { BrandMark, ThemeToggle } from "./ui/BrandMark";

interface LandingPageProps {
  capabilities: CapabilitiesPublic | null;
  samples: SampleContract[];
  byok: ByokConfig;
  theme: ThemeMode;
  onToggleTheme: () => void;
  importingSampleId: string | null;
  onOpenDashboard: () => void;
  onImportSample: (sample: SampleContract) => Promise<void>;
  onOpenSettings: () => void;
}

const STATUTORY_COVERAGE = [
  {
    statute: "Indian Contract Act, 1872 · s. 27",
    scope: "Post-termination non-compete restraints",
    basis: "Statutory Requirement",
    nuance:
      "Flags post-termination restraints while carving out Exception 1 (sale of goodwill) and during-term covenants.",
  },
  {
    statute: "Indian Contract Act, 1872 · s. 28",
    scope: "Court waivers & shortened limitation bars",
    basis: "Statutory Requirement",
    nuance:
      "Detects clauses curtailing statutory limitation periods below the Limitation Act, 1963; excludes bank guarantees (Exception 3).",
  },
  {
    statute: "Indian Contract Act, 1872 · s. 74",
    scope: "Penalties & liquidated-damages ceilings",
    basis: "Statutory Requirement",
    nuance:
      "Highlights punitive sums subject to reasonable-compensation review and proof-of-loss standards (Kailash Nath, 2015).",
  },
  {
    statute: "Arbitration & Conciliation Act, 1996 · ss. 12(5), 18",
    scope: "Unilateral arbitrator appointment & curated panels",
    basis: "Statutory Requirement",
    nuance:
      "Detects sole-party nominations and unilaterally curated panels per CORE (2024 INSC 857), noting s. 12(5) post-dispute waiver.",
  },
  {
    statute: "Indian Stamp Act, 1899 · s. 35",
    scope: "Unstamped or plain-paper execution",
    basis: "Statutory Requirement",
    nuance:
      "Flags unpaid stamp-duty indicators as curable evidentiary inadmissibility per In Re: Interplay (2023 INSC 1066).",
  },
  {
    statute: "DPDP Act, 2023 & DPDP Rules, 2025 · Rule 7",
    scope: "Missing breach-notification duty (personal/KYC data)",
    basis: "Heuristic Indicator",
    nuance:
      "Conditional readiness check when personal or KYC data is referenced (core Rules obligations effective 13 May 2027).",
  },
];

export function LandingPage({
  capabilities,
  samples,
  byok,
  theme,
  onToggleTheme,
  importingSampleId,
  onOpenDashboard,
  onImportSample,
  onOpenSettings,
}: LandingPageProps) {
  const primarySample = samples[0] ?? null;

  return (
    <div className="min-h-screen bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      {/* Top Navigation */}
      <header className="sticky top-0 z-30 border-b border-[var(--border-hairline)] bg-[var(--bg-canvas)]/95 backdrop-blur-xs">
        <div className="mx-auto flex h-15 max-w-6xl items-center justify-between gap-4 px-5 sm:px-8">
          <BrandMark />

          <nav
            aria-label="Primary landing navigation"
            className="hidden items-center gap-7 text-[13px] font-medium text-[var(--ink-secondary)] md:flex"
          >
            <a href="#capabilities" className="transition-colors hover:text-[var(--ink-primary)]">
              Capabilities
            </a>
            <a href="#statutory" className="transition-colors hover:text-[var(--ink-primary)]">
              Indian Law &amp; Benchmark
            </a>
            <a href="#trust" className="transition-colors hover:text-[var(--ink-primary)]">
              Security &amp; Privacy
            </a>
            <a href="#samples" className="transition-colors hover:text-[var(--ink-primary)]">
              Live Samples
            </a>
          </nav>

          <div className="flex items-center gap-2">
            <ThemeToggle theme={theme} onToggle={onToggleTheme} />
            <button
              type="button"
              onClick={onOpenSettings}
              className="hidden items-center gap-1.5 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] sm:inline-flex"
            >
              <KeyRound className="h-3.5 w-3.5" />
              <span>{byok.active ? "AI Key Active" : "API Key"}</span>
            </button>
            <button
              type="button"
              onClick={onOpenDashboard}
              className="inline-flex items-center gap-1.5 rounded-[4px] bg-[var(--accent-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)]"
            >
              <span>Open Dashboard</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </header>

      <main>
        {/* Split Editorial Hero */}
        <section className="border-b border-[var(--border-hairline)]">
          <div className="mx-auto grid max-w-6xl gap-10 px-5 py-14 sm:px-8 lg:grid-cols-12 lg:items-center lg:py-20">
            {/* Left Copy */}
            <div className="animate-fade-up lg:col-span-6">
              <div className="inline-flex items-center gap-2 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ink-muted)]">
                <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent-brand)]" />
                <span>
                  Deterministic Statutory Rules + Hybrid LLM Verification · v
                  {capabilities?.version ?? "0.2.0"}
                </span>
              </div>

              <h1 className="font-editorial mt-5 text-4xl font-medium leading-[1.12] tracking-tight text-[var(--ink-primary)] sm:text-[48px]">
                Contract review grounded in verbatim evidence.
              </h1>

              <p className="mt-4 max-w-xl text-[15px] leading-relaxed text-[var(--ink-secondary)]">
                Vakeel analyzes PDF, DOCX, and TXT agreements through bounded-regex statutory
                rules and optional LLM verification—anchoring extracted clauses back to exact
                character spans and PDF page numbers so every finding can be verified in the
                source text.
              </p>

              <div className="mt-7 flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={onOpenDashboard}
                  className="inline-flex items-center gap-2 rounded-[4px] bg-[var(--accent-brand)] px-5 py-2.5 text-sm font-medium text-[var(--accent-brand-ink)] transition-colors hover:bg-[var(--accent-brand-hover)]"
                >
                  <span>Open Workstation</span>
                  <ArrowRight className="h-4 w-4" />
                </button>

                {primarySample && (
                  <button
                    type="button"
                    disabled={Boolean(importingSampleId)}
                    onClick={() => void onImportSample(primarySample)}
                    className="inline-flex items-center gap-2 rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-4 py-2.5 text-sm font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-surface-subtle)] disabled:opacity-60"
                  >
                    {importingSampleId === primarySample.id ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <FileSearch className="h-4 w-4 text-[var(--accent-brand)]" />
                    )}
                    <span>Inspect Sample Indian MSA</span>
                  </button>
                )}
              </div>

              {/* Honest Operating Mode Notice */}
              <div className="mt-6 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-3 text-xs leading-relaxed text-[var(--ink-secondary)]">
                <span className="font-semibold text-[var(--ink-primary)]">
                  Zero-setup offline ruleset · Bring your own key for Hybrid AI:{" "}
                </span>
                Runs immediately with zero API keys using versioned YAML legal rules. For
                paraphrased clauses and nuanced statutory exceptions, attach a key from Gemini,
                Groq, OpenAI, OpenRouter, Mistral, or DeepSeek (held strictly in memory).{" "}
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="font-medium text-[var(--accent-brand)] underline underline-offset-2 hover:opacity-80"
                >
                  Configure provider
                </button>
              </div>
            </div>

            {/* Right Authentic Document-Centric Workspace Preview (Real Indian MSA Fixture) */}
            <div className="animate-fade-up lg:col-span-6">
              <div className="overflow-hidden rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
                {/* Preview Window Chrome */}
                <div className="flex items-center justify-between border-b border-[var(--border-hairline)] bg-[var(--bg-chrome)] px-4 py-2.5 text-[11px]">
                  <div className="flex items-center gap-2">
                    <BookOpen className="h-3.5 w-3.5 text-[var(--accent-statute)]" />
                    <span className="font-mono-code font-medium text-[var(--ink-primary)]">
                      indian_msa.txt
                    </span>
                    <span className="text-[var(--ink-subtle)]">·</span>
                    <span className="text-[var(--ink-muted)]">Perspective: the Vendor</span>
                  </div>
                  <span className="rounded-[3px] border border-[var(--sev-high-border)] bg-[var(--sev-high-bg)] px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--sev-high-ink)]">
                    High Risk · 5 Findings
                  </span>
                </div>

                {/* Split Preview: Risk Card + Verbatim Highlight */}
                <div className="grid divide-y divide-[var(--border-hairline)] sm:grid-cols-12 sm:divide-x sm:divide-y-0">
                  {/* Left Finding Column */}
                  <div className="space-y-3 p-4 sm:col-span-6">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded-[3px] border border-[var(--sev-high-border)] bg-[var(--sev-high-bg)] px-1.5 py-0.5 text-[10px] font-semibold uppercase text-[var(--sev-high-ink)]">
                        High
                      </span>
                      <span className="rounded-[3px] border border-[var(--accent-statute-border)] bg-[var(--accent-statute-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-statute)]">
                        Indian Contract Act, 1872 · s. 27
                      </span>
                    </div>

                    <p className="text-xs font-semibold leading-snug text-[var(--ink-primary)]">
                      Post-termination non-compete restriction may be void under Section 27
                    </p>

                    <p className="text-[11px] leading-relaxed text-[var(--ink-secondary)]">
                      Post-termination restraints of trade are generally void beyond Exception 1
                      for the sale of goodwill of a business (Percept D&apos;Mark, 2006; Vijaya
                      Bank, 2025).
                    </p>

                    <div className="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] p-2.5 text-[11px] leading-relaxed text-[var(--ink-secondary)]">
                      <span className="font-semibold text-[var(--ink-primary)]">Redline: </span>
                      Replace with narrowly tailored confidentiality, IP protection, and
                      reasonable non-solicitation covenants.
                    </div>

                    <div className="flex items-center justify-between pt-1 font-mono-code text-[10px] text-[var(--ink-muted)]">
                      <span>Basis: Statutory Requirement</span>
                      <span>Clause 4</span>
                    </div>
                  </div>

                  {/* Right Verbatim Source Excerpt */}
                  <div className="bg-[var(--bg-surface-subtle)]/50 p-4 sm:col-span-6">
                    <div className="mb-2.5 flex items-center justify-between font-mono-code text-[10px] text-[var(--ink-muted)]">
                      <span>VERBATIM SOURCE</span>
                      <span className="inline-flex items-center gap-1 text-[var(--sev-low-ink)]">
                        <CheckCircle2 className="h-3 w-3" />
                        chars 591–742
                      </span>
                    </div>

                    <div className="space-y-3 font-sans text-[11.5px] leading-[1.7] text-[var(--ink-secondary)]">
                      <p className="text-[var(--ink-muted)]">
                        3. Confidentiality
                        <br />
                        Each party shall keep Confidential Information confidential and shall not
                        disclose it to any third party...
                      </p>
                      <p>
                        <mark className="evidence-highlight">
                          4. Non-Compete
                          <br />
                          The Vendor agrees to a post-termination non-compete and shall not compete
                          in any similar or competing business for 24 months after termination.
                        </mark>
                      </p>
                      <p className="text-[var(--ink-muted)]">
                        5. Governing Law and Arbitration
                        <br />
                        This Agreement shall be governed by the laws of India...
                      </p>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* Core Architecture Capabilities */}
        <section id="capabilities" className="border-b border-[var(--border-hairline)]">
          <div className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
            <div className="max-w-2xl">
              <div className="font-mono-code text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--accent-brand)]">
                Architecture
              </div>
              <h2 className="font-editorial mt-2 text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
                Built like a legal review pipeline, not a prompt wrapper.
              </h2>
            </div>

            <div className="mt-8 grid gap-5 md:grid-cols-3">
              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5">
                <Sparkles className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-sm font-semibold text-[var(--ink-primary)]">
                  Hybrid Symbolic + LLM Orchestration
                </h3>
                <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  Deterministic YAML rule packs screen contracts in milliseconds with anti-ReDoS
                  bounded regexes and negative carve-out guards. In Hybrid mode, rule priors guide
                  LLM verification while individual section failures degrade cleanly back to rules.
                </p>
              </div>

              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5">
                <FileSearch className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-sm font-semibold text-[var(--ink-primary)]">
                  Post-Hoc Verbatim Evidence Grounding
                </h3>
                <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  Every extracted clause quote is checked against a normalized character-index map
                  of the original document to compute exact{" "}
                  <code className="font-mono-code">char_start</code>–
                  <code className="font-mono-code">char_end</code> spans and 1-based PDF page
                  numbers. Paraphrased quotes trigger explicit warnings.
                </p>
              </div>

              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5">
                <GitCompare className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-sm font-semibold text-[var(--ink-primary)]">
                  Fenced Concurrency &amp; Immutable Diffs
                </h3>
                <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  MongoDB server-time (<code className="font-mono-code">$$NOW</code>) fenced
                  leases prevent conflicting runs or delete races. Every completed run is archived
                  immutably in <code className="font-mono-code">analysis_runs</code> for side-by-side
                  perspective or engine diffs and Markdown/JSON brief exports.
                </p>
              </div>
            </div>
          </div>
        </section>

        {/* Indian Statutory Coverage & Verified Offline Benchmark */}
        <section id="statutory" className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface)]">
          <div className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
            <div className="flex flex-wrap items-end justify-between gap-6">
              <div className="max-w-2xl">
                <div className="font-mono-code text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--accent-statute)]">
                  Jurisdiction &amp; Verification
                </div>
                <h2 className="font-editorial mt-2 text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
                  Indian statutory checks paired with transparent evaluation metrics.
                </h2>
                <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  The India rule pack (<code className="font-mono-code">rules/in.yaml</code>)
                  activates only on verified Indian legal markers—never on unrelated GST
                  jurisdictions—and explicitly separates statutory requirements, commercial best
                  practices, and heuristic indicators.
                </p>
              </div>

              {/* Real Verified Offline Benchmark Strip (eval/benchmark.json) */}
              <div className="grid grid-cols-2 gap-3 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-3.5 sm:grid-cols-4">
                <div>
                  <div className="font-mono-code tabular-nums text-lg font-semibold text-[var(--ink-primary)]">
                    0.99
                  </div>
                  <div className="text-[10px] text-[var(--ink-muted)]">Clause Macro F1</div>
                </div>
                <div>
                  <div className="font-mono-code tabular-nums text-lg font-semibold text-[var(--sev-low-ink)]">
                    100%
                  </div>
                  <div className="text-[10px] text-[var(--ink-muted)]">Quote Grounding</div>
                </div>
                <div>
                  <div className="font-mono-code tabular-nums text-lg font-semibold text-[var(--ink-primary)]">
                    12/12
                  </div>
                  <div className="text-[10px] text-[var(--ink-muted)]">Adversarial Traps</div>
                </div>
                <div>
                  <div className="font-mono-code tabular-nums text-lg font-semibold text-[var(--ink-primary)]">
                    2.3 ms
                  </div>
                  <div className="text-[10px] text-[var(--ink-muted)]">Avg Rules Latency</div>
                </div>
              </div>
            </div>

            <p className="mt-2 text-[11px] text-[var(--ink-subtle)]">
              Metrics measured directly from <code className="font-mono-code">scripts/evaluate.py</code>{" "}
              against the 18-contract <code className="font-mono-code">eval/benchmark.json</code>{" "}
              suite (offline <code className="font-mono-code">rules</code> baseline, 80/80 quotes
              grounded, 0 LLM tokens).
            </p>

            {/* Statutory Reference Table */}
            <div className="mt-6 overflow-x-auto rounded-[6px] border border-[var(--border-hairline)]">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] text-[11px] font-semibold text-[var(--ink-muted)]">
                    <th className="px-4 py-2.5">Statutory Authority</th>
                    <th className="px-4 py-2.5">What Is Screened</th>
                    <th className="px-4 py-2.5">Classification</th>
                    <th className="px-4 py-2.5">Built-in Legal Carve-Outs &amp; Context</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)] bg-[var(--bg-surface)]">
                  {STATUTORY_COVERAGE.map((row) => (
                    <tr key={row.statute}>
                      <td className="px-4 py-3 font-medium text-[var(--accent-statute)]">
                        {row.statute}
                      </td>
                      <td className="px-4 py-3 font-medium text-[var(--ink-primary)]">
                        {row.scope}
                      </td>
                      <td className="px-4 py-3">
                        <span className="font-mono-code rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface-subtle)] px-2 py-0.5 text-[10px] text-[var(--ink-secondary)]">
                          {row.basis}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-[var(--ink-secondary)] leading-relaxed">
                        {row.nuance}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {/* Trust, Security & Data-Handling Architecture */}
        <section id="trust" className="border-b border-[var(--border-hairline)]">
          <div className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
            <div className="max-w-2xl">
              <div className="font-mono-code text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--accent-brand)]">
                Trust &amp; Data Handling
              </div>
              <h2 className="font-editorial mt-2 text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
                Transparent security controls you can inspect in code.
              </h2>
              <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                Legal documents are sensitive. Every statement below reflects verified behavior
                enforced in this codebase—no vague marketing claims.
              </p>
            </div>

            <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
                <KeyRound className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-xs font-semibold text-[var(--ink-primary)]">
                  In-Memory BYOK Keys Only
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  Provider keys stay strictly in browser RAM, never touch{" "}
                  <code className="font-mono-code">localStorage</code>,{" "}
                  <code className="font-mono-code">sessionStorage</code>, cookies, or MongoDB,
                  are scrubbed from server error logs, and are limited to 10 allowlisted HTTPS
                  providers.
                </p>
              </div>

              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
                <Lock className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-xs font-semibold text-[var(--ink-primary)]">
                  Isolated Workspace Scoping
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  Your session uses a SHA-256 hashed workspace scope (or constant-time{" "}
                  <code className="font-mono-code">X-API-Key</code> tenant ID) so uploaded
                  contracts and analyses are strictly isolated from other visitors.
                </p>
              </div>

              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
                <Database className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-xs font-semibold text-[var(--ink-primary)]">
                  No Original File Retention &amp; Hard Delete
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  Uploaded files undergo magic-byte sniffing and XXE/zip-bomb checks and are
                  removed from disk immediately after text extraction. Deleting a contract wipes
                  its text, analysis, and run history atomically.
                </p>
              </div>

              <div className="rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
                <Server className="h-4 w-4 text-[var(--accent-brand)]" />
                <h3 className="mt-3 text-xs font-semibold text-[var(--ink-primary)]">
                  No-Store Headers &amp; Prompt Hygiene
                </h3>
                <p className="mt-1.5 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  Contract and analysis API responses carry{" "}
                  <code className="font-mono-code">Cache-Control: no-store</code> and{" "}
                  <code className="font-mono-code">X-Request-ID</code> tracing. Untrusted contract
                  text is delimiter-sanitized before reaching any LLM.
                </p>
              </div>
            </div>
          </div>
        </section>

        {/* Live Sample Launchers */}
        {samples.length > 0 && (
          <section id="samples" className="border-b border-[var(--border-hairline)] bg-[var(--bg-surface)]">
            <div className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <div className="font-mono-code text-[11px] font-medium uppercase tracking-[0.1em] text-[var(--accent-brand)]">
                    Interactive Evaluation
                  </div>
                  <h2 className="font-editorial mt-2 text-2xl font-medium text-[var(--ink-primary)] sm:text-3xl">
                    Explore a live contract immediately.
                  </h2>
                </div>
                <button
                  type="button"
                  onClick={onOpenDashboard}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--accent-brand)] hover:underline"
                >
                  <span>Or upload your own PDF / DOCX / TXT</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="mt-6 grid gap-4 md:grid-cols-3">
                {samples.map((sample) => {
                  const isBusy = importingSampleId === sample.id;
                  return (
                    <button
                      key={sample.id}
                      type="button"
                      disabled={Boolean(importingSampleId)}
                      onClick={() => void onImportSample(sample)}
                      className="group flex flex-col justify-between rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-5 text-left transition-colors hover:border-[var(--accent-brand)] hover:bg-[var(--bg-surface)] disabled:cursor-wait disabled:opacity-65"
                    >
                      <div>
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono-code rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-[10px] uppercase text-[var(--ink-muted)]">
                            {sample.jurisdiction.split("(")[0].trim()}
                          </span>
                          {isBusy ? (
                            <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-brand)]" />
                          ) : (
                            <ArrowRight className="h-4 w-4 text-[var(--ink-subtle)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent-brand)]" />
                          )}
                        </div>

                        <h3 className="font-editorial mt-3 text-lg font-medium text-[var(--ink-primary)]">
                          {sample.title}
                        </h3>
                        <p className="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                          {sample.description}
                        </p>
                      </div>

                      <div className="mt-4 flex flex-wrap gap-1.5 border-t border-[var(--border-subtle)] pt-3">
                        {sample.highlights.map((tag) => (
                          <span
                            key={tag}
                            className="rounded-[3px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-secondary)]"
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </section>
        )}
      </main>

      {/* Footer with Explicit Legal Scope Disclosure */}
      <footer className="bg-[var(--bg-chrome)]">
        <div className="mx-auto flex max-w-6xl flex-col justify-between gap-4 px-5 py-8 text-xs text-[var(--ink-muted)] sm:flex-row sm:items-center sm:px-8">
          <div className="flex items-center gap-2.5">
            <Scale className="h-4 w-4 text-[var(--accent-brand)]" />
            <span className="font-medium text-[var(--ink-primary)]">Vakeel Contract</span>
            <span>·</span>
            <span className="font-mono-code text-[11px]">
              v{capabilities?.version ?? "0.2.0"}
            </span>
          </div>

          <p className="max-w-xl leading-relaxed sm:text-right">
            Informational contract-analysis tool designed to assist human review alongside
            qualified legal counsel. Does not constitute formal legal advice or guarantee
            exhaustive statutory coverage.
          </p>
        </div>
      </footer>
    </div>
  );
}