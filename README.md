# Vakeel Contract

[![CI](https://github.com/sujeetv-125/vakeel-contract/actions/workflows/ci.yml/badge.svg)](https://github.com/sujeetv-125/vakeel-contract/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)

**AI-assisted contract review API built with FastAPI, MongoDB and Google Gemini.**

Upload a PDF or TXT contract, and the API extracts its text, stores it, and runs four structured Gemini analyses: general review, clause extraction, risk assessment and a plain-language summary. Analyses run as background jobs; you poll for progress and fetch the validated JSON result.

> **Status:** a backend portfolio project. It is hardened for a single-node deployment but is not a substitute for review by a qualified legal professional, and it should not be used with confidential real-world contracts without the privacy review described in [Security and privacy](#security-and-privacy).

## Highlights

| Area | What is implemented |
| --- | --- |
| **Concurrency control** | MongoDB-backed leases with fencing tokens and server-side time (`$$NOW`), so a stalled or duplicate run can never overwrite a newer run's results. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). |
| **Async jobs** | `POST /analysis/{id}/jobs` returns `202` immediately; progress via `GET /analysis/{id}/status`. Failures are recorded atomically with the lease release; running jobs are drained or cancelled on shutdown. |
| **Security** | API-key auth (constant-time compare), per-key data isolation, per-key rate limits, request-size guard (including chunked bodies), content sniffing, page caps, sanitized error messages. The app refuses to start unauthenticated unless that is explicit. |
| **AI reliability** | Pydantic-validated structured output, partial results, retry with backoff, quota-aware fallback model, client-side RPM/TPM pacing, prompt-injection-aware prompts, clause-quote verification, `prompt_version` recorded on every run. |
| **Quality gates** | 230+ tests (about 90% coverage), ruff, mypy, dependency audit, real-MongoDB integration tests and a Docker smoke test in CI. |
| **Operations** | `/health` and `/ready` probes, JSON logs, request IDs, non-root multi-stage Dockerfile, pinned dependencies. |

## Quick start

Requires Python 3.11+, Docker (for MongoDB) and a [Gemini API key](https://aistudio.google.com/apikey).

```bash
git clone https://github.com/sujeetv-125/vakeel-contract.git
cd vakeel-contract

python3 -m venv .venv && source .venv/bin/activate      # Windows: py -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

cp .env.example .env        # then set GEMINI_API_KEY and API_KEYS in .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # paste the output as API_KEYS

docker compose up -d mongodb
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/docs>, click **Authorize**, and paste your API key.

Prefer containers for everything?

```bash
docker compose --profile app up --build      # MongoDB + API on http://127.0.0.1:8000
```

> The API refuses to start if `API_KEYS` is empty. For throwaway experiments only, set `AUTH_ENABLED=false`.

## Typical workflow

```bash
export API_KEY="<your key>"
BASE=http://127.0.0.1:8000

# 1. Upload (identical re-uploads return the existing contract with "duplicate": true)
curl -s -H "X-API-Key: $API_KEY" -F "file=@./sample-contract.pdf" $BASE/contracts/upload
#   -> {"contract_id": "6650...", "sha256": "...", "duplicate": false, ...}

# 2. Start an analysis job (returns 202 immediately)
curl -s -X POST -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"types": ["risks", "summary"], "perspective": "the Client"}' \
  $BASE/analysis/6650.../jobs

# 3. Poll until state is "succeeded" or "failed"
curl -s -H "X-API-Key: $API_KEY" $BASE/analysis/6650.../status
#   -> {"state": "in_progress"} ... {"state": "succeeded", "last_run": {...}}

# 4. Read the result
curl -s -H "X-API-Key: $API_KEY" $BASE/analysis/6650...
```

## API reference

All routes except `/`, `/health`, `/ready` and the docs require the `X-API-Key` header. Interactive docs: `/docs`.

### Operations

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Name and version. |
| `GET` | `/health` | Liveness: the process is up. |
| `GET` | `/ready` | Readiness: MongoDB answers a ping (`503` otherwise). |

### Contracts

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/contracts/upload` | Multipart upload (`file` field; PDF or TXT, max 10 MB). Returns `contract_id`. |
| `GET` | `/contracts/?limit=20&offset=0` | Page of your contracts, newest first, with `total`. `limit` 1-100. |
| `GET` | `/contracts/{id}` | One contract (public fields only). |
| `DELETE` | `/contracts/{id}` | Delete the contract, its analysis and any retained file. `409` while an analysis is running. |

Upload errors: `400` bad name, extension or empty file; `413` too large; `415` content does not match the extension; `422` unreadable, encrypted, too many pages or too much text.

### Analysis

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/analysis/{id}/jobs` | **Preferred.** Start a background analysis. Optional JSON body `{"types": [...], "perspective": "..."}`. `202` with `status_url`; `409` if one is already running; `503` (with `Retry-After`) if the server is at capacity. |
| `GET` | `/analysis/{id}/status` | `state`: `idle`, `in_progress`, `succeeded` or `failed`, plus `last_run` and, after a failure, a sanitized `failure`. |
| `GET` | `/analysis/{id}` | The saved analysis. |
| `POST` | `/analysis/analyze/{id}` | Blocking variant: waits for the result, which can take minutes. Accepts `?types=risks&types=summary&perspective=...`. |

Analysis types: `general`, `clauses`, `risks`, `summary`. Each type is one Gemini request, so requesting fewer stretches a free-tier quota.

A result's `status` is `complete` or `partial` (some sections failed; see `errors`). Re-running a subset merges only those sections, and a failed re-run never discards earlier results or marks the contract `failed`.

Rate limits return `429` with `Retry-After`.

## Configuration

Set values in `.env` or the environment. See [.env.example](.env.example).

| Variable | Default | Description |
| --- | --- | --- |
| `MONGODB_URI` | required | MongoDB connection string. |
| `MONGODB_DB` | `mydb` | Database name. |
| `GEMINI_API_KEY` | required for analysis | Gemini key (`GOOGLE_API_KEY` is also accepted). |
| `API_KEYS` | required unless auth is off | Comma-separated client keys, at least 16 characters each. |
| `AUTH_ENABLED` | `true` | `false` disables authentication (local experiments only). |
| `RATE_LIMIT_PER_MINUTE` | `120` | Requests per minute per key (per IP when auth is off). `0` disables. |
| `ANALYSIS_RATE_LIMIT_PER_HOUR` | `30` | Analysis runs per hour per key. `0` disables. |
| `MAX_CONCURRENT_JOBS` | `8` | Background analyses per process. |
| `STORE_ORIGINAL_FILES` | `false` | Keep uploaded files on disk after text extraction. |
| `MAX_PDF_PAGES` | `500` | Reject longer PDFs before extracting text. |
| `LOG_FORMAT` | `text` | `json` for structured logs. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary model. |
| `GEMINI_FALLBACK_MODEL` | unset | Used on quota exhaustion or overload. |
| `GEMINI_RPM` / `GEMINI_TPM` | `5` / `250000` | Client-side pacing. Match your project's real quota; `0` disables. |
| `GEMINI_TIMEOUT_SECONDS`, `GEMINI_MAX_RETRIES`, `GEMINI_MAX_OUTPUT_TOKENS`, `GEMINI_MAX_INPUT_CHARS`, `GEMINI_MAX_CONCURRENCY`, `GEMINI_STORE`, `GEMINI_THINKING_LEVEL` | see `.env.example` | Request tuning. |

## Architecture

```mermaid
flowchart LR
    C[Client] -->|X-API-Key| API[FastAPI]
    API -->|upload| P[Validate, sniff, extract text]
    P --> M[(MongoDB)]
    API -->|POST /jobs - 202| L{Claim fenced lease}
    L -->|ok| J[Background job]
    J --> G[Gemini: general, clauses, risks, summary]
    G --> V[Validate schema and quotes]
    V -->|fenced write| M
    J -->|release lease and record failure| M
    C -->|GET /status, GET result| API
    API --> M
```

Routes live in `app/routes`, the Gemini integration in `app/service`, persistence helpers in `app/database.py`. The lease and fencing design, data model, security model, scaling limits and the analysis-ID migration procedure are documented in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Development

```bash
make install     # pip install -r requirements-dev.txt
make check       # ruff + mypy + tests with the 85% coverage gate (what CI runs)
make test        # tests only
make integration # real-MongoDB tests in a throwaway Docker container
make audit       # pip-audit on pinned dependencies
```

Tests use fake collections for speed; `tests/test_mongodb_integration.py` verifies the lease logic against a real MongoDB and runs in CI against a service container (set `VAKEEL_TEST_MONGODB_URI` to run it yourself).

```text
app/
  main.py  config.py  database.py  models.py  security.py  ratelimit.py  middleware.py  logging_config.py
  routes/    contracts.py  analysis.py
  service/   document_parser.py  gemini_analyze.py  prompt.py  schemas.py
scripts/     analyze_contract.py        # CLI: python -m scripts.analyze_contract contract.txt
tests/       unit, API (ASGI) and real-MongoDB integration tests
docs/        ARCHITECTURE.md
```

## Operational notes and known limits

- **Run one worker per container.** Rate limits and the background-job cap live in process memory. Correctness of analysis results does not depend on this (fencing is enforced by MongoDB), but limits become per-process if you scale out. Move them to Redis (or a gateway) before running several replicas.
- **Jobs are in-process.** If the server stops mid-run, the lease expires within two minutes and the contract can be analyzed again; on a clean shutdown running jobs are cancelled, their leases released and the failure recorded. A durable queue (ARQ, Celery) is the next step if jobs must survive restarts.
- Behind a proxy, run uvicorn with `--proxy-headers` (the Docker image does) so rate limiting sees client IPs.
- Contracts created before authentication was enabled have no owner and are invisible to API keys. Backfill `owner_id` or re-upload.
- Not implemented: OCR for scanned PDFs, DOCX, page-level source references, analysis history, a frontend. AI output can be incomplete or wrong; quote matching is a limited warning check, not proof of grounding.

## Security and privacy

- Authentication is an API key per client; contracts are scoped to the key that uploaded them. Keys are never stored, only a one-way owner ID.
- Contract text is sent to the Gemini API. Review Google's current data-use terms and your obligations before processing sensitive documents. Extracted text is stored in plaintext in MongoDB; use disk encryption or MongoDB encryption in any real deployment.
- Original uploads are deleted right after text extraction unless `STORE_ORIGINAL_FILES=true`.
- Error responses never include provider error bodies or stack traces.
- The Compose credentials are for local development only.

## Roadmap

- [x] Authentication, per-key ownership and rate limiting
- [x] Upload hardening, de-duplication, pagination, deletion
- [x] Background analysis jobs with status endpoint
- [x] CI, Docker image, health probes, structured logs
- [ ] Redis-backed rate limiter and durable job queue
- [ ] Evidence quotes and page references for every finding
- [ ] Evaluation harness against a public clause dataset (e.g. CUAD)
- [ ] DOCX support and OCR
- [ ] Analysis history and contract comparison

## Contributing

1. Fork and branch: `git checkout -b feature/your-change`.
2. `make check` must pass.
3. Open a pull request describing the change and how you verified it.

## License

[MIT](LICENSE)
