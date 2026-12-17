import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type {
  AnalysisPublic,
  CapabilitiesPublic,
  ContractContentPublic,
  SampleListResponse,
} from "../types/api";

const MOCK_CAPABILITIES: CapabilitiesPublic = {
  app_name: "Vakeel Contract API",
  version: "0.2.0",
  default_engine: "rules",
  available_engines: ["rules"],
  fallback_to_rules: true,
  auth_enabled: false,
  workspace_isolation_enabled: true,
  allowed_extensions: [".docx", ".pdf", ".txt"],
  max_file_size_mb: 10,
  max_pdf_pages: 500,
  max_contract_chars: 2000000,
  rule_packs: ["core:2026-12-17.1", "in:2026-12-17.1"],
};

const MOCK_SAMPLES: SampleListResponse = {
  samples: [
    {
      id: "indian-msa",
      title: "Indian Master Services Agreement",
      jurisdiction: "India (ICA 1872 & Arbitration Act 1996)",
      description: "High-risk Bengaluru consulting MSA.",
      filename: "indian_msa.txt",
      recommended_perspective: "the Vendor",
      highlights: ["Indian Contract Act s. 27", "Arbitration Act s. 12(5)"],
    },
  ],
};

const SAMPLE_TEXT =
  "MASTER SERVICES AGREEMENT\n\n1. Payment Terms\nThe Client shall pay INR 5,00,000 within 30 days.\n\n2. Termination\nClient may terminate without notice. Upon termination, return all files.\n\n4. Non-Compete\nVendor shall not compete for 24 months after termination.";

const MOCK_CONTENT: ContractContentPublic = {
  contract_id: "507f1f77bcf86cd799439011",
  filename: "indian_msa.txt",
  char_count: SAMPLE_TEXT.length,
  text_content: SAMPLE_TEXT,
  page_offsets: [],
};

const MOCK_ANALYSIS: AnalysisPublic = {
  contract_id: "507f1f77bcf86cd799439011",
  status: "complete",
  engine: "rules",
  engine_version: "core:2026-12-17.1+in:2026-12-17.1",
  model: "rules",
  perspective: "the Vendor",
  analyzed_at: "2026-12-17T05:00:00Z",
  duration_seconds: 0.01,
  general: {
    contract_type: "Master Services Agreement",
    parties: [
      { name: "Acme Technologies Pvt. Ltd.", role: "Client" },
      { name: "Beta Digital Solutions LLP", role: "Vendor" },
    ],
    effective_date: "15 January 2026",
    key_terms: [{ term: "Fee", details: "INR 5,00,000", clause_reference: "1" }],
    important_clauses: [],
    potential_risks: [],
    plain_language_summary: "Detected an Indian MSA with significant vendor exposure.",
  },
  clauses: {
    clauses: [
      {
        clause_type: "payment",
        clause_number: "1",
        clause_text: "The Client shall pay INR 5,00,000 within 30 days.",
        description: "Payment obligations and timelines.",
        rule_id: "clause.payment",
        char_start: SAMPLE_TEXT.indexOf("The Client shall pay"),
        char_end: SAMPLE_TEXT.indexOf("within 30 days.") + "within 30 days.".length,
        page: null,
      },
    ],
    missing_clause_types: ["force_majeure"],
  },
  risks: {
    overall_risk_level: "high",
    overall_rationale: "Rule-based screening flagged high Indian statutory risks.",
    risks: [
      {
        category: "legal",
        severity: "high",
        description: "Post-termination non-compete may be void under Section 27.",
        clause_number: "4",
        explanation: "Section 27 voids post-termination restraints of trade.",
        mitigation: "Replace with narrow confidentiality and non-solicitation.",
        rule_id: "in.risk.post_termination_non_compete",
        basis: "statutory_requirement",
        authority: "Indian Contract Act, 1872 · s. 27",
      },
      {
        category: "financial",
        severity: "high",
        description: "No explicit limitation-of-liability cap was detected.",
        clause_number: null,
        explanation: "Direct damages may remain uncapped.",
        mitigation: "Add a mutual liability cap tied to 12 months of fees.",
        rule_id: "missing.liability_cap",
        basis: "commercial_best_practice",
        authority: "Commercial risk-allocation practice",
      },
    ],
  },
  summary: {
    overview: "Summary overview for MSA.",
    key_terms: [],
    obligations: [],
    duration_and_termination: null,
    payment_terms: null,
    confidentiality: null,
    governing_law_jurisdiction: null,
    signatures_and_execution: null,
  },
  errors: {},
  warnings: [],
  usage: { prompt_tokens: 0, output_tokens: 0, thought_tokens: 0, total_tokens: 0 },
  section_updated_at: {},
  section_meta: {},
  last_run: null,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Vakeel Contract — Trust-First Landing, Dashboard & Review Workstation", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
    document.documentElement.setAttribute("data-theme", "light");
    window.location.hash = "#/";
  });

  it("navigates Landing -> Dashboard -> Workspace, toggles dark theme, highlights search/clauses, and auto-clears BYOK key", async () => {
    let imported = false;
    let lastJobHeaders: Headers | null = null;
    let lastJobBody: Record<string, unknown> | null = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();

      if (url.endsWith("/capabilities")) {
        return jsonResponse(MOCK_CAPABILITIES);
      }
      if (url.endsWith("/samples/")) {
        return jsonResponse(MOCK_SAMPLES);
      }
      if (url.includes("/contracts/?")) {
        return jsonResponse({
          contracts: imported
            ? [
                {
                  id: MOCK_CONTENT.contract_id,
                  filename: "indian_msa.txt",
                  size_bytes: SAMPLE_TEXT.length,
                  sha256: "a".repeat(64),
                  created_at: "2026-12-17T05:00:00Z",
                  status: "processed",
                },
              ]
            : [],
          total: imported ? 1 : 0,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith("/samples/indian-msa/import")) {
        imported = true;
        return jsonResponse({
          message: "Contract uploaded successfully",
          contract_id: MOCK_CONTENT.contract_id,
          filename: "indian_msa.txt",
          size_bytes: SAMPLE_TEXT.length,
          sha256: "a".repeat(64),
          created_at: "2026-12-17T05:00:00Z",
          status: "processed",
          duplicate: false,
        });
      }
      if (url.endsWith(`/contracts/${MOCK_CONTENT.contract_id}/content`)) {
        return jsonResponse(MOCK_CONTENT);
      }
      if (url.endsWith(`/analysis/${MOCK_CONTENT.contract_id}`)) {
        return jsonResponse(MOCK_ANALYSIS);
      }
      if (url.endsWith(`/analysis/${MOCK_CONTENT.contract_id}/status`)) {
        return jsonResponse({
          contract_id: MOCK_CONTENT.contract_id,
          state: "succeeded",
          failure: null,
          last_run: null,
        });
      }
      if (url.includes(`/analysis/${MOCK_CONTENT.contract_id}/runs`)) {
        return jsonResponse({
          contract_id: MOCK_CONTENT.contract_id,
          runs: [],
          total: 0,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith(`/analysis/${MOCK_CONTENT.contract_id}/jobs`)) {
        lastJobHeaders = new Headers(init?.headers);
        lastJobBody = JSON.parse(String(init?.body ?? "{}"));
        return jsonResponse(
          {
            contract_id: MOCK_CONTENT.contract_id,
            state: "in_progress",
            requested_sections: ["general", "clauses", "risks", "summary"],
            status_url: `/analysis/${MOCK_CONTENT.contract_id}/status`,
            result_url: `/analysis/${MOCK_CONTENT.contract_id}`,
          },
          202,
        );
      }
      if (url.endsWith(`/analysis/${MOCK_CONTENT.contract_id}/events`)) {
        const sse = `event: status\ndata: ${JSON.stringify({
          contract_id: MOCK_CONTENT.contract_id,
          state: "succeeded",
          failure: null,
          last_run: null,
        })}\n\n`;
        return new Response(sse, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }

      return jsonResponse({ detail: `Unhandled mock URL: ${url}` }, 404);
    });

    render(<App />);

    // 1. Landing page renders trust-first security & honest offline/BYOK disclosure
    expect(
      await screen.findByText(/Contract review grounded in verbatim evidence/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/In-Memory BYOK Keys Only/i)).toBeInTheDocument();

    // Accessible theme toggle switches between light and dark themes
    const themeBtn = screen.getByLabelText(/Switch to dark mode/i);
    fireEvent.click(themeBtn);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    fireEvent.click(screen.getByLabelText(/Switch to light mode/i));
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");

    // 2. Navigate to Dashboard and import sample contract
    fireEvent.click(screen.getByRole("button", { name: /Open Workstation/i }));
    expect(
      await screen.findByRole("heading", { name: /Matter Dashboard/i }),).toBeInTheDocument();

    fireEvent.click(await screen.findByText("Indian Master Services Agreement"));

    // 3. Split-screen workspace loads with High Overall Risk
    await waitFor(() => {
      expect(screen.getByText(/High Overall Risk/i)).toBeInTheDocument();
    });

    // Risks & Gaps tab cleanly separates clause-anchored risks vs. missing protections with epistemic basis
    fireEvent.click(screen.getByRole("button", { name: /^Risks & Gaps/i }));
    expect(await screen.findByText(/Clause-Anchored Risks \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Missing Contractual Protections \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText("Statutory Requirement")).toBeInTheDocument();
    expect(screen.getByText("Commercial Best Practice")).toBeInTheDocument();

    // 4. Clauses tab -> Highlight in Source -> Multi-match search override
    fireEvent.click(screen.getByRole("button", { name: /^Extracted Clauses/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Highlight in Source/i }));
    await waitFor(() => {
      expect(document.querySelector("mark.evidence-highlight")?.textContent).toContain(
        "The Client shall pay INR 5,00,000",
      );
    });

    const searchInput = screen.getByLabelText("Find in contract");
    fireEvent.change(searchInput, { target: { value: "termination" } });
    await waitFor(() => {
      expect(screen.getByText("1/3")).toBeInTheDocument();
      expect(
        document.querySelector("mark.search-match-active")?.textContent?.toLowerCase(),
      ).toBe("termination");
    });
    fireEvent.click(screen.getByLabelText("Next search match"));
    expect(screen.getByText("2/3")).toBeInTheDocument();

    // 5. Connect BYOK Groq key with auto-clear enabled -> verify header dispatch & RAM wipe
    fireEvent.click(screen.getByRole("button", { name: /Use AI Key/i }));
    fireEvent.change(screen.getByLabelText("Provider"), { target: { value: "groq" } });
    fireEvent.change(screen.getByLabelText("API Key"), {
      target: { value: "gsk_test_user_key_123456" },
    });
    fireEvent.click(
      screen.getByLabelText(/Clear key from memory automatically after each run/i),
    );
    fireEvent.click(screen.getByRole("button", { name: /Activate Hybrid AI/i }));
    fireEvent.click(screen.getByLabelText("Close settings"));

    expect((screen.getByLabelText("Engine") as HTMLSelectElement).value).toBe("hybrid");
    // Confirm nothing leaked to localStorage or sessionStorage
    expect(window.localStorage.getItem("vakeel_api_key")).toBeNull();
    expect(window.sessionStorage.getItem("vakeel_api_key")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Re-run Analysis/i }));
    await waitFor(() => {
      expect(lastJobHeaders?.get("X-LLM-API-Key")).toBe("gsk_test_user_key_123456");
      expect(lastJobHeaders?.get("X-LLM-Base-URL")).toBe("https://api.groq.com/openai/v1");
      expect(lastJobHeaders?.get("X-LLM-Model")).toBe("llama-3.3-70b-versatile");
      expect(lastJobBody?.engine).toBe("hybrid");
    });

    // Key was cleared automatically right after dispatch
    expect(
      await screen.findByText(/automatically cleared from browser memory/i),
    ).toBeInTheDocument();
    expect((screen.getByLabelText("Engine") as HTMLSelectElement).value).toBe("rules");
  });
});