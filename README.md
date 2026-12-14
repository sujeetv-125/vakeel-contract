# Vakeel Contract

**AI-assisted contract review and analysis API built with FastAPI, MongoDB, and Google Gemini.**

Vakeel Contract is a backend project that accepts PDF and TXT contracts, extracts their text, stores contract records, and uses Google Gemini to generate structured contract insights. The analysis is divided into general review, clause extraction, risk assessment, and a plain-language summary.

> **Project status:** Work in progress. This repository is currently a backend prototype intended for learning and further development. It is not production-ready and must not be used as a substitute for review by a qualified legal professional.

---

## Contents

- [Features](#features)
- [How It Works](#how-it-works)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Environment Variables](#environment-variables)
- [Running the API](#running-the-api)
- [API Reference](#api-reference)
- [Gemini Analysis](#gemini-analysis)
- [Current Limitations](#current-limitations)
- [Security and Privacy Notice](#security-and-privacy-notice)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

## Features

### Contract management

- Upload PDF and TXT files.
- Enforce a 10 MB upload-size limit.
- Generate a unique stored filename for each uploaded document.
- Extract text from supported documents.
- Store contract metadata and extracted text in MongoDB.
- List uploaded contracts and retrieve a contract by its MongoDB ObjectId.

### AI-powered contract analysis

The API supports four analysis types:

| Analysis | What it returns |
| --- | --- |
| **General review** | Contract type, parties, effective date, key terms, important clauses, potential concerns, and a plain-language overview. |
| **Clause extraction** | Extracted payment, termination, confidentiality, liability and indemnification, force majeure, and governing-law or jurisdiction clauses. It also identifies clause types that appear to be missing. |
| **Risk assessment** | Potential legal, financial, operational, compliance, and other risks, with severity, explanation, and suggested mitigation. |
| **Contract summary** | A concise overview of the agreement, key terms, party obligations, duration, termination, payment, confidentiality, governing law, and execution details. |

Additional analysis capabilities:

- Structured JSON responses validated with Pydantic schemas.
- Run all four analysis types or request a selected subset.
- Assess risks from an optional party perspective, such as the Client or Vendor.
- Return successful analysis sections when another section fails.
- Retry selected transient API failures with backoff.
- Configure request pacing, concurrency, output limits, and an optional fallback model.
- Track model usage and report warnings when extracted clause quotations cannot be found in the source text.

## How It Works

```mermaid
flowchart TD
    A[PDF or TXT upload] --> B[File validation and storage]
    B --> C[Text extraction]
    C --> D[Save contract record in MongoDB]
    D --> E[Request contract analysis]
    E --> F[Google Gemini]
    F --> G[General review]
    F --> H[Clause extraction]
    F --> I[Risk assessment]
    F --> J[Contract summary]
    G --> K[Pydantic validation and result assembly]
    H --> K
    I --> K
    J --> K
    K --> L[Save analysis in MongoDB]
    L --> M[Retrieve analysis through API]
```

By default, an analysis request runs all four analysis types. Each type is a separate Gemini request. The service can also run only the selected types to reduce API usage.

## Tech Stack

| Component | Technology |
| --- | --- |
| API framework | FastAPI |
| Language | Python |
| Database | MongoDB |
| MongoDB driver | PyMongo |
| AI model integration | Google Gen AI Python SDK |
| Default Gemini model | `gemini-3.8-flash` |
| Data validation | Pydantic |
| PDF text extraction | pypdf |
| Environment configuration | python-dotenv |
| Local database environment | Docker Compose |
| ASGI server | Uvicorn |

## Project Structure

```text
vakeel-contract/
├── app/
│   ├── routes/
│   │   ├── __init__.py
│   │   ├── analysis.py
│   │   └── contracts.py
│   │
│   ├── service/
│   │   ├── __init__.py
│   │   ├── document_parser.py
│   │   ├── gemini_analyze.py
│   │   ├── prompt.py
│   │   └── schemas.py
│   │
│   ├── __init__.py
│   ├── config.py
│   ├── database.py
│   ├── main.py
│   ├── models.py
│   └── .env.example
│
├── uploads/
├── data/
├── docker-compose.yml
├── requirements.txt
├── .gitignore
└── README.md
```

## Getting Started

### Prerequisites

Install the following before running the project:

- Python 3.10 or newer (Python 3.11+ is recommended).
- Git.
- Docker Engine with the Docker Compose plugin, or a MongoDB instance you can connect to.
- A Google Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey).

### 1. Clone the repository

```bash
git clone https://github.com/sujeetv-125/vakeel-contract.git
cd vakeel-contract
```

### 2. Create and activate a virtual environment

**Linux / macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows PowerShell**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy the example file to the repository root:

```bash
cp app/.env.example .env
```

Open `.env` and set your Gemini API key. The example MongoDB URI matches the credentials in the included local Docker Compose configuration.

```dotenv
MONGODB_URI=mongodb://root:example@localhost:27017/?authSource=admin
GEMINI_API_KEY=your_gemini_api_key
```

Do not commit your real `.env` file or API keys.

### 5. Start MongoDB

For local development, the repository includes a MongoDB service in `docker-compose.yml`:

```bash
docker compose up -d mongodb
```

Check that the container is running:

```bash
docker compose ps
```

The current application connects to the MongoDB database named `mydb`.

> **Local development only:** The Compose file currently uses the example `root` / `example` credentials, the `mongo:latest` image, and publishes MongoDB's port. Replace these settings and restrict network access before using any non-local environment.

### 6. Start the FastAPI server

Run this command from the repository root:

```bash
uvicorn app.main:app --reload
```

The API should now be available at:

- API root: http://127.0.0.1:8000/
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

Stop the server with `Ctrl+C`. Stop the local MongoDB container with:

```bash
docker compose down
```

The database files are stored under `./data/db` by the current Compose configuration and remain there when the container is stopped. Do not remove that directory unless you intend to delete the local database data.

## Environment Variables

The following variables are read by the application or Gemini analysis service. Only `MONGODB_URI` and a Gemini API key are required for the normal application workflow.

| Variable | Default | Description |
| --- | --- | --- |
| `MONGODB_URI` | — | MongoDB connection URI. Required. |
| `GEMINI_API_KEY` | — | Google Gemini API key. Required for AI analysis. `GOOGLE_API_KEY` is also accepted as a fallback name by the Gemini service. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary Gemini model. |
| `GEMINI_TIMEOUT_SECONDS` | `180` | Timeout for an individual model request. |
| `GEMINI_MAX_RETRIES` | `2` | Maximum retries after the initial attempt. |
| `GEMINI_RPM` | `5` | Client-side requests-per-minute pacing limit. Set to `0` to disable. |
| `GEMINI_TPM` | `250000` | Estimated input-tokens-per-minute pacing limit. Set to `0` to disable. |
| `GEMINI_FALLBACK_MODEL` | unset | Optional model to try when the primary model encounters supported quota or availability errors. |
| `GEMINI_THINKING_LEVEL` | unset | Optional thinking level supported by the selected model, such as `low`, `medium`, or `high`. |
| `GEMINI_MAX_OUTPUT_TOKENS` | `16384` | Maximum output-token budget per analysis request. |
| `GEMINI_MAX_INPUT_CHARS` | `2000000` | Maximum accepted contract-text length. |
| `GEMINI_MAX_CONCURRENCY` | `4` | Maximum number of concurrent analysis requests within one analysis run. |
| `GEMINI_STORE` | unset | Optional per-request storage setting passed to the Gemini SDK (`true` or `false`). |

The request-pacing defaults are local safeguards, not a guarantee that they match your Google AI Studio quota. Check the limits on your own Gemini API project and configure `GEMINI_RPM` and `GEMINI_TPM` accordingly.

## API Reference

The interactive API documentation is available at `/docs` when the server is running.

### Application

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Returns basic API information. |

### Contracts

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/contracts/upload` | Upload a PDF or TXT contract, extract its text, and save its record. Send the file as multipart form data using the `file` field. |
| `GET` | `/contracts/` | List stored contracts. |
| `GET` | `/contracts/{contract_id}` | Retrieve a contract by its MongoDB ObjectId. |

### Analysis

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/analysis/analyze/{contract_id}` | Run the selected analysis types and save the result. By default, all four analysis types are requested. |
| `GET` | `/analysis/{contract_id}` | Retrieve the saved analysis for a contract. |

Supported analysis types:

- `general`
- `clauses`
- `risks`
- `summary`

The `types` query parameter can be repeated to request multiple analysis types. The optional `perspective` parameter identifies the party whose interests should be considered during risk assessment.

### Example requests

**Upload a contract**

```bash
curl -X POST "http://127.0.0.1:8000/contracts/upload" \
  -F "file=@./sample-contract.pdf"
```

The response includes the generated `contract_id`. Use that ID in subsequent requests.

**Run all four analyses**

```bash
curl -X POST "http://127.0.0.1:8000/analysis/analyze/YOUR_CONTRACT_ID"
```

**Run only risk assessment and summary**

```bash
curl -X POST \
  "http://127.0.0.1:8000/analysis/analyze/YOUR_CONTRACT_ID?types=risks&types=summary&perspective=the%20Client"
```

**Retrieve the saved analysis**

```bash
curl "http://127.0.0.1:8000/analysis/YOUR_CONTRACT_ID"
```

Replace `YOUR_CONTRACT_ID` with the `contract_id` returned by the upload endpoint.

## Gemini Analysis

The Gemini service uses dedicated Pydantic schemas to validate each analysis response before assembling the final result.

An analysis result can have one of two statuses:

- **`complete`** — all requested analysis sections succeeded.
- **`partial`** — at least one requested section succeeded, but one or more sections failed. Failure details are included in the result's `errors` field.

The result also includes the model used, analysis timestamp, duration, usage statistics, and any verification warnings. The current persistence behavior keeps one saved analysis document per contract; each successful run merges only the analysis sections it requested, so earlier results for other analysis types are preserved.

The public analysis response also exposes `last_run` (requested sections, latest-run status, model, timestamp, duration, per-run errors and usage) and `section_updated_at`. Top-level `errors` contains the outstanding error per section; a successful partial run clears only its own section's error. Internal run IDs, fencing tokens, lease timestamps and MongoDB `_id` are never returned.

### Analysis locking and fencing

Lease ownership and the saved analysis sections are stored in the same MongoDB document. Claiming a lease increments an `analysis_fence`; every result write is a single conditional `find_one_and_update` that requires the canonical contract ID, current run ID, current fence and an unexpired lease. A run that loses ownership therefore cannot write results or release a newer run's lock. Heartbeats extend only the current owner's lease.

Lease comparisons use the application's UTC clock. Deployments should keep hosts synchronized with NTP; all ownership checks are atomic even if the clock drifts, but a large skew can shorten or lengthen a lease.

### Analysis data migration

Analysis keys are canonical lowercase ObjectId strings. Existing mixed-case analysis documents are detected but never changed automatically at startup. Two utility functions in `app.database` support a controlled migration:

- `preflight_analysis_contract_ids(collection)` reports canonical, non-canonical, colliding, missing and invalid IDs without writing.
- `normalize_analysis_contract_ids(collection, apply=True)` updates only non-colliding mixed-case IDs and reports failures/collisions.

If duplicate analysis documents exist for the same `contract_id`, startup fails with `AnalysisIndexError` until they are backed up and resolved manually. Documents are never merged or deleted automatically. If mixed-case variants collide, resolve them manually before normalizing; do not delete one blindly.

Manual migration procedure:

1. Back up the `analysis` collection.
2. Run `preflight_analysis_contract_ids()` and inspect `non_canonical`, `collisions` and `missing_or_invalid`.
3. For each collision, compare the documents manually and decide which result to retain; this project does not merge or delete them for you.
4. After collisions are resolved, run `normalize_analysis_contract_ids(..., apply=True)` and review `normalized`/`failed`.
5. Restart the application. Startup must report `unique_analysis_index=True`.

### Public contract response compatibility

Contract responses now include both `id` and `_id` (the previous public identifier alias). The following previous fields are intentionally removed because they expose internals: `file_path`, `stored_filename`, `text_content` and `extracted_text`. Analysis lock fields are also excluded.

## Current Limitations

This repository is an early backend implementation. The following capabilities are not implemented yet:

- User registration, login, authentication, or role-based access control.
- Per-user ownership and authorization for contracts and analysis results.
- OCR for scanned or image-only PDF files. The current parser extracts embedded PDF text and cannot reliably process scanned pages.
- A frontend or user dashboard.
- Contract deletion, user-managed file downloads, and a complete document lifecycle.
- Pagination and advanced filtering for the contract list.
- Contract comparison and analysis version history.
- Comprehensive end-to-end test coverage; the repository includes unit regression tests for the upload, persistence, locking, index and configuration behavior.
- Production deployment configuration, monitoring, and backup procedures.
- Comprehensive verification of every AI-generated risk, explanation, and summary claim. Current quotation matching is a limited warning check, not proof that every finding is grounded.

The contract API returns an explicit public field allowlist. Internal storage paths, extracted contract text and analysis lease fields are not included in contract responses.

## Security and Privacy Notice

**Do not expose this prototype to the public internet or use it to process confidential, sensitive, or real client contracts in its current state.**

Important considerations:

- The current API has no authentication or authorization. Anyone who can reach it may be able to upload, list, retrieve, or analyze contracts.
- Contract upload, list and retrieval responses use an explicit public field allowlist; extracted contract text and server-side file paths are not returned.
- Uploaded files are stored on the local filesystem, while extracted text and contract metadata are stored in MongoDB.
- Contract text is sent to the configured Gemini API for analysis. Review Google's current Gemini API data-use terms and your organization's privacy obligations before sending any sensitive document.
- The included Docker Compose credentials are examples for local development only. Do not reuse them in a deployed environment.
- Keep `.env`, API keys, uploaded documents, and database files out of version control.

AI-generated analysis can be incomplete or incorrect. It is intended to assist a human reviewer, not to provide legal advice or replace review by a qualified legal professional.

## Roadmap

The following improvements are planned and are not represented as completed features:

- [ ] Clean up database access, response models, and contract data models.
- [ ] Add authentication, user ownership, and authorization checks.
- [ ] Strengthen document validation and improve upload lifecycle handling.
- [ ] Add OCR support for scanned documents.
- [ ] Improve evidence verification and page-level source references.
- [ ] Add automated unit and integration tests.
- [ ] Add CI checks for linting, formatting, and tests.
- [ ] Build a frontend for contract management and analysis review.
- [ ] Add contract comparison, downloadable reports, and analysis history.

## Contributing

Contributions, bug reports, and suggestions are welcome.

1. Fork the repository.
2. Create a feature branch: `git checkout -b feature/your-change`.
3. Make focused changes and add tests where applicable.
4. Run the application and verify the affected API endpoints.
5. Open a pull request describing the change and its validation.

For significant changes, open an issue first to discuss the proposed approach.

## License

No license file is currently included in this repository. Until a license is added, the project does not grant permissions for reuse, modification, or redistribution under an open-source license.

---

**Built as a learning and development project for AI-assisted legal document analysis.**
