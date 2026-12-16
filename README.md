# Vakeel Contract API

[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)](.github/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-Async%20REST%20%2B%20SSE-009688?logo=fastapi&logoColor=white)](app/main.py)
[![MongoDB](https://img.shields.io/badge/MongoDB-8.0%20Async%20PyMongo-47A248?logo=mongodb&logoColor=white)](app/database.py)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

An asynchronous, production-oriented **contract review and legal risk analysis backend** built with FastAPI, native async PyMongo, Pydantic v2, and a pluggable **Hybrid (Symbolic Rules + LLM)** analysis engine.

Vakeel ingests `.pdf`, `.docx`, and `.txt` contracts, extracts structured clauses and party-perspective risks, grounds every extracted quote back to exact character spans and PDF page numbers, and coordinates concurrent analyses using server-time fenced leases and an immutable run-history log.

> **Disclaimer:** Vakeel Contract API is built to assist human reviewers and legal workflows. Its outputs do not constitute formal legal advice.

---

## Architecture Overview

```mermaid
flowchart LR
    Client["HTTP / SSE / CLI Client"]
    MW["Middleware<br/>X-Request-ID · MaxBodySize · CORS"]
    Routes["Thin HTTP Adapters<br/>/contracts · /analysis · /metrics"]
    Svc["Domain Services<br/>contracts_service · analysis_service<br/>orchestrator · report_exporter"]
    Reg["EngineRegistry (app.state)"]
    Rules["RulesEngine<br/>rules/core.yaml + rules/in.yaml"]
    Gemini["GeminiEngine<br/>(google-genai)"]
    OAI["OpenAICompatAnalyzer<br/>(OpenAI · Groq · OpenRouter · Ollama · vLLM)"]
    Hybrid["HybridEngine<br/>(Rule Priors + LLM Legal Verification)"]
    Repos["Repositories<br/>contracts · analysis · analysis_runs"]
    Mongo[("MongoDB 8.0<br/>contracts · analysis · analysis_runs")]

    Client --> MW --> Routes --> Svc
    Svc --> Reg
    Reg --> Rules
    Reg --> Gemini
    Reg --> OAI
    Reg --> Hybrid
    Hybrid --> Rules
    Hybrid --> Gemini
    Hybrid --> OAI
    Svc --> Repos --> Mongo
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the fenced-lease state machine, MongoDB schema/index design, and multi-worker scaling notes.

---

## Engineering Highlights

| Area | What Is Implemented | Key Files |
| :--- | :--- | :--- |
| **Fenced Distributed Leases** | Atomic server-time (`$$NOW`) MongoDB aggregation-pipeline lease acquisition, monotonic `analysis_fence` counters, 30s background heartbeats, startup stale-lease recovery, and lease-fenced contract deletion to prevent TOCTOU races | `app/repository/analysis.py`, `app/database.py`, `app/service/contracts_service.py` |
| **Pluggable Multi-Engine AI** | Strategy protocol supporting **Hybrid** (`rules` + LLM), **Google Gemini** (`google-genai`), **OpenAI-compatible** endpoints (with `json_schema` mode + automatic `json_object` fallback), and an **Offline YAML Rules** engine with per-run scan caching | `app/service/engines/hybrid.py`, `app/service/engines/gemini.py`, `app/service/engines/openai_compat.py`, `app/service/engines/rules.py` |
| **Indian Statutory Rule Packs** | Anti-ReDoS bounded-regex YAML loader covering **Indian Contract Act, 1872** (Sections 27, 28, 74), **Arbitration and Conciliation Act, 1996** (Section 12(5)), and **Indian Stamp Act, 1899** (Section 35), auto-activated on Indian legal markers | `rules/in.yaml`, `rules/core.yaml`, `app/service/engines/rule_loader.py` |
| **Post-Hoc Evidence Grounding** | Normalizes smart quotes and whitespace with a character-index map to verify verbatim LLM quotes, attach `char_start`, `char_end`, and 1-based PDF `page` numbers, and emit warnings for paraphrased quotes | `app/service/orchestrator.py`, `app/service/document_parser.py` |
| **Graceful Degradation & Provenance** | Per-section `FALLBACK_TO_RULES=true` resilience, partial-run section merging without wiping prior results, per-section `section_meta` provenance (engine, model, version, risk perspective), and immutable `analysis_runs` diffing | `app/service/orchestrator.py`, `app/repository/analysis_runs.py` |
| **Defense-in-Depth Security** | Constant-time API key checks (`hmac.compare_digest` without early exit), SHA-256 `owner_id` tenant isolation, explicit public allowlist models, magic-byte file sniffing, XXE/zip-bomb `.docx` guards, streaming body-size limits, and `<contract>` delimiter sanitization | `app/security.py`, `app/middleware.py`, `app/service/document_parser.py`, `app/service/prompt.py` |
| **Observability & Exports** | Prometheus `GET /metrics` (latency histograms, section/fallback counters, LLM token usage, active jobs), structured JSON logs with `X-Request-ID`, Server-Sent Events (`/events`), and Markdown legal brief exports (`/export`) | `app/metrics.py`, `app/logging_config.py`, `app/service/report_exporter.py` |

---

## Quickstart (Zero API Keys Required)

Vakeel works completely offline out of the box with `ANALYZER=rules` and automatically enables `gemini`, `openai_compat`, and `hybrid` when provider credentials are configured.

### Option 1: Docker Compose (API + MongoDB 8.0)

```bash
cp .env.example .env
# Edit .env if you want to enable auth or add GEMINI_API_KEY / OPENAI_COMPAT_*
docker compose up --build -d

# Check readiness
curl -s http://localhost:8000/ready
```

Open interactive API docs at **http://localhost:8000/docs**.

### Option 2: Local Python Environment

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env
uvicorn app.main:app --reload
```

### Option 3: Zero-Database CLI (`.txt`, `.pdf`, or `.docx`)

```bash
MONGODB_URI=mongodb://localhost:27017 ANALYZER=rules \
  python -m scripts.analyze_contract samples/indian_msa.txt --perspective "the Vendor"
```

---

## End-to-End API Walkthrough

Assuming `AUTH_ENABLED=false` locally (when `AUTH_ENABLED=true`, pass `-H "X-API-Key: <your-key>"` on every request):

```bash
# 1. Upload a contract (.pdf, .docx, or .txt)
CONTRACT_ID=$(curl -s -F "file=@samples/indian_msa.txt" \
  http://localhost:8000/contracts/upload | python3 -c "import sys, json; print(json.load(sys.stdin)['contract_id'])")

# 2. Run a synchronous analysis from the Vendor's perspective using the offline rules engine
curl -s -X POST \
  "http://localhost:8000/analysis/analyze/${CONTRACT_ID}?engine=rules&perspective=the%20Vendor" | jq .

# 3. Or launch an async background job (202 Accepted) and stream progress over SSE
curl -i -X POST "http://localhost:8000/analysis/${CONTRACT_ID}/jobs" \
  -H "Content-Type: application/json" \
  -d '{"types": ["clauses", "risks"], "perspective": "the Client", "engine": "rules"}'

curl -N "http://localhost:8000/analysis/${CONTRACT_ID}/events"

# 4. Inspect immutable run history and compare two runs side-by-side
curl -s "http://localhost:8000/analysis/${CONTRACT_ID}/runs" | jq .
curl -s "http://localhost:8000/analysis/${CONTRACT_ID}/compare?run_a=<RUN_A_ID>&run_b=<RUN_B_ID>" | jq .

# 5. Export a lawyer-ready Markdown review brief
curl -s "http://localhost:8000/analysis/${CONTRACT_ID}/export?format=markdown" -o review_brief.md
```

---

## Analysis Engines

| Engine | Requirement | How It Works |
| :--- | :--- | :--- |
| `rules` | None (offline) | Segments numbered clauses and evaluates YAML rule packs (`rules/core.yaml`, `rules/in.yaml`) with bounded regexes. Deterministic, sub-5ms, zero token cost. |
| `gemini` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Structured JSON decoding via `google-genai`, sliding-window RPM/TPM budgeting, exponential backoff with jitter, and optional `GEMINI_FALLBACK_MODEL`. |
| `openai_compat` | `OPENAI_COMPAT_BASE_URL` + `OPENAI_COMPAT_MODEL` | Works with OpenAI, Groq, OpenRouter, Ollama, and vLLM. Supports `json_schema` mode with HTTP 400 fallback to `json_object`, plus per-request in-memory `X-LLM-API-Key` headers. |
| `hybrid` | Any configured LLM engine | Runs `RulesEngine` once to produce structured statutory/commercial screening priors, passes them into the LLM inside sanitized `<rule_screening>` tags for contextual legal verification (e.g., statutory exceptions), and links `rule_id` provenance back onto confirmed findings. |

When `ANALYZER=auto` (default), the server selects `gemini` → `openai_compat` → `rules` based on configured credentials. When `FALLBACK_TO_RULES=true`, any individual section that fails on an LLM engine degrades to `rules`, records its provenance in `section_meta`, and marks the overall status `partial`.

---

## API Reference

### Contracts (`/contracts`)
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/contracts/upload` | Upload `.pdf`, `.docx`, or `.txt`. Enforces size limits, magic-byte sniffing, XXE/zip-bomb checks, and per-owner SHA-256 deduplication. |
| `GET` | `/contracts/` | Paginated contract list (`limit`, `offset`), newest first, scoped to caller's `owner_id`. |
| `GET` | `/contracts/{contract_id}` | Fetch public contract metadata allowlist (raw text and disk paths are excluded). |
| `DELETE` | `/contracts/{contract_id}` | Atomically fence and delete a contract, its materialized analysis, immutable run history, and any retained file (`409` if an analysis is active). |

### Analysis (`/analysis`)
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/analysis/analyze/{contract_id}` | Synchronous analysis (`types`, `perspective`, `engine`, optional `X-LLM-API-Key` header). |
| `POST` | `/analysis/{contract_id}/jobs` | Start background analysis (`202 Accepted` with `Location` header, `409` on active lease, `503` at concurrency cap). |
| `GET` | `/analysis/{contract_id}/status` | Current job state (`idle`, `in_progress`, `succeeded`, `failed`), last run metadata, and sanitized failure details. |
| `GET` | `/analysis/{contract_id}/events` | Real-time Server-Sent Events (`text/event-stream`) stream of status transitions until terminal state. |
| `GET` | `/analysis/{contract_id}` | Fetch saved materialized analysis with per-section `section_meta`, quote offsets, and PDF page numbers. |
| `GET` | `/analysis/{contract_id}/runs` | Paginated immutable run history (`limit`, `offset`), newest first. |
| `GET` | `/analysis/{contract_id}/compare` | Compare two runs (`run_a`, `run_b`) across extracted clauses, risk counts, severity breakdowns, rule IDs, and warnings. |
| `GET` | `/analysis/{contract_id}/export` | Export saved analysis as a downloadable Markdown review brief (`format=markdown`) or JSON (`format=json`). |

### Operations
| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Service name, version, and OpenAPI docs link. |
| `GET` | `/health` | Liveness probe (process health only; does not touch MongoDB). |
| `GET` | `/ready` | Readiness probe (pings MongoDB; returns `503` if unreachable). |
| `GET` | `/metrics` | Prometheus 0.0.4 exposition metrics (disable via `METRICS_ENABLED=false`). |

---

## Benchmark & Evaluation (`scripts/evaluate.py`)

`eval/benchmark.json` contains **18 CUAD-aligned and India-law contracts**, including adversarial cases: valid during-term non-competes, Section 27 sale-of-goodwill carve-outs, balanced three-member arbitration tribunals, clean mutual NDAs, and embedded prompt-injection payloads.

Reproduce locally:

```bash
python -m scripts.evaluate --engines rules --dataset eval/benchmark.json
# Or compare engines side-by-side when LLM credentials are configured:
python -m scripts.evaluate --engines rules gemini hybrid --dataset eval/benchmark.json
```

### Verified Offline Baseline (`rules` on `eval/benchmark.json`, 18 contracts)

| Clause Type | Precision | Recall | F1 |
| :--- | ---: | ---: | ---: |
| `payment` | 1.00 | 1.00 | 1.00 |
| `termination` | 1.00 | 1.00 | 1.00 |
| `confidentiality` | 1.00 | 0.92 | 0.96 |
| `liability_indemnification` | 1.00 | 0.91 | 0.95 |
| `force_majeure` | 1.00 | 1.00 | 1.00 |
| `governing_law_jurisdiction` | 1.00 | 1.00 | 1.00 |
| **Micro Average** | **1.00** | **0.97** | **0.99** |
| **Macro F1** | — | — | **0.99** |
| **Risk Rules (Micro)** | **0.84** | **0.97** | **0.90** |

| Engine | Quote Grounding | Adversarial Traps Passed | Avg Latency | p95 Latency | Tokens |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `rules` | 100.0% (81/81) | 12/12 | 1.4 ms | 2.2 ms | 0 |

*(Note: Latency figures were measured on local Linux hardware and will vary by host CPU.)*

---

## Configuration

All runtime settings are validated at startup via Pydantic Settings (`app/config.py`). See `.env.example` for defaults.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `MONGODB_URI` | *(required)* | MongoDB connection string (`SecretStr`, masked in logs/reprs). |
| `MONGODB_DB` | `mydb` | Target MongoDB database name. |
| `AUTH_ENABLED` | `true` | Enforce `X-API-Key` auth and per-owner tenant scoping. Refuses to start if `true` with empty/short `API_KEYS`. |
| `API_KEYS` | `None` | Comma-separated API keys (minimum 16 characters each). |
| `ANALYZER` | `auto` | Default engine: `auto`, `rules`, `gemini`, `openai_compat`, or `hybrid`. |
| `FALLBACK_TO_RULES` | `true` | Degrade failed LLM sections individually to `rules`. |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | `None` | Google Gemini API key. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary Gemini model (with optional `GEMINI_FALLBACK_MODEL`). |
| `GEMINI_RPM` / `GEMINI_TPM` | `5` / `250000` | Client-side sliding-window request and token budgets (`0` disables). |
| `OPENAI_COMPAT_BASE_URL` | `None` | Base URL for OpenAI-compatible provider (e.g. `http://localhost:11434/v1`). |
| `OPENAI_COMPAT_MODEL` | `None` | Model identifier for the OpenAI-compatible provider. |
| `OPENAI_COMPAT_API_KEY` | `None` | Optional server-side bearer token (also overridable per request via `X-LLM-API-Key`). |
| `OPENAI_COMPAT_RESPONSE_FORMAT` | `json_object` | `json_object` (broadest compatibility) or `json_schema` (auto-falls back to `json_object` on HTTP 400). |
| `OPENAI_COMPAT_RPM` / `OPENAI_COMPAT_TPM` | `0` / `0` | Optional client-side rate limits for `openai_compat`. |
| `RATE_LIMIT_PER_MINUTE` | `120` | General per-client request limit (`0` disables). |
| `ANALYSIS_RATE_LIMIT_PER_HOUR` | `30` | Stricter per-client analysis limit (`0` disables). |
| `MAX_CONCURRENT_JOBS` | `8` | Process-wide concurrent background job cap. |
| `STORE_ORIGINAL_FILES` | `false` | Retain original uploaded files on disk after text extraction. |
| `MAX_PDF_PAGES` / `MAX_CONTRACT_CHARS` | `500` / `2000000` | Document size bounds enforced on upload and analysis. |
| `CORS_ORIGINS` | `None` | Optional comma-separated allowed CORS origins. |
| `TRUST_PROXY_HEADERS` | `false` | Trust `X-Forwarded-For` for IP rate limiting behind a reverse proxy. |
| `LOG_FORMAT` | `text` | `text` or `json` (one JSON log object per line with `request_id` and structured extra fields). |
| `METRICS_ENABLED` | `true` | Expose Prometheus metrics at `GET /metrics`. |
| `SSE_POLL_INTERVAL_SECONDS` | `0.5` | Poll interval for `GET /analysis/{contract_id}/events`. |

---

## Testing, Quality & CI

GitHub Actions (`.github/workflows/ci.yml`) runs five automated jobs on every push and pull request:
1. **Lint & Type-Check:** `ruff check app tests scripts` and `mypy`.
2. **Test Matrix (Python 3.11 & 3.12):** Full `pytest` suite including real MongoDB 8.0 lease/index integration tests and an **85% minimum coverage gate**.
3. **Secret-Free Rules Smoke Test:** Verifies the rules engine tests and CLI run cleanly without any LLM API keys.
4. **Dependency Audit:** `pip-audit -r requirements.txt`.
5. **Docker Build & Readiness Probe:** Builds the container image, starts MongoDB + API, and waits for `GET /ready` to return `200`.

### Run Locally

```bash
# Lint & static type checking
ruff check app tests scripts
mypy

# Full unit & API test suite with branch coverage
pytest --cov=app --cov-report=term-missing

# Real MongoDB 8.0 lease, fencing, and index integration tests (uses a disposable Docker container)
bash tests/run_mongodb_integration.sh
```

---

## Project Structure

```text
vakeel-contract/
├── app/
│   ├── main.py                  # FastAPI lifespan, middleware stack, /health, /ready, /metrics
│   ├── config.py                # Pydantic Settings validation & secret masking
│   ├── database.py              # AsyncMongoClient, index guards, $$NOW lease expressions, recovery
│   ├── security.py              # Constant-time API key auth & SHA-256 owner scoping
│   ├── ratelimit.py             # Sliding-window per-owner / proxy-aware IP limiter
│   ├── middleware.py            # X-Request-ID + latency metrics + streaming MaxBodySize guard
│   ├── metrics.py               # Thread-safe Prometheus 0.0.4 registry
│   ├── logging_config.py        # Text & structured JSON log formatters
│   ├── models.py                # Public API allowlist & response schemas
│   ├── routes/                  # Thin HTTP adapters (contracts, analysis, SSE, export, compare)
│   ├── repository/              # MongoDB repositories (contracts, analysis, analysis_runs)
│   └── service/
│       ├── analysis_service.py  # Sync/async jobs, lease heartbeat, SSE streaming, diffing
│       ├── contracts_service.py # Streaming upload, dedup, lease-fenced delete
│       ├── document_parser.py   # PDF (with page offsets), DOCX (zip-bomb/XXE safe), TXT
│       ├── orchestrator.py      # Concurrent section execution, quote verification, fallback
│       ├── report_exporter.py   # Markdown legal review brief renderer
│       ├── prompt.py            # Versioned prompts & delimiter sanitization
│       ├── schemas.py           # Public vs. stripped LLM Pydantic schemas
│       └── engines/             # RulesEngine, GeminiEngine, OpenAICompatAnalyzer, HybridEngine
├── rules/                       # core.yaml & in.yaml (Indian Contract Act & Arbitration Act)
├── eval/                        # cuad_sample.json & 18-contract benchmark.json
├── samples/                     # indian_msa.txt & mutual_nda.txt
├── scripts/                     # CLI analyzer & precision/recall/grounding evaluator
├── docs/ARCHITECTURE.md         # System diagrams, fencing invariants, scaling guide
├── tests/                       # Unit, API, regression, and MongoDB 8.0 integration suites
├── Dockerfile
├── docker-compose.yml
└── .github/workflows/ci.yml
```

---

## License

Released under the [MIT License](LICENSE).