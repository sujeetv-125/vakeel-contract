export type EngineName = "rules" | "gemini" | "openai_compat" | "hybrid";
export type AnalysisType = "general" | "clauses" | "risks" | "summary";
export type AnalysisStatus = "complete" | "partial";
export type Severity = "critical" | "high" | "medium" | "low";
export type RiskCategory = "legal" | "financial" | "operational" | "compliance" | "other";
export type RiskBasis =
  | "statutory_requirement"
  | "commercial_best_practice"
  | "heuristic_indicator";
export type ClauseType =
  | "payment"
  | "termination"
  | "confidentiality"
  | "liability_indemnification"
  | "force_majeure"
  | "governing_law_jurisdiction";
export type JobState = "idle" | "in_progress" | "succeeded" | "failed";

export interface CapabilitiesPublic {
  app_name: string;
  version: string;
  default_engine: string;
  available_engines: EngineName[];
  fallback_to_rules: boolean;
  auth_enabled: boolean;
  workspace_isolation_enabled: boolean;
  allowed_extensions: string[];
  max_file_size_mb: number;
  max_pdf_pages: number;
  max_contract_chars: number;
  rule_packs: string[];
}

export interface ContractPublic {
  id: string;
  filename: string;
  size_bytes: number | null;
  sha256: string | null;
  created_at: string | null;
  status: string;
}

export interface ContractListResponse {
  contracts: ContractPublic[];
  total: number;
  limit: number;
  offset: number;
}

export interface ContractUploadResponse {
  message: string;
  contract_id: string;
  filename: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
  status: string;
  duplicate: boolean;
}

export interface PageOffset {
  page: number;
  start: number;
  end: number;
}

export interface ContractContentPublic {
  contract_id: string;
  filename: string;
  char_count: number;
  text_content: string;
  page_offsets: PageOffset[];
}

export interface SampleContract {
  id: string;
  title: string;
  jurisdiction: string;
  description: string;
  filename: string;
  recommended_perspective: string;
  highlights: string[];
}

export interface SampleListResponse {
  samples: SampleContract[];
}

export interface Party {
  name: string;
  role: string | null;
}

export interface KeyTerm {
  term: string;
  details: string;
  clause_reference: string | null;
}

export interface ImportantClause {
  title: string;
  clause_reference: string | null;
  what_it_does: string;
  why_it_matters: string;
}

export interface RiskNote {
  concern: string;
  explanation: string;
  clause_reference: string | null;
  rule_id?: string | null;
}

export interface GeneralAnalysis {
  contract_type: string | null;
  parties: Party[];
  effective_date: string | null;
  key_terms: KeyTerm[];
  important_clauses: ImportantClause[];
  potential_risks: RiskNote[];
  plain_language_summary: string;
}

export interface ExtractedClause {
  clause_type: ClauseType;
  clause_number: string | null;
  clause_text: string;
  description: string;
  rule_id?: string | null;
  char_start?: number | null;
  char_end?: number | null;
  page?: number | null;
}

export interface ClauseExtraction {
  clauses: ExtractedClause[];
  missing_clause_types: ClauseType[];
}

export interface Risk {
  category: RiskCategory;
  severity: Severity;
  description: string;
  clause_number: string | null;
  explanation: string;
  mitigation: string;
  rule_id?: string | null;
  basis?: RiskBasis | null;
  authority?: string | null;
}

export interface RiskAssessment {
  risks: Risk[];
  overall_risk_level: Severity;
  overall_rationale: string;
}

export interface PartyObligations {
  party: string;
  obligations: string[];
}

export interface ContractSummary {
  overview: string;
  key_terms: string[];
  obligations: PartyObligations[];
  duration_and_termination: string | null;
  payment_terms: string | null;
  confidentiality: string | null;
  governing_law_jurisdiction: string | null;
  signatures_and_execution: string | null;
}

export interface UsageStats {
  prompt_tokens: number;
  output_tokens: number;
  thought_tokens: number;
  total_tokens: number;
}

export interface SectionMeta {
  engine: string;
  model: string;
  version: string | null;
  analyzed_at: string;
  perspective: string | null;
}

export interface AnalysisRunPublic {
  requested_sections: AnalysisType[];
  status: AnalysisStatus | null;
  engine: string | null;
  engine_version: string | null;
  model: string | null;
  perspective: string | null;
  analyzed_at: string | null;
  duration_seconds: number | null;
  errors: Record<string, string>;
  usage: UsageStats;
  prompt_version: string | null;
}

export interface AnalysisPublic {
  contract_id: string;
  status: AnalysisStatus | null;
  engine: string | null;
  engine_version: string | null;
  model: string | null;
  perspective: string | null;
  analyzed_at: string | null;
  duration_seconds: number | null;
  general: GeneralAnalysis | null;
  clauses: ClauseExtraction | null;
  risks: RiskAssessment | null;
  summary: ContractSummary | null;
  errors: Record<string, string>;
  warnings: string[];
  usage: UsageStats | null;
  section_updated_at: Record<string, string>;
  section_meta: Record<string, SectionMeta>;
  last_run: AnalysisRunPublic | null;
}

export interface AnalysisFailurePublic {
  message: string;
  errors: Record<string, string>;
  occurred_at: string | null;
}

export interface AnalysisStatusPublic {
  contract_id: string;
  state: JobState;
  failure: AnalysisFailurePublic | null;
  last_run: AnalysisRunPublic | null;
}

export interface AnalysisJobAccepted {
  contract_id: string;
  state: "in_progress";
  requested_sections: AnalysisType[];
  status_url: string;
  result_url: string;
}

export interface AnalysisRunRecord extends AnalysisRunPublic {
  run_id: string;
}

export interface AnalysisRunHistoryResponse {
  contract_id: string;
  runs: AnalysisRunRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface SeverityCounts {
  critical: number;
  high: number;
  medium: number;
  low: number;
}

export interface AnalysisComparisonResponse {
  contract_id: string;
  run_a: AnalysisRunRecord;
  run_b: AnalysisRunRecord;
  overall_risk_level_a: Severity | null;
  overall_risk_level_b: Severity | null;
  clauses_in_both: string[];
  clauses_only_in_a: string[];
  clauses_only_in_b: string[];
  risk_count_a: number;
  risk_count_b: number;
  severity_counts_a: SeverityCounts;
  severity_counts_b: SeverityCounts;
  risk_rules_in_both: string[];
  risk_rules_only_in_a: string[];
  risk_rules_only_in_b: string[];
  risk_categories_a: Record<string, number>;
  risk_categories_b: Record<string, number>;
  risk_descriptions_only_in_a: string[];
  risk_descriptions_only_in_b: string[];
  warnings_only_in_a: string[];
  warnings_only_in_b: string[];
}

export interface EvidenceSelection {
  id: string;
  label: string;
  charStart: number | null;
  charEnd: number | null;
  clauseNumber: string | null;
  page: number | null;
  quote?: string;
}