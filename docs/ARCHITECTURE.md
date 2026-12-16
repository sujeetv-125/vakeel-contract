# System Architecture

Vakeel Contract is a layered, async Python service designed around **strict contract-level concurrency control**, **pluggable symbolic + LLM analysis engines**, and **evidence-grounded structured outputs**.

## 1. Layered Component Architecture

```mermaid
flowchart LR
    Client["HTTP / SSE / CLI Client"]
    MW["Middleware<br/>RequestId + MaxBodySize + CORS"]
    Routes["Thin HTTP Routes<br/>(/contracts, /analysis, /metrics)"]
    Svc["Domain Services<br/>contracts_service · analysis_service<br/>orchestrator · report_exporter"]
    Reg["EngineRegistry (app.state)"]
    Rules["RulesEngine<br/>rules/core.yaml + rules/in.yaml"]
    Gemini["GeminiEngine<br/>(google-genai)"]
    OAI["OpenAICompatAnalyzer<br/>(httpx + JSON Schema)"]
    Hybrid["HybridEngine<br/>(Rules Priors + LLM Verification)"]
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

## 2. Fenced Distributed Lease State Machine

Concurrent analysis runs and contract deletions coordinate through a single authoritative lock stored on the `analysis` document using MongoDB server time (`$$NOW`) and a monotonic `analysis_fence` counter:

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Leased: claim_lease() using server NOW, fence += 1
    Leased --> Leased: renew_lease_once() every 30s (run_id + fence)
    Leased --> Persisted: save_analysis() fenced write + append analysis_runs
    Persisted --> Released: release_lease(status=processed)
    Leased --> Released: release_lease(status=failed)
    Leased --> Expired: Worker crash or network partition (after 120s)
    Expired --> Leased: claim_lease() or startup recovery (fence += 1, stale write 409)
    Released --> [*]
```

Key invariants:
- **No split-brain lock state:** Lease fields (`analysis_run_id`, `analysis_fence`, `analysis_lease_expires_at`) live exclusively on `analysis`, never duplicated onto `contracts`.
- **Server-clock authority:** All expiry comparisons evaluate MongoDB `$$NOW` inside aggregation-pipeline updates, avoiding clock skew across application containers.
- **Fenced writes:** If a worker stalls past its 120s lease and another worker reclaims the contract (`fence` increments), the stale worker's `save_analysis()` fails with `AnalysisLeaseLost` (`409 Conflict`) and cannot overwrite newer results.
- **Atomic delete lock:** `delete_contract()` acquires a short-lived delete fence on `analysis` before deleting the contract, preventing a TOCTOU race with concurrent analysis starts.

## 3. Data Model (MongoDB Collections)

| Collection | Purpose | Key Indexes |
| :--- | :--- | :--- |
| `contracts` | Deduplicated uploaded contract metadata, extracted text, PDF `page_offsets`, and hashed `owner_id`. | `(owner_id, sha256)` unique partial, `(owner_id, created_at DESC)` |
| `analysis` | Latest materialized analysis view per contract (`general`, `clauses`, `risks`, `summary`), per-section provenance (`section_meta`), and fencing lease state. | `contract_id` unconditional unique (enforced at startup) |
| `analysis_runs` | Append-only immutable audit log of every completed run, powering `/runs` history and `/compare` diffs across engines or perspectives. | `run_id` unique, `(contract_id, analyzed_at DESC)` |

## 4. Multi-Worker Scaling Notes

- **Database coordination:** MongoDB fenced leases and unique indexes already coordinate safely across multiple Uvicorn workers or container replicas.
- **Per-process state:** `SlidingWindowRateLimiter` (`app/ratelimit.py`) and `_background_tasks` (`app/service/analysis_service.py`) operate per worker process. When scaling horizontally behind a load balancer, configure `TRUST_PROXY_HEADERS=true` and place Redis or an API gateway in front for shared rate limiting and distributed task dispatch.