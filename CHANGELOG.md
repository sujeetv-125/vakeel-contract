# Changelog

## 0.2.0

### Added
- **Multi-engine architecture (`app/service/engines/`):** per-section `AnalysisEngine` protocol, lifespan-injected `EngineRegistry` on `app.state`, and `ANALYZER=auto|rules|gemini|openai_compat`.
- **Offline YAML Rules Engine (`rules/core.yaml`, `rules/in.yaml`):** clause segmenter, bounded-regex loader (ReDoS-guarded), perspective-aware risk scoring, and an Indian law pack (Sections 27, 28, and 74 of the Indian Contract Act, 1872; Section 12(5) of the Arbitration and Conciliation Act, 1996; Section 35 of the Indian Stamp Act, 1899). Runs in `asyncio.to_thread` with zero external API keys.
- **OpenAI-compatible LLM adapter (`OpenAICompatAnalyzer`):** supports OpenAI, Groq, OpenRouter, Ollama, and vLLM via server-only `OPENAI_COMPAT_BASE_URL`/`OPENAI_COMPAT_MODEL` with optional in-memory `X-LLM-API-Key` header override.
- **Per-section fallback (`FALLBACK_TO_RULES=true`):** failed LLM sections degrade individually to the rules engine, recording `section_meta.<section>.engine = "rules"`, an explanatory warning, and `status: "partial"`.
- **Per-section provenance:** `section_meta.<section>` (`engine`, `model`, `version`, `analyzed_at`) plus `engine` and `engine_version` on `ContractAnalysis` and `last_run`.
- **Post-hoc evidence offsets:** `extract_document()` captures 1-based PDF `page_offsets`, and `_verify_clause_quotes()` attaches `char_start`, `char_end`, and `page` to extracted clauses after generation (without adding offset/page fields to LLM schemas).
- **Evaluation harness & samples:** `scripts/evaluate.py`, `eval/cuad_sample.json`, `samples/`, `make demo`, `make eval`, golden-file tests, parametrized multi-engine contract tests, and a no-secrets `ANALYZER=rules` CI job.

### Changed
- **Clean layering (`app/repository/`, `app/service/`):** thin HTTP routes translate domain exceptions into HTTP status codes; upload, analysis execution, and MongoDB lease persistence live in dedicated service and repository modules.
- **Single source of truth for leases:** lease fields live exclusively in `analysis`; `contracts` stores only the public `status` mirror.
- **Settings consolidation:** removed duplicate `gemini_analyze.Settings`; renamed `GEMINI_MAX_INPUT_CHARS` to `MAX_CONTRACT_CHARS` (legacy env alias retained); `GEMINI_API_KEY` is now optional.
- **Engine resolution before lease claim:** unconfigured engine requests return `422` immediately before claiming any lease.

### Fixed
- Prompt delimiter regex now matches whitespace before the slash (`<\s*/?\s*contract\s*>`).
- Background job concurrency cap reserves slots synchronously before `await` calls so concurrent requests cannot race past `MAX_CONCURRENT_JOBS`.
- Concurrent identical uploads deduplicate atomically via a unique partial index on `contracts(owner_id, sha256)` and `DuplicateKeyError` handling.
- Removed unused `now=` parameters, legacy-lock dead code, and duplicate `mongo_id`/`_id` alias on `ContractPublic`.

## 1.1.0

### Added
- API-key authentication (`X-API-Key`) with per-key data isolation; the app refuses to start without keys unless `AUTH_ENABLED=false`.
- In-memory sliding-window rate limits per key/IP, with a stricter limit for analysis runs.
- Background analysis jobs: `POST /analysis/{id}/jobs` (202) and `GET /analysis/{id}/status`; failures are persisted with the lease release; graceful shutdown.
- `DELETE /contracts/{id}`, pagination on `GET /contracts/`, `/health` and `/ready`.
- Upload hardening: early request-size guard (declared and chunked), content sniffing, PDF page cap, text-length check, SHA-256 de-duplication, original files deleted after extraction by default.
- `prompt_version` stored with every analysis run.
- `LOG_FORMAT=json` structured logging.
- Dockerfile, Compose `app` profile, GitHub Actions CI, Dependabot, Makefile, pre-commit, LICENSE, `docs/ARCHITECTURE.md`.
- 135+ new tests; coverage 72% -> 90% (Gemini service 28% -> 91%).

### Changed
- A failed re-run no longer flips a contract with valid earlier results to `failed`.
- Client-facing errors are sanitized; provider error text stays in server logs only.
- Timestamps from MongoDB are timezone-aware (`tz_aware=True`).
- Database name configurable via `MONGODB_DB` (default unchanged: `mydb`).
- Single source of truth for lease helpers (`app.database`); one settings source for the Gemini service; the CLI moved to `scripts/analyze_contract.py`.
- `requirements.txt` now lists direct, pinned runtime dependencies; dev tools are in `requirements-dev.txt`.
- `.env.example` moved to the repository root; MongoDB image pinned (`mongo:8.0`).
- Python 3.11+.

### Removed
- Unused `Contract` model, standalone-script import fallbacks, locale-specific quota text.