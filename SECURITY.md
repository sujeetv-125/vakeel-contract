# Security Policy

## Reporting a Vulnerability

Please do **not** open a public GitHub issue for security vulnerabilities.

Instead, report vulnerabilities privately through GitHub's **Security Advisories** tab on this repository (`Security` -> `Advisories` -> `Report a vulnerability`), or contact the maintainer directly via their GitHub profile.

Please include:
- A clear description of the issue and potential impact.
- Reproduction steps or a minimal proof of concept.
- The affected endpoint, module, or configuration.

## Security Design Scope

Vakeel Contract implements the following built-in protections:
- Constant-time `X-API-Key` validation with SHA-256 `owner_id` tenant scoping.
- Startup refusal if `AUTH_ENABLED=true` and `API_KEYS` is missing or shorter than 16 characters.
- Streaming and declared `Content-Length` body-size enforcement, magic-byte file sniffing, and PDF page caps.
- Server-only `OPENAI_COMPAT_BASE_URL` configuration (per-request URLs are rejected to prevent SSRF) and memory-only handling of optional `X-LLM-API-Key` headers.
- Bounded-regex validation on `rules/*.yaml` packs to mitigate catastrophic backtracking (ReDoS).
- Sanitized client-facing error messages that keep provider bodies, secrets, and stack traces in server logs.

## Out of Scope

- Deployments explicitly configured with `AUTH_ENABLED=false`.
- Default local development credentials inside `docker-compose.yml`.
- Data retention policies of third-party LLM providers chosen by the operator.