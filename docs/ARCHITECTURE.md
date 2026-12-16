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

    stateDiagram-v2
    [*] --> Idle
    Idle --> Leased: claim_lease() [$$NOW, fence += 1]
    Leased --> Leased: renew_lease_once() [every 30s, matches run_id + fence]
    Leased --> Persisted: save_analysis() [fenced update + append analysis_runs]
    Persisted --> Released: release_lease(status="processed")
    Leased --> Released: release_lease(status="failed")
    Leased --> Expired: Worker crash / network partition (> 120s)
    Expired --> Leased: claim_lease() / recover_stale_analysis_locks() [fence += 1, stale writer rejected with 409]
    Released --> [*]