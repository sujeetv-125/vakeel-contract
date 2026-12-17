# Architecture — Vakeel Contract

**Vakeel Contract** is an evidence-grounded contract intelligence platform built with FastAPI, React, MongoDB, deterministic rule engines, and optional multi-provider LLM integrations.

This document describes its system architecture, analysis pipeline, evidence verification, asynchronous execution, and security boundaries.

## 1. System Architecture

Vakeel follows a modular monolithic architecture with a separately deployed frontend, backend, and database.

### High-Level Deployment

```mermaid
flowchart LR
    U["Browser<br/>React 19 · TypeScript"]

    CF["Cloudflare<br/>Static Frontend"]

    API["FastAPI Backend<br/>Python · Uvicorn"]

    DB[("MongoDB Atlas<br/>Contracts · Analysis · Runs")]

    AI["External AI Providers<br/>Gemini · Groq · OpenAI<br/>and OpenAI-compatible APIs"]

    U --> CF
    U -->|"REST API · SSE"| API
    API <-->|"Async PyMongo"| DB
    API -->|"Allowlisted HTTPS"| AI
```

### Component Responsibilities

| Component | Responsibility |
|---|---|
| React Frontend | Contract uploads, dashboard, document viewer, findings, and reports |
| FastAPI | API endpoints, request validation, and application lifecycle |
| Document Parser | File validation, text extraction, and page mapping |
| Analysis Orchestrator | Coordinates rules, LLM analysis, fallback, and verification |
| Rules Engine | Deterministic legal and commercial screening |
| LLM Adapters | Integrate supported external AI providers |
| Repositories | MongoDB persistence and retrieval |
| MongoDB | Contract data, analysis results, and execution history |

The browser never communicates directly with MongoDB. Database access is managed by the backend.

---

## 2. Contract Analysis Pipeline

Vakeel combines deterministic screening with optional semantic AI analysis.

This design keeps core screening functional without requiring an external AI API key.

### Analysis Workflow

```mermaid
flowchart TD
    A["Contract Upload"] --> B["File Validation"]
    B --> C["Document Parsing"]
    C --> D["Text Extraction<br/>Character and Page Mapping"]
    D --> E["Analysis Orchestrator"]

    E --> F["Deterministic Rules Engine"]
    E --> G["Optional LLM Analysis"]

    F --> H["Result Aggregation"]
    G --> I{"Section Successful?"}

    I -->|"Yes"| H
    I -->|"No / Unavailable"| J["Rules-Based Fallback"]

    J --> H

    H --> K["Evidence Verification"]
    K --> L["Risk Classification"]
    L --> M["Missing Protection Detection"]
    M --> N["Persist Results in MongoDB"]
    N --> O["Frontend Review Workspace"]
```

### Analysis Modes

**Rules Mode**

- Operates without external AI credentials.
- Uses YAML-based bounded-regex rule definitions.
- Provides deterministic screening for supported patterns.
- Supports jurisdiction-neutral and Indian legal rule packs.

**Hybrid Mode**

- Combines deterministic screening with semantic LLM analysis.
- Supports Google Gemini, Groq, OpenAI, OpenRouter, Mistral, DeepSeek, Together AI, Fireworks AI, Cerebras, and xAI.
- Uses section-level rules fallback when provider analysis fails.
- Preserves successful section results.

### Rule Packs

| File | Purpose |
|---|---|
| `rules/core.yaml` | Jurisdiction-neutral commercial contract screening |
| `rules/in.yaml` | Indian statutory and jurisdiction-specific screening |

Findings are classified into statutory requirements, commercial best practices, and heuristic indicators.

Clause-anchored risks and missing contractual protections are maintained as separate categories.

---

## 3. Evidence Verification

A central design principle is that generated quotations must not automatically be treated as verified evidence.

Vakeel checks extracted quotations against the original contract text.

### Verification Process

```mermaid
flowchart TD
    A["Original Contract Text"] --> B["Text Normalization"]
    B --> C["Character Position Mapping"]

    D["Generated Clause Quotation"] --> E["Evidence Verifier"]
    C --> E

    E --> F{"Source Match?"}

    F -->|"Verified"| G["Calculate Source Offsets"]
    F -->|"Not Verified"| H["Manual Review Required"]

    G --> I["Resolve PDF Page"]
    I --> J["Attach Evidence Provenance"]
    J --> K["Frontend Source Highlighting"]
```

### Evidence Metadata

Verified findings can include:

| Field | Purpose |
|---|---|
| `char_start` | Starting character position |
| `char_end` | Ending character position |
| `page_offsets` | PDF page-position mapping |
| Verification status | Indicates whether evidence was verified |

The frontend uses source-position information to navigate to the relevant passage in the original document.

Unverified quotations are not silently treated as exact evidence.

**The original contract remains the source of truth.**

---

## 4. Background Jobs and Concurrency

Contract analysis can involve multiple processing stages and external API requests. Vakeel therefore uses asynchronous analysis jobs rather than requiring the entire workflow to complete within the initial HTTP request.

### Execution Lifecycle

```mermaid
sequenceDiagram
    participant UI as React Frontend
    participant API as FastAPI
    participant DB as MongoDB
    participant W as Analysis Worker

    UI->>API: POST /analysis/{id}/jobs
    API->>DB: Create analysis run
    DB-->>API: Persisted state
    API-->>UI: 202 Accepted

    API->>W: Dispatch analysis

    W->>DB: Acquire fenced lease
    DB-->>W: Ownership result

    loop Execution
        W->>DB: Persist status and progress
        API-->>UI: SSE status updates
    end

    W->>DB: Persist completed result
    DB-->>W: Persistence result

    UI->>API: GET /analysis/{id}
    API-->>UI: Analysis response
```

### Lease and Execution Safety

Vakeel uses MongoDB server time through `$$NOW` for lease-related operations.

The concurrency model is designed around:

- Persisted execution state.
- Explicit lease ownership.
- Conditional lease acquisition and renewal.
- Fenced persistence operations.
- Protection against stale workers overwriting newer results.
- Coordination between analysis execution and contract deletion.

Server-side lease validity is important because a worker may continue running even after its lease expires.

The database must determine whether a protected operation is still valid, rather than trusting the worker's local view of lease ownership.

### Job Progress

The backend exposes:

| Endpoint | Purpose |
|---|---|
| `POST /analysis/{id}/jobs` | Dispatch an analysis job |
| `GET /analysis/{id}/events` | Stream progress through SSE |
| `GET /analysis/{id}/status` | Retrieve current execution status |
| `GET /analysis/{id}` | Retrieve analysis results |

---

## 5. Persistence and Security

### Persistence Design

MongoDB Atlas stores the application's principal data.

| Collection | Responsibility |
|---|---|
| `contracts` | Contract metadata and extracted document information |
| `analysis` | Current analysis results |
| `analysis_runs` | Persisted execution and review history |

Completed runs support historical inspection and comparison between review perspectives and analysis engines.

### Security Boundaries

| Area | Implementation |
|---|---|
| Workspace isolation | Server-side SHA-256 workspace scoping |
| Authentication | Configurable API-key authentication |
| BYOK credentials | Browser-memory handling; not intentionally persisted in browser storage or MongoDB |
| Provider communication | HTTPS endpoint allowlisting |
| File validation | File-signature and content checks |
| DOCX processing | XML/XXE and archive safety checks |
| HTTP security | No-store headers, request IDs, and response hardening |
| LLM input | Delimiter sanitization of untrusted contract content |
| Deletion | Coordinated removal of contract data and associated analysis history |

Provider credentials are supplied through the intended BYOK workflow. They are not treated as ordinary contract or analysis data.

Security controls are documented separately in [SECURITY.md](./SECURITY.md).

---

## Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS v4 |
| Backend | Python, FastAPI, Pydantic v2, Uvicorn |
| Database | MongoDB 8.0, PyMongo Async |
| AI Integration | Google GenAI SDK, OpenAI-compatible APIs |
| Document Processing | pypdf, python-docx |
| Rules Engine | Python, YAML, bounded-regex patterns |
| Testing | pytest, pytest-cov, Vitest, Testing Library |
| Static Analysis | Ruff, Mypy, TypeScript |
| Infrastructure | Docker, Docker Compose |
| Deployment | Render, Cloudflare, MongoDB Atlas |
| CI/CD | GitHub Actions |

## Architectural Principles

1. **Deterministic foundations:** Core screening should not depend entirely on probabilistic AI output.
2. **Evidence before confidence:** Generated quotations must be checked against source documents.
3. **Graceful degradation:** External provider failures should not unnecessarily disable deterministic analysis.
4. **Concurrency safety:** Execution ownership and protected writes must be enforced through persisted state.
5. **Security by design:** Document validation, workspace isolation, and credential handling are architectural responsibilities.
6. **Maintainability:** Application responsibilities remain separated without unnecessary distributed infrastructure.

---

*Vakeel Contract is an informational contract-analysis platform designed to assist human review. It does not replace qualified legal counsel or guarantee exhaustive legal interpretation.*