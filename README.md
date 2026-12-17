<div align="center">

# Vakeel Contract

**Evidence-grounded AI contract intelligence — built like a legal review pipeline, not a prompt wrapper.**

Review Indian and commercial agreements, detect statutory and financial risks, and anchor every finding to exact character offsets and PDF pages.

<br />

<p>
  <a href="https://vakeel-contract.sujeetv559.workers.dev/#/">
    <img src="https://img.shields.io/badge/🚀_Launch_Live_Demo-0D9488?style=for-the-badge" alt="Launch Live Demo" height="34" />
  </a>
  &nbsp;
  <a href="https://vakeel-contract-api.onrender.com/docs">
    <img src="https://img.shields.io/badge/Swagger_API_Docs-1E293B?style=for-the-badge&logo=swagger&logoColor=85EA2D" alt="Swagger API Docs" height="34" />
  </a>
</p>

<p>
  <a href="https://github.com/sujeetv-125/vakeel-contract/actions/workflows/ci.yml">
    <img src="https://github.com/sujeetv-125/vakeel-contract/actions/workflows/ci.yml/badge.svg" alt="CI Status" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-19-20232A?style=flat-square&logo=react&logoColor=61DAFB" alt="React" />
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/MongoDB-8.0-47A248?style=flat-square&logo=mongodb&logoColor=white" alt="MongoDB" />
  <img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="License" />
</p>

<p>
  <a href="#-live-demo--try-it-in-30-seconds">Live Demo Guide</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#benchmarks--verification">Benchmarks</a> ·
  <a href="./SECURITY.md">Security</a> ·
  <a href="#quick-start">Quick Start</a>
</p>

<br />

<a href="https://vakeel-contract.sujeetv559.workers.dev/#/">
  <img src="./docs/assets/workspace.png" alt="Vakeel Contract Split-Screen Review Workspace — Click to open Live Demo" width="100%" />
</a>

<sub><i>Click the preview above to open the live workstation — deterministic Indian statutory risk detection (Section 74 penalty) anchored directly to highlighted verbatim source text with a clause jump rail.</i></sub>

</div>

---

## 🚀 Live Demo — Try It in 30 Seconds

> [!IMPORTANT]
> **Live Application:** [**vakeel-contract.sujeetv559.workers.dev**](https://vakeel-contract.sujeetv559.workers.dev/#/) · **Zero sign-up and zero API keys required.**
>
> 1. **Open the live app** and click **Inspect Sample Indian MSA** (or upload any PDF/DOCX/TXT contract).
> 2. **Run in `Rules (Offline)` mode** for instant deterministic screening—click any risk card (such as a Section 27 non-compete or Section 74 penalty) to jump straight to the highlighted verbatim clause in the source panel.
> 3. **Optional — Test Hybrid AI:** Attach a Bring-Your-Own-Key (BYOK) from Gemini, Groq, OpenAI, OpenRouter, Mistral, or DeepSeek (held strictly in browser memory) and compare **Rules vs. Hybrid** or **Client vs. Vendor** runs side by side.
>
> <sub>*Note: The FastAPI backend runs on Render's free tier; the very first request after an idle period may take ~40–60 seconds to cold-start before responding normally.*</sub>

---

## ⚡ At a Glance

| **0.99 Macro F1** | **100% Grounded** | **2.3 ms Latency** | **331 Tests (88% Cov)** | **Zero-Key Offline Mode** |
| :---: | :---: | :---: | :---: | :---: |
| Offline rules benchmark (`1.00` precision, `12/12` adversarial traps passed) | `80/80` extracted quotes verified to exact `char_start`/`char_end` spans | Mean deterministic scan time (`3.4 ms` p95, `0` LLM tokens) | `323` unit/API + `8` live MongoDB 8.0 integration tests, clean `ruff` & `mypy` | Runs offline with YAML rules or hybrid across `10` BYOK LLM providers |

---

## Why This Isn't Another AI Wrapper

Most LLM contract tools hallucinate quotes, break when an API rate-limits, and dump unverified prose in a chat box. Vakeel Contract treats legal screening as a deterministic, auditable engineering pipeline:

* **Deterministic Rules + Hybrid LLM Fallback:** Ships with versioned, bounded-regex YAML rule packs (`core.yaml` + `in.yaml`) that work completely offline. Plug in a BYOK key (Gemini, OpenAI, Groq, OpenRouter, Mistral, DeepSeek, Together, Fireworks, Cerebras, or xAI) for semantic hybrid analysis—with **per-section fallback to rules** if an external provider fails or rate-limits.
* **Post-Analysis Evidence Verification:** Every LLM or rule quote is checked against normalized source text to compute exact `char_start`/`char_end` offsets and 1-based PDF page numbers. Unverified quotes are explicitly flagged instead of passed off as fact.
* **Clear Risk Taxonomy:** Separates **Clause-Anchored Risks** from **Missing Contractual Protections**, and classifies each finding as a *Statutory Requirement*, *Commercial Best Practice*, or *Heuristic Indicator*.
* **Production-Grade Async Jobs:** Long-running reviews dispatch via `202 Accepted`, stream live progress over **Server-Sent Events (SSE)**, persist immutable run history in `analysis_runs` for diffing/comparison (e.g., *Client vs. Vendor* or *Rules vs. Hybrid*), and coordinate concurrency using **MongoDB `$$NOW` fenced leases** to prevent duplicate runs and deletion races.

<div align="center">
  <a href="https://vakeel-contract.sujeetv559.workers.dev/#/">
    <img src="./docs/assets/landing.png" alt="Vakeel Contract Landing Page and Live Evidence Preview" width="92%" />
  </a>
</div>

---

## Architecture

```mermaid
flowchart LR
    A[Upload PDF / DOCX / TXT] --> B[FastAPI + Validation]
    B --> C[Parser & Page Offsets]
    C --> D[Async Job + MongoDB Lease]
    D --> E{Orchestrator}
    E --> F[YAML Rules Engine]
    E -. Optional BYOK .-> G[10 LLM Providers]
    F --> H[Section Fallback & Merge]
    G --> H
    H --> I[Verbatim Span Verifier]
    I --> J[(MongoDB 8.0)]
    J --> K[SSE Live Updates & Split-Screen UI]
```

**Stack:** `Python 3.11–3.14` · `FastAPI` · `Pydantic v2` · `MongoDB 8.0 (Async PyMongo)` · `React 19` · `TypeScript 5` · `Tailwind CSS v4` · `Vite 6` · `Docker` · `Cloudflare Workers` · `Render` · `GitHub Actions`

See [ARCHITECTURE.md](./ARCHITECTURE.md) for detailed layer boundaries and design decisions.

---

## Deep Dives

Click any section below to inspect the engineering details:

<details>
<summary><strong>🇮🇳 Indian Statutory & Commercial Rule Pack</strong> — <em>ICA 1872, Arbitration Act, Stamp Act, DPDP Act 2023</em></summary>

<br />

Activated automatically via verified Indian legal/tax indicators (avoiding false triggers on foreign contracts).

| Legal Authority | Provision | Screening Focus |
| :--- | :--- | :--- |
| **Indian Contract Act, 1872** | Section 27 | Post-termination non-compete restraints |
| **Indian Contract Act, 1872** | Section 28 | Court waivers and shortened limitation bars |
| **Indian Contract Act, 1872** | Section 74 | Disproportionate penalties & liquidated damages |
| **Arbitration & Conciliation Act, 1996** | Sections 12(5), 18 | Unilateral arbitrator appointments & curated panels |
| **Indian Stamp Act, 1899** | Section 35 | Unstamped or plain-paper execution risks |
| **DPDP Act, 2023 & Rules, 2025** | Rule 7 | Personal/KYC data breach-notification gaps |

`rules/core.yaml` adds jurisdiction-neutral commercial checks with **negative guards** (e.g., mutual termination, mutual indemnity, background IP, and trade-secret carve-outs) to cut false positives.

</details>

<details id="benchmarks--verification">
<summary><strong>📊 Benchmarks & Automated Verification</strong> — <em>0.99 F1, 331 backend tests, 88% coverage</em></summary>

<br />

#### Offline Rules Benchmark (`eval/benchmark.json` — 18-contract dataset)

| Metric | Result |
| :--- | :---: |
| Clause extraction macro F1 | **0.99** |
| Micro precision / recall | **1.00 / 0.99** |
| Verbatim quote grounding | **100% (80/80)** |
| Adversarial traps passed | **12/12** |
| Mean / p95 rules latency | **2.3 ms / 3.4 ms** |

#### Test & Static Analysis Suite

| Check | Status |
| :--- | :---: |
| Backend unit & API tests (`pytest`) | **323 passing** |
| Live MongoDB 8.0 integration tests (concurrency & leases) | **8 passing** |
| Backend test coverage | **88%** |
| Linting & Type Checking (`ruff`, `mypy`) | **Clean (0 issues / 36 files)** |
| Frontend (`tsc`, `vitest`) | **Passing** |

```bash
# Run full verification locally
ruff check app tests scripts && mypy && pytest --cov=app --cov-fail-under=85
bash tests/run_mongodb_integration.sh
python -m scripts.evaluate --engines rules --dataset eval/benchmark.json
cd frontend && npm run typecheck && npm test && npm run build
```

</details>

<details>
<summary><strong>🔒 Security & Privacy Architecture</strong> — <em>In-memory BYOK, SHA-256 workspaces, XXE protection</em></summary>

<br />

* **Zero-Persistence BYOK:** External AI keys stay strictly in browser memory (never persisted to `localStorage` or MongoDB), with optional clear-after-run, HTTPS provider allowlisting, and server-side error-log secret scrubbing.
* **Workspace Isolation:** Public sessions scope data via server-side SHA-256 hashing of `X-Workspace-ID`; API-key auth is toggleable via `AUTH_ENABLED=true`.
* **Document & Prompt Hardening:** File-signature validation, DOCX XML/XXE & archive safety checks, delimiter-sanitized contract text before LLM calls, and optional extraction-only storage (`STORE_ORIGINAL_FILES=false`).
* **HTTP Hardening:** `Cache-Control: no-store`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and per-request `X-Request-ID`.

Full threat model in [SECURITY.md](./SECURITY.md).

</details>

<details>
<summary><strong>🔌 API Reference</strong> — <em>18 REST & SSE endpoints</em></summary>

<br />

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health`, `/ready`, `/capabilities` | Liveness, readiness, and active rules/modes |
| `GET` / `POST` | `/samples/`, `/samples/{id}/import` | List and import bundled sample contracts |
| `POST` / `GET` / `DELETE` | `/contracts/upload`, `/contracts/`, `/contracts/{id}` | Upload, list, inspect, or delete workspace contracts |
| `GET` | `/contracts/{id}/content` | Fetch extracted text and PDF page offsets |
| `POST` / `GET` | `/analysis/{id}/jobs`, `/analysis/{id}/events` | Dispatch async analysis job & stream SSE progress |
| `GET` | `/analysis/{id}`, `/status`, `/runs`, `/compare` | Fetch latest analysis, job state, run history, and diffs |
| `GET` | `/analysis/{id}/export?format=markdown\|json` | Export structured JSON or Markdown review briefs |

Interactive docs: [vakeel-contract-api.onrender.com/docs](https://vakeel-contract-api.onrender.com/docs)

</details>

<details>
<summary><strong>📁 Repository Structure</strong></summary>

<br />

```text
vakeel-contract/
├── app/
│   ├── routes/         # FastAPI endpoints (contracts, analysis, samples, health)
│   ├── service/        # Orchestrator, document parser, report exporter, rule/LLM engines
│   ├── repository/     # Async MongoDB persistence & fenced lease operations
│   ├── security.py     # Workspace isolation, BYOK handling & auth
│   └── middleware.py   # Request IDs, CORS, body limits & security headers
├── rules/              # core.yaml (commercial) & in.yaml (Indian statutory rules)
├── frontend/           # React 19 + TypeScript + Tailwind v4 split-screen workstation
├── eval/ & scripts/    # 18-contract offline benchmark dataset & evaluation runner
├── tests/              # Unit, API, legal logic, security & MongoDB integration tests
└── docker-compose.yml  # Local FastAPI + MongoDB 8.0 stack
```

</details>

---

## Quick Start

**Prerequisites:** Docker & Docker Compose, Node.js 22+, Git.

```bash
# 1. Clone and configure environment
git clone [https://github.com/sujeetv-125/vakeel-contract.git](https://github.com/sujeetv-125/vakeel-contract.git)
cd vakeel-contract
cp .env.example .env

# 2. Start FastAPI + MongoDB 8.0 (API: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs))
docker compose up -d --build --wait

# 3. Start the React workstation (UI: http://localhost:5173)
npm --prefix frontend ci && npm --prefix frontend run dev
```

---

## License & Disclaimer

Licensed under the [MIT License](./LICENSE). See [CHANGELOG.md](./CHANGELOG.md) for release history.

> [!NOTE]
> Vakeel Contract is an informational contract-analysis tool designed to assist human review alongside qualified legal counsel. It does not constitute formal legal advice or replace professional legal judgment.