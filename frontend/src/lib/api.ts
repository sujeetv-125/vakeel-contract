import type {
  AnalysisComparisonResponse,
  AnalysisJobAccepted,
  AnalysisPublic,
  AnalysisRunHistoryResponse,
  AnalysisStatusPublic,
  AnalysisType,
  CapabilitiesPublic,
  ContractContentPublic,
  ContractListResponse,
  ContractUploadResponse,
  EngineName,
  SampleListResponse,
} from "../types/api";

export interface ClientAuthConfig {
  workspaceId: string;
  apiKey?: string;
  llmApiKey?: string; // Held strictly in memory
  llmBaseUrl?: string;
  llmModel?: string;
}

export class ApiError extends Error {
  status: number;
  requestId: string | null;
  details?: Record<string, string>;

  constructor(
    message: string,
    status: number,
    requestId: string | null = null,
    details?: Record<string, string>,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.requestId = requestId;
    this.details = details;
  }
}

const RAW_API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "/api";
export const API_BASE = RAW_API_BASE.replace(/\/+$/, "");

function buildHeaders(
  auth: ClientAuthConfig,
  extra?: Record<string, string>,
  includeLlmKey = false,
): Headers {
  const headers = new Headers(extra);
  if (auth.workspaceId) {
    headers.set("X-Workspace-ID", auth.workspaceId);
  }
  if (auth.apiKey?.trim()) {
    headers.set("X-API-Key", auth.apiKey.trim());
  }
  if (includeLlmKey && auth.llmApiKey?.trim()) {
    headers.set("X-LLM-API-Key", auth.llmApiKey.trim());
    if (auth.llmBaseUrl?.trim()) {
      headers.set("X-LLM-Base-URL", auth.llmBaseUrl.trim());
    }
    if (auth.llmModel?.trim()) {
      headers.set("X-LLM-Model", auth.llmModel.trim());
    }
  }
  return headers;
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  const requestId = response.headers.get("X-Request-ID");
  let message = `Request failed (${response.status})`;
  let details: Record<string, string> | undefined;

  try {
    const payload = await response.json();
    if (typeof payload?.detail === "string") {
      message = payload.detail;
    } else if (payload?.detail && typeof payload.detail === "object") {
      if (typeof payload.detail.message === "string") {
        message = payload.detail.message;
      }
      if (payload.detail.errors && typeof payload.detail.errors === "object") {
        details = payload.detail.errors;
      }
    }
  } catch {
    // Non-JSON error body
  }

  return new ApiError(message, response.status, requestId, details);
}

async function requestJson<T>(
  path: string,
  auth: ClientAuthConfig,
  init: RequestInit = {},
  includeLlmKey = false,
): Promise<T> {
  const headers = buildHeaders(
    auth,
    init.headers as Record<string, string> | undefined,
    includeLlmKey,
  );
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  return (await response.json()) as T;
}

export async function fetchCapabilities(auth: ClientAuthConfig): Promise<CapabilitiesPublic> {
  return requestJson<CapabilitiesPublic>("/capabilities", auth);
}

export async function fetchSamples(auth: ClientAuthConfig): Promise<SampleListResponse> {
  return requestJson<SampleListResponse>("/samples/", auth);
}

export async function importSampleContract(
  sampleId: string,
  auth: ClientAuthConfig,
): Promise<ContractUploadResponse> {
  return requestJson<ContractUploadResponse>(`/samples/${encodeURIComponent(sampleId)}/import`, auth, {
    method: "POST",
  });
}

export async function fetchContracts(
  auth: ClientAuthConfig,
  limit = 50,
  offset = 0,
): Promise<ContractListResponse> {
  return requestJson<ContractListResponse>(
    `/contracts/?limit=${limit}&offset=${offset}`,
    auth,
  );
}

export async function uploadContractFile(
  file: File,
  auth: ClientAuthConfig,
): Promise<ContractUploadResponse> {
  const formData = new FormData();
  formData.append("file", file);
  return requestJson<ContractUploadResponse>("/contracts/upload", auth, {
    method: "POST",
    body: formData,
  });
}

export async function deleteContract(
  contractId: string,
  auth: ClientAuthConfig,
): Promise<void> {
  const response = await fetch(`${API_BASE}/contracts/${encodeURIComponent(contractId)}`, {
    method: "DELETE",
    headers: buildHeaders(auth),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
}

export async function fetchContractContent(
  contractId: string,
  auth: ClientAuthConfig,
): Promise<ContractContentPublic> {
  return requestJson<ContractContentPublic>(
    `/contracts/${encodeURIComponent(contractId)}/content`,
    auth,
  );
}

export async function fetchAnalysis(
  contractId: string,
  auth: ClientAuthConfig,
): Promise<AnalysisPublic | null> {
  try {
    return await requestJson<AnalysisPublic>(
      `/analysis/${encodeURIComponent(contractId)}`,
      auth,
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      return null;
    }
    throw error;
  }
}

export async function fetchAnalysisStatus(
  contractId: string,
  auth: ClientAuthConfig,
): Promise<AnalysisStatusPublic> {
  return requestJson<AnalysisStatusPublic>(
    `/analysis/${encodeURIComponent(contractId)}/status`,
    auth,
  );
}

export async function startAnalysisJob(
  contractId: string,
  payload: {
    types?: AnalysisType[];
    perspective?: string | null;
    engine?: EngineName | null;
  },
  auth: ClientAuthConfig,
): Promise<AnalysisJobAccepted> {
  const needsLlm = payload.engine !== "rules";
  return requestJson<AnalysisJobAccepted>(
    `/analysis/${encodeURIComponent(contractId)}/jobs`,
    auth,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        types: payload.types?.length ? payload.types : null,
        perspective: payload.perspective?.trim() || null,
        engine: payload.engine || null,
      }),
    },
    needsLlm,
  );
}

export async function fetchAnalysisRuns(
  contractId: string,
  auth: ClientAuthConfig,
  limit = 20,
): Promise<AnalysisRunHistoryResponse> {
  return requestJson<AnalysisRunHistoryResponse>(
    `/analysis/${encodeURIComponent(contractId)}/runs?limit=${limit}`,
    auth,
  );
}

export async function compareAnalysisRuns(
  contractId: string,
  runA: string,
  runB: string,
  auth: ClientAuthConfig,
): Promise<AnalysisComparisonResponse> {
  const params = new URLSearchParams({ run_a: runA, run_b: runB });
  return requestJson<AnalysisComparisonResponse>(
    `/analysis/${encodeURIComponent(contractId)}/compare?${params.toString()}`,
    auth,
  );
}

export async function downloadAnalysisExport(
  contractId: string,
  format: "markdown" | "json",
  auth: ClientAuthConfig,
): Promise<void> {
  const response = await fetch(
    `${API_BASE}/analysis/${encodeURIComponent(contractId)}/export?format=${format}`,
    { headers: buildHeaders(auth) },
  );
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = disposition.match(/filename="?([^"]+)"?/i);
  const ext = format === "markdown" ? "md" : "json";
  const filename = match?.[1] ?? `vakeel-review-${contractId}.${ext}`;

  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/**
 * Consume GET /analysis/{contractId}/events via fetch() streaming so custom auth
 * and workspace headers (X-API-Key, X-Workspace-ID) work across all browsers.
 */
export async function streamAnalysisEvents(
  contractId: string,
  auth: ClientAuthConfig,
  callbacks: {
    onStatus: (status: AnalysisStatusPublic) => void;
    onTimeout?: () => void;
  },
  signal?: AbortSignal,
): Promise<AnalysisStatusPublic | null> {
  const response = await fetch(
    `${API_BASE}/analysis/${encodeURIComponent(contractId)}/events`,
    {
      headers: buildHeaders(auth, { Accept: "text/event-stream" }),
      signal,
    },
  );

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  if (!response.body) {
    const fallback = await fetchAnalysisStatus(contractId, auth);
    callbacks.onStatus(fallback);
    return fallback;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let lastStatus: AnalysisStatusPublic | null = null;

  const processBlock = (block: string) => {
    const lines = block.split("\n");
    let eventName = "message";
    const dataLines: string[] = [];

    for (const rawLine of lines) {
      const line = rawLine.replace(/\r$/, "");
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (!dataLines.length) return;
    const rawData = dataLines.join("\n");
    if (eventName === "timeout") {
      callbacks.onTimeout?.();
      return;
    }
    try {
      const parsed = JSON.parse(rawData) as AnalysisStatusPublic;
      lastStatus = parsed;
      callbacks.onStatus(parsed);
    } catch {
      // Ignore malformed SSE event payloads
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split(/\r?\n\r?\n/);
    buffer = parts.pop() ?? "";
    for (const block of parts) {
      processBlock(block);
    }
  }

  if (buffer.trim()) {
    processBlock(buffer);
  }

  return lastStatus;
}