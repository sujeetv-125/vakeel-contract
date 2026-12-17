export type ByokProviderId =
  | "gemini"
  | "openai"
  | "groq"
  | "openrouter"
  | "mistral"
  | "deepseek"
  | "together"
  | "fireworks"
  | "cerebras"
  | "xai";

export interface ByokProviderPreset {
  id: ByokProviderId;
  label: string;
  engine: "gemini" | "openai_compat";
  baseUrl: string;
  defaultModel: string;
  suggestedModels: string[];
  keyPlaceholder: string;
  keyHint: string;
}

export interface ByokConfig {
  active: boolean;
  providerId: ByokProviderId;
  apiKey: string;
  model: string;
  clearAfterRun: boolean;
}

export const BYOK_PROVIDERS: ByokProviderPreset[] = [
  {
    id: "gemini",
    label: "Google Gemini",
    engine: "gemini",
    baseUrl: "",
    defaultModel: "gemini-2.5-flash",
    suggestedModels: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-3.8-flash"],
    keyPlaceholder: "AIzaSy...",
    keyHint: "Free tier available via Google AI Studio",
  },
  {
    id: "groq",
    label: "Groq",
    engine: "openai_compat",
    baseUrl: "https://api.groq.com/openai/v1",
    defaultModel: "llama-3.3-70b-versatile",
    suggestedModels: ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
    keyPlaceholder: "gsk_...",
    keyHint: "Fast inference with generous free tier",
  },
  {
    id: "openai",
    label: "OpenAI",
    engine: "openai_compat",
    baseUrl: "https://api.openai.com/v1",
    defaultModel: "gpt-4o-mini",
    suggestedModels: ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o"],
    keyPlaceholder: "sk-proj-...",
    keyHint: "Structured JSON decoding via OpenAI API",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    engine: "openai_compat",
    baseUrl: "https://openrouter.ai/api/v1",
    defaultModel: "google/gemini-2.5-flash",
    suggestedModels: [
      "google/gemini-2.5-flash",
      "openai/gpt-4o-mini",
      "anthropic/claude-3.5-sonnet",
    ],
    keyPlaceholder: "sk-or-v1-...",
    keyHint: "Access 100+ models through one OpenAI-compatible key",
  },
  {
    id: "mistral",
    label: "Mistral AI",
    engine: "openai_compat",
    baseUrl: "https://api.mistral.ai/v1",
    defaultModel: "mistral-small-latest",
    suggestedModels: ["mistral-small-latest", "mistral-large-latest"],
    keyPlaceholder: "Enter Mistral API key...",
    keyHint: "European models with strong structured output",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    engine: "openai_compat",
    baseUrl: "https://api.deepseek.com/v1",
    defaultModel: "deepseek-chat",
    suggestedModels: ["deepseek-chat"],
    keyPlaceholder: "sk-...",
    keyHint: "OpenAI-compatible DeepSeek endpoint",
  },
  {
    id: "together",
    label: "Together AI",
    engine: "openai_compat",
    baseUrl: "https://api.together.xyz/v1",
    defaultModel: "meta-llama/Llama-3.3-70B-Instruct-Turbo",
    suggestedModels: ["meta-llama/Llama-3.3-70B-Instruct-Turbo"],
    keyPlaceholder: "Enter Together API key...",
    keyHint: "Open-weights inference over HTTPS",
  },
  {
    id: "fireworks",
    label: "Fireworks AI",
    engine: "openai_compat",
    baseUrl: "https://api.fireworks.ai/inference/v1",
    defaultModel: "accounts/fireworks/models/llama-v3p3-70b-instruct",
    suggestedModels: ["accounts/fireworks/models/llama-v3p3-70b-instruct"],
    keyPlaceholder: "fw_...",
    keyHint: "Low-latency OpenAI-compatible inference",
  },
  {
    id: "cerebras",
    label: "Cerebras",
    engine: "openai_compat",
    baseUrl: "https://api.cerebras.ai/v1",
    defaultModel: "llama-3.3-70b",
    suggestedModels: ["llama-3.3-70b"],
    keyPlaceholder: "csk-...",
    keyHint: "Ultra-fast inference API",
  },
  {
    id: "xai",
    label: "xAI (Grok)",
    engine: "openai_compat",
    baseUrl: "https://api.x.ai/v1",
    defaultModel: "grok-2-latest",
    suggestedModels: ["grok-2-latest"],
    keyPlaceholder: "xai-...",
    keyHint: "OpenAI-compatible Grok API",
  },
];

export function getProviderPreset(id: ByokProviderId): ByokProviderPreset {
  return BYOK_PROVIDERS.find((p) => p.id === id) ?? BYOK_PROVIDERS[0];
}