# Architecture

This document explains how Vakeel Contract is layered, how the pluggable engine and lease subsystems work, and what must change before running multiple processes.

## 1. Layout

```text
HTTP ── middleware ──► routes (thin HTTP adapters)
        request ID          │
        body-size guard     ▼
                       services (contracts_service, analysis_service, orchestrator)
                         ├──► repositories (contracts, analysis) ──► MongoDB (PyMongo async)
                         └──► EngineRegistry (app.state)
                                ├──► RulesEngine (rules/*.yaml, offline)
                                ├──► GeminiEngine (google-genai)
                                └──► OpenAICompatAnalyzer (httpx)