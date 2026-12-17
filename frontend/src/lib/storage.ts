const WORKSPACE_STORAGE_KEY = "vakeel_workspace_id";
const LEGACY_API_KEY_STORAGE_KEY = "vakeel_api_key";

function generateWorkspaceId(): string {
  const randomPart =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "")
      : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 14)}`;
  return `ws_${randomPart.slice(0, 24)}`;
}

export function getOrCreateWorkspaceId(): string {
  try {
    const existing = window.localStorage.getItem(WORKSPACE_STORAGE_KEY);
    if (existing && /^[A-Za-z0-9_-]{12,64}$/.test(existing)) {
      return existing;
    }
    const fresh = generateWorkspaceId();
    window.localStorage.setItem(WORKSPACE_STORAGE_KEY, fresh);
    return fresh;
  } catch {
    return generateWorkspaceId();
  }
}

export function rotateWorkspaceId(): string {
  const fresh = generateWorkspaceId();
  try {
    window.localStorage.setItem(WORKSPACE_STORAGE_KEY, fresh);
  } catch {
    // Ignore storage quota / privacy mode errors
  }
  return fresh;
}

/**
 * API keys are kept strictly in React memory (never persisted to localStorage or sessionStorage).
 * Cleans up any legacy sessionStorage entry left by earlier versions.
 */
export function getStoredApiKey(): string {
  try {
    window.sessionStorage.removeItem(LEGACY_API_KEY_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
  return "";
}

export function setStoredApiKey(_value: string): void {
  try {
    window.sessionStorage.removeItem(LEGACY_API_KEY_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}