# Vakeel Contract

[![CI](https://github.com/sujeetv-125/vakeel-contract/actions/workflows/ci.yml/badge.svg)](https://github.com/sujeetv-125/vakeel-contract/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688)
![MongoDB](https://img.shields.io/badge/MongoDB-8.0-47A248)
![License](https://img.shields.io/badge/license-MIT-green)

**An API and CLI that reads PDF or TXT contracts, extracts key clauses, flags risky terms, and writes a plain-English summary—offline out of the box, or powered by Google Gemini / any OpenAI-compatible LLM.**

---

## What is this? (In plain English)

Reading a 15-page service agreement, NDA, or employment contract to check for hidden traps (uncapped liability, one-sided termination, unenforceable non-competes, missing clauses) takes time.

**Vakeel Contract** automates that first-pass review:

1. **You give it a contract** (a `.pdf` or `.txt` file).
2. **It extracts the text** and tracks which page each paragraph came from.
3. **It produces four structured JSON reports**:
   - **General overview** — contract type, parties, roles, effective date, key terms, and plain-language summary.
   - **Clause extraction** — verbatim quotes for `payment`, `termination`, `confidentiality`, `liability_indemnification`, `force_majeure`, and `governing_law_jurisdiction`, along with missing clause types and exact character/page locations.
   - **Risk assessment** — severity-ranked risks (`critical`, `high`, `medium`, `low`), why each matters, and suggested negotiation points—optionally tailored to one side (for example, `"the Vendor"` or `"the Client"`).
   - **Executive summary** — obligations grouped by party, key dates/amounts, and whether signature blocks look blank.

You do **not** need an AI API key or a database just to try it. It ships with a deterministic **YAML rules engine** (including an Indian law pack covering sections of the Indian Contract Act, 1872 and Arbitration and Conciliation Act, 1996) that runs completely offline. When you want deeper language understanding, plug in **Google Gemini**, **OpenAI**, **Groq**, **OpenRouter**, or local **Ollama / vLLM**.

> **Note:** Vakeel Contract is a backend engineering project meant to speed up first-pass review. It is not legal advice and does not replace a qualified lawyer.

---

## Try it in 60 seconds (no API keys, no database)

Requires **Python 3.11 or 3.12**.

```bash
git clone [https://github.com/sujeetv-125/vakeel-contract.git](https://github.com/sujeetv-125/vakeel-contract.git)
cd vakeel-contract
```

Create a virtual environment and install dependencies:

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

**Windows (PowerShell):**
```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

Run the offline demo on the bundled Indian Master Services Agreement (`samples/indian_msa.txt`):

**Linux / macOS:**
```bash
make demo
```

**Windows (or anywhere without `make`):**
```bash
python -c "import os, subprocess, sys; os.environ.update({'MONGODB_URI': 'mongodb://localhost:27017', 'ANALYZER': 'rules'}); sys.exit(subprocess.call([sys.executable, '-m', 'scripts.analyze_contract', 'samples/indian_msa.txt', '--perspective', 'the Vendor']))"
```

### What the output looks like

Running the demo against `samples/indian_msa.txt` produces validated JSON like this (trimmed for readability):

```json
{
  "contract_id": "indian_msa.txt",
  "engine": "rules",
  "model": "rules",
  "status": "complete",
  "warnings": [
    "Keyword-based analysis: no language understanding; verify against the source."
  ],
  "clauses": {
    "clauses": [
      {
        "clause_type": "payment",
        "clause_number": "1",
        "clause_text": "1. Payment Terms\nThe Client shall pay INR 5,00,000 within 30 days of invoice receipt. Applicable GST shall be charged extra on each invoice.",
        "rule_id": "clause.payment",
        "char_start": 236,
        "char_end": 376,
        "page": null
      }
    ],
    "missing_clause_types": ["liability_indemnification", "force_majeure"]
  },
  "risks": {
    "overall_risk_level": "critical",
    "risks": [
      {
        "category": "legal",
        "severity": "high",
        "clause_number": "4",
        "rule_id": "in.risk.post_termination_non_compete",
        "description": "Post-termination non-compete restriction may be void under Section 27 of the Indian Contract Act, 1872.",
        "mitigation": "Replace post-termination non-competes with narrowly tailored confidentiality, IP protection, and reasonable non-solicitation covenants, and consult Indian counsel."
      }
    ]
  }
}
```

---

## Run the full Web API (Step-by-step)

To upload PDFs/TXTs, store contracts in MongoDB, run background analysis jobs, and use the interactive web docs, you need **Docker** (for MongoDB) plus an API key of your own choosing.

### Step 1: Create your `.env` file

```bash
cp .env.example .env
```

Generate a random API key (used to protect your API endpoints) and paste it into `API_KEYS=` inside `.env`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

*(Optional: If you want to use Google Gemini instead of the offline rules engine, also set `GEMINI_API_KEY=...` in `.env`.)*

### Step 2: Start MongoDB and the API

**Option A — Everything in Docker (easiest):**
```bash
docker compose --profile app up --build
```

**Option B — MongoDB in Docker, API running locally with auto-reload:**
```bash
docker compose up -d mongodb
uvicorn app.main:app --reload
```

> Make sure `MONGODB_URI` in `.env` uses `localhost` when running `uvicorn` on your host machine, and `mongodb` when running the API inside Docker Compose.

### Step 3: Use it in your browser (no `curl` required)

1. Open **<http://127.0.0.1:8000/docs>**.
2. Click the green **Authorize** button at the top right, paste your `API_KEYS` value, and click **Authorize**.
3. Open **`POST /contracts/upload`**, click **Try it out**, pick `samples/indian_msa.txt` (or any PDF/TXT contract), and click **Execute**. Copy the returned `contract_id`.
4. Open **`POST /analysis/{contract_id}/jobs`**, paste the `contract_id`, click **Execute** (returns `202 Accepted` immediately).
5. Open **`GET /analysis/{contract_id}/status`** until `state` becomes `"succeeded"`, then fetch the full report from **`GET /analysis/{contract_id}`**.

### Step 4: Or use `curl` from the terminal

```bash
export API_KEY="<paste your API_KEYS value>"
BASE="[http://127.0.0.1:8000](http://127.0.0.1:8000)"

# 1. Upload a contract (re-uploading the same file returns the existing ID with "duplicate": true)
curl -s -H "X-API-Key: $API_KEY" \
  -F "file=@./samples/indian_msa.txt" \
  "$BASE/contracts/upload"

# 2. Start a background analysis job (replace <ID> with contract_id from step 1)
curl -s -X POST -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"types": ["clauses", "risks", "summary"], "perspective": "the Vendor", "engine": "rules"}' \
  "$BASE/analysis/<ID>/jobs"

# 3. Check progress
curl -s -H "X-API-Key: $API_KEY" "$BASE/analysis/<ID>/status"

# 4. Read the completed analysis
curl -s -H "X-API-Key: $API_KEY" "$BASE/analysis/<ID>"
```

---

## Choosing an analysis engine

Set the default engine via `ANALYZER` in `.env`, or override it per request (`{"engine": "rules"}` on `/jobs`, or `?engine=rules` on `/analyze/{id}`).

| Engine | Setup needed | Best for | Tradeoffs |
| --- | --- | --- | --- |
| **`rules`** | None (built-in) | Instant offline screening, zero cost, CI/demos, Indian Contract Act checks. | Keyword/regex matching only—does not understand unusual phrasing or paraphrased obligations. |
| **`gemini`** | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | Nuanced summaries, non-standard legal drafting, structured JSON output. | Uses external API quota (built-in RPM/TPM pacing and fallback model support). |
| **`openai_compat`** | `OPENAI_COMPAT_BASE_URL` + `OPENAI_COMPAT_MODEL` | OpenAI, Groq, OpenRouter, or self-hosted **Ollama / vLLM** for private LLMs. | Schema adherence varies across smaller local models (retried automatically on validation errors). |
| **`auto`** *(default)* | — | Picks `gemini` if a Gemini key is set, else `openai_compat` if configured, else `rules`. | Works immediately without secrets and upgrades automatically once a key is added. |

**Automatic per-section fallback (`FALLBACK_TO_RULES=true`):**
If an LLM call fails mid-run (for example, free-tier daily quota runs out after 2 of 4 sections), the orchestrator runs `rules` for **only the failed section**, records `section_meta.<section>.engine = "rules"` so provenance stays accurate, adds a warning explaining why, and marks the run `partial`.

**Using Ollama locally in 2 lines of `.env`:**
```env
ANALYZER=openai_compat
OPENAI_COMPAT_BASE_URL=http://localhost:11434/v1
OPENAI_COMPAT_MODEL=llama3.1:8b
```

---

## API reference

All `/contracts/*` and `/analysis/*` routes require the `X-API-Key` header (unless `AUTH_ENABLED=false` for local experiments).

### Health & operations

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | App name, version, and link to `/docs`. |
| `GET` | `/health` | Liveness probe (process is running; does not touch MongoDB). |
| `GET` | `/ready` | Readiness probe (pings MongoDB; returns `503` if unreachable). |

### Contracts

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/contracts/upload` | Multipart upload (`file` field; `.pdf` or `.txt`, max 10 MB). Deduplicates identical files per API key via SHA-256. |
| `GET` | `/contracts/?limit=20&offset=0` | Paginated list of your contracts, newest first (`limit`: 1–100). |
| `GET` | `/contracts/{id}` | Public contract metadata (extracted text and file paths are omitted). |
| `DELETE` | `/contracts/{id}` | Deletes the contract, its analysis, and any retained file (`409` if currently analyzing). |

### Analysis

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/analysis/{id}/jobs` | **Recommended.** Starts a background analysis and returns `202` with `Location` header. Body: `{"types": [...], "perspective": "...", "engine": "..."}`. Optional `X-LLM-API-Key` header for `openai_compat`. |
| `GET` | `/analysis/{id}/status` | Current job state (`idle`, `in_progress`, `succeeded`, or `failed`), `last_run`, and sanitized `failure` details. |
| `GET` | `/analysis/{id}` | Saved analysis including `section_meta` per section and post-hoc clause offsets (`char_start`, `char_end`, `page`). |
| `POST` | `/analysis/analyze/{id}` | Blocking variant that waits for completion (`?types=risks&types=summary&perspective=...&engine=...`). |

---

## Architecture & engineering highlights

```mermaid
flowchart LR
    C[Client] -->|X-API-Key| R[FastAPI Routes]
    R --> CS[Contracts Service]
    CS -->|extract text + PDF page spans| CR[Contracts Repo]
    CR --> M[(MongoDB)]
    R -->|POST /jobs -> 202| AS[Analysis Service]
    AS -->|atomic $$NOW fenced lease| AR[Analysis Repo]
    AR --> M
    AS --> O[Orchestrator]
    O --> REG[EngineRegistry]
    REG --> RU[RulesEngine YAML]
    REG --> G[GeminiEngine]
    REG --> OA[OpenAICompatAnalyzer]
    O -->|per-section fallback| RU
    O -->|post-hoc char_start/end + page| AR
```

Key design decisions (detailed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

- **Thin routes, clean layers:** HTTP handlers in `app/routes/` only parse requests and map domain exceptions (`app/service/errors.py`) to status codes. Business logic lives in `app/service/` and MongoDB queries live in `app/repository/`.
- **MongoDB fenced leases with server time (`$$NOW`):** Long-running analyses hold a 120-second lease in `analysis` renewed every 30 seconds, guarded by a monotonic `analysis_fence`. Every expiration check uses MongoDB's `$$NOW` so host clock drift cannot break exclusivity, and a stalled process cannot overwrite a newer run's results.
- **Post-hoc evidence grounding:** LLM response schemas deliberately omit character offsets and page numbers so models do not fabricate citations. After generation, the orchestrator aligns each quote against the source text and PDF page spans to compute `char_start`, `char_end`, and `page`, warning if a quote looks paraphrased.
- **Bounded-regex safety (ReDoS guard):** `rules/*.yaml` patterns are validated at load time to reject unbounded wildcards (`.*`, `.+`) and nested quantifiers, and rule matching runs inside `asyncio.to_thread` so CPU work does not block the async event loop or lease heartbeat.
- **Hardened uploads & error hygiene:** Streaming + header body-size middleware, magic-byte content sniffing (`%PDF-` / binary-in-TXT checks), PDF page caps, atomic `(owner_id, sha256)` partial unique index deduplication, constant-time API-key comparison, and sanitized client-facing errors.

### Project layout

```text
app/
  main.py            # FastAPI lifespan (config check, EngineRegistry, DB init, job shutdown)
  config.py          # Typed pydantic-settings configuration
  database.py        # PyMongo AsyncMongoClient, indexes, $$NOW lease helpers, startup recovery
  security.py        # Constant-time X-API-Key auth and per-key owner scoping
  ratelimit.py       # In-memory sliding-window rate limiter
  middleware.py      # X-Request-ID propagation and streaming body-size guard
  models.py          # Allowlisted public API request/response models
  repository/        # MongoDB data-access layer (contracts.py, analysis.py)
  routes/            # Thin HTTP routers (contracts.py, analysis.py)
  service/
    contracts_service.py  analysis_service.py  orchestrator.py  document_parser.py  prompt.py  schemas.py  errors.py
    engines/         # AnalysisEngine protocol, EngineRegistry, RulesEngine, GeminiEngine, OpenAICompatAnalyzer
rules/               # Versioned YAML rule packs (core.yaml, in.yaml)
samples/             # Ready-to-run sample contracts (indian_msa.txt, mutual_nda.txt)
eval/                # CUAD-aligned labelled evaluation dataset (cuad_sample.json)
scripts/             # CLI runner (analyze_contract.py) and precision/recall evaluator (evaluate.py)
tests/               # Unit, golden-file, ASGI API, multi-engine contract, and real-MongoDB integration tests
docs/                # Architecture deep dive (ARCHITECTURE.md)
```

---

## Evaluation & benchmarks

`scripts/evaluate.py` measures per-`ClauseType` precision, recall, and F1 against `eval/cuad_sample.json` (6 CUAD-aligned synthetic contracts covering both present and absent clause types):

```bash
make eval                                         # offline rules baseline
python -m scripts.evaluate --engines rules gemini # side-by-side comparison (needs GEMINI_API_KEY)
```

On the bundled 6-contract synthetic benchmark, the `rules` engine baseline achieves `1.00` micro precision/recall across the six clause types. Real-world legal documents with non-standard or implicit phrasing generally yield lower recall on keyword rules than on LLM engines—run `scripts/evaluate.py --dataset <your_file.json>` against your own labelled corpus to measure your specific domain.

---

## Configuration reference

Copy `.env.example` to `.env` to configure the server.

| Variable | Default | Purpose |
| --- | --- | --- |
| `MONGODB_URI` | *required* | MongoDB connection string (`localhost` for host runs, `mongodb` inside Docker Compose). |
| `MONGODB_DB` | `mydb` | Target MongoDB database name. |
| `API_KEYS` | *required when auth is on* | Comma-separated client keys (at least 16 characters each). |
| `AUTH_ENABLED` | `true` | Set `false` for throwaway local testing without `X-API-Key`. |
| `ANALYZER` | `auto` | Default engine: `auto`, `rules`, `gemini`, or `openai_compat`. |
| `FALLBACK_TO_RULES` | `true` | Fall back to `rules` per section if an LLM call fails. |
| `GEMINI_API_KEY` | *optional* | Enables `gemini` (`GOOGLE_API_KEY` is also accepted). |
| `GEMINI_MODEL` / `GEMINI_FALLBACK_MODEL` | `gemini-3.8-flash` / unset | Primary and quota-fallback Gemini models. |
| `GEMINI_RPM` / `GEMINI_TPM` | `5` / `250000` | Client-side pacing (`0` disables). |
| `OPENAI_COMPAT_BASE_URL` / `OPENAI_COMPAT_MODEL` | *optional* | Enables `openai_compat` (server-configured only to prevent SSRF). |
| `OPENAI_COMPAT_API_KEY` | *optional* | Server API key for `openai_compat` (not needed for local Ollama/vLLM). |
| `MAX_CONTRACT_CHARS` | `2000000` | Max extracted character count (`GEMINI_MAX_INPUT_CHARS` still accepted as an alias). |
| `MAX_PDF_PAGES` | `500` | Rejects longer PDFs before extracting text. |
| `MAX_CONCURRENT_JOBS` | `8` | Max concurrent background jobs in this process. |
| `RATE_LIMIT_PER_MINUTE` / `ANALYSIS_RATE_LIMIT_PER_HOUR` | `120` / `30` | Per-key rate limits (`0` disables). |
| `STORE_ORIGINAL_FILES` | `false` | Delete raw uploads right after text extraction unless set `true`. |
| `LOG_FORMAT` | `text` | Set `json` for structured one-line JSON logs. |

---

## Troubleshooting

- **App refuses to start with `AUTH_ENABLED is true but API_KEYS is empty`:** Generate a key with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and add `API_KEYS=<key>` to `.env` (or set `AUTH_ENABLED=false` for local experiments only).
- **MongoDB connection timeout when running `uvicorn` locally:** Check `MONGODB_URI` in `.env`—use `localhost:27017` on your host machine (`mongodb:27017` only works inside Docker Compose's container network).
- **Getting `422` saying `Analysis engine 'gemini' is not configured`:** Either set `GEMINI_API_KEY` in `.env`, or switch to `ANALYZER=rules` / `ANALYZER=auto`.
- **`make` command not found on Windows:** Run the underlying commands directly (`pytest`, `ruff check app tests scripts`, `mypy`, `uvicorn app.main:app --reload`).
- **Scanned image-only PDFs return `422 No extractable text`:** OCR is not currently included; use text-based PDFs or `.txt` files.

---

## Development & testing

```bash
make install     # install runtime + dev dependencies
make check       # ruff + mypy + pytest with 85% coverage gate (matches CI)
make test        # fast unit & ASGI tests (in-memory MongoDB fakes)
make integration # real MongoDB 8.0 lease & unique-index tests in a throwaway Docker container
make demo        # offline rules analysis of samples/indian_msa.txt
make eval        # precision/recall benchmark on eval/cuad_sample.json
make audit       # pip-audit on pinned runtime dependencies
```

---

## Security, privacy & limits

- **Per-key isolation:** API keys are compared in constant time and hashed into a one-way `owner_id`; foreign contract IDs return `404`.
- **Data residency:** With `ANALYZER=rules` (or a self-hosted Ollama/vLLM `openai_compat` endpoint), contract text stays on your infrastructure. With `gemini` or hosted LLM providers, review the provider's data-use terms before sending confidential documents.
- **Single-worker design:** Rate limits, Gemini pacing, and `MAX_CONCURRENT_JOBS` live in process memory. Keep one worker per container until those are moved to Redis and a durable worker queue (ARQ/Celery).
- **Ephemeral LLM keys:** If a client sends `X-LLM-API-Key`, it is held in memory only for that request and is not logged or written to MongoDB.

See [SECURITY.md](SECURITY.md) for reporting vulnerabilities and [CONTRIBUTING.md](CONTRIBUTING.md) if you want to add rules or engines.

## License

[MIT](LICENSE)