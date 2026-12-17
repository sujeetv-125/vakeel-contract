# Changelog

All notable changes to **Vakeel Contract** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [0.2.0] — 2026-12-17

### Added
- **Trust-First Dual-Theme Frontend Redesign ("Chambers & Docket"):**
  - Dedicated 3-view architecture using hash routing: Product Landing Page (`#/`), Matter Dashboard (`#/dashboard`), and Split-Screen Contract Analysis Workspace (`#/contracts/:id`).
  - Purpose-built **Archival Daylight** (Light) and **Chambers Slate** (Dark) semantic color tokens with accessible toggle and anti-flash boot script.
  - `Source Serif 4`, `IBM Plex Sans`, and `IBM Plex Mono` typography system.
  - Clause Jump Rail, PDF page dividers, multi-match inline document search (`1/N` stepping), proportional portfolio/severity visualization bars, and separated **Clause-Anchored Risks** vs. **Missing Contractual Protections** views.
- **Offline Legal Ruleset v2 (`core:2026-12-17.1`, `in:2026-12-17.1`):**
  - Added bounded, anti-ReDoS-validated `none_of` negative guards, `applies_if` conditional activation, `exclude_contract_types`, and epistemic provenance (`basis`, `authority`) to `RuleSpec` and public `Risk`.
  - Added curated-arbitrator-panel detection under *CORE v. ECI-SPIC-SMO-MCML* (2024 INSC 857) and conditional `in.missing.dpdp_breach_notification` readiness check under DPDP Rules, 2025 Rule 7.
  - Added `tests/test_ruleset_v2_legal.py` covering statutory exceptions, false-positive guards, false-negative fixes, and severity alignment.
- **Production Deployment & Edge Headers:**
  - Deployed live on Cloudflare Workers Static Assets + Render Docker (Singapore) + MongoDB Atlas M0 (Singapore).
  - Added `frontend/public/_headers` for static asset security headers (`X-Frame-Options`, `HSTS`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`).

### Changed
- **Legal Ruleset Refinements:**
  - Tightened `rules/in.yaml` `activate_if` markers so bare `GST` no longer triggers Indian statutory checks on Singapore/Australian contracts.
  - Updated `in.risk.post_termination_non_compete` (Section 27 `"not to compete"` fix + Exception 1 sale-of-goodwill guard), `in.risk.restraint_of_legal_proceedings` (Section 28 Exception 3 bank-guarantee guard), `in.risk.penalty_liquidated_damages` (*Kailash Nath* proof-of-loss ceiling), and `in.risk.unstamped_execution` (*In Re: Interplay* curable inadmissibility + `"duly stamped"` guard).
  - Fixed `missing.liability_cap` to check for explicit liability-cap language instead of generic indemnity matches, and excluded Employment Agreements.
  - Aligned deterministic `overall_risk_level` so `CRITICAL` requires at least one `critical` finding.
  - Surfaced `basis` and `authority` cleanly in exported Markdown review briefs (`app/service/report_exporter.py`).

### Security
- Removed `app/.env` lookup from `app/config.py` and hardened `.dockerignore` against nested `.env*`, `*.pem`, and `*.key` files.
- Added `scrub_log_secrets()` in `app/service/engines/gemini.py` to redact API keys, bearer tokens, and query-string secrets from upstream error logs.
- Enforced `Cache-Control: no-store` on `/contracts/*` and `/analysis/*` responses in `app/middleware.py`.
- Removed `sessionStorage` persistence for `X-API-Key` (`frontend/src/lib/storage.ts`), keeping all API keys strictly in browser RAM, and added automatic key clearing on drawer close plus optional **Clear after run** mode and non-HTTPS transport warnings.

---

## [0.1.0] — 2026-11-30

### Added
- Initial FastAPI backend with MongoDB 8.0 async persistence, `$$NOW` server-time fenced leases, Server-Sent Events (`/events`), and immutable `analysis_runs` history with side-by-side diffs.
- Multi-engine orchestration (`rules`, `gemini`, `openai_compat`, `hybrid`) with per-section fallback and post-hoc verbatim quote grounding (`char_start`, `char_end`, 1-based PDF `page_offsets`).
- Document ingestion pipeline for `.pdf`, `.docx`, and `.txt` with magic-byte sniffing, XXE/zip-bomb checks, and SHA-256 deduplication.
- Bundled demo contracts (`samples/`), 18-contract evaluation harness (`scripts/evaluate.py`, `eval/benchmark.json`), Markdown/JSON export, and GitHub Actions CI.