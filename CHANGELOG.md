# Changelog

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
