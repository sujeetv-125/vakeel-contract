# Architecture

This document explains how Vakeel Contract is put together, why the analysis lock works the way it does, and what has to change before running more than one process.

## 1. Layout

```text
HTTP ── middleware ──► routes ──► MongoDB (PyMongo async)
        request ID        │
        body-size guard   └──► service/gemini_analyze ──► Gemini API
```

| Module | Responsibility |
| --- | --- |
| `app/main.py` | App factory, lifespan (config validation, DB init, job shutdown), health probes. |
| `app/config.py` | Typed settings (`pydantic-settings`); `validate_security_configuration()` is called at startup. |
| `app/security.py` | API-key dependency, owner-ID derivation, `owner_filter()`. |
| `app/ratelimit.py` | In-memory sliding-window limiter and the two rate-limit dependencies. |
| `app/middleware.py` | Request-ID middleware; request body-size guard. |
| `app/database.py` | Client, indexes, lease expressions, stale-lease recovery, ID migration helpers. |
| `app/routes/contracts.py` | Upload, list, get, delete. |
| `app/routes/analysis.py` | Lease lifecycle, background jobs, status, results. |
| `app/service/` | Document parsing, prompts, schemas, Gemini client with pacing/retry/fallback. |

## 2. Data model

**`contracts`** (one document per upload)

| Field | Notes |
| --- | --- |
| `filename`, `size_bytes`, `sha256`, `created_at` | Public metadata. |
| `text_content` | Extracted text. Never returned by the API. |
| `status` | `uploaded`, `in_progress`, `processed` or `failed`. |
| `owner_id` | First 32 hex chars of SHA-256 of the API key. Present only when auth is enabled. |
| `stored_filename`, `file_path` | Only when `STORE_ORIGINAL_FILES=true`. |
| `analysis_*` | Mirror of the lease while a run is active (see below). |

Indexes: `created_at`, `sha256`, `(owner_id, created_at)`, `(owner_id, sha256)`.

**`analysis`** (one document per contract, unique index on `contract_id`)

| Field | Notes |
| --- | --- |
| `contract_id` | Canonical lowercase ObjectId string. |
| `general`, `clauses`, `risks`, `summary` | One saved section per analysis type. |
| `section_updated_at`, `errors`, `warnings` | Per-section bookkeeping; `errors` holds the outstanding error per section. |
| `last_run` | Requested sections, status, model, duration, usage, per-run errors, `prompt_version`. |
| `last_failure` | Present only when the latest run failed: sanitized message, per-section errors, time. Removed by the next success. |
| `analysis_run_id`, `analysis_fence`, `analysis_started_at`, `analysis_lease_expires_at` | Lease state. Never returned. |

## 3. Analysis lease and fencing

**Problem.** Analyses take minutes. Two requests for the same contract, a retried client, or a process that stalls (long GC pause, laptop sleep) must never interleave writes or let an old run overwrite a newer one.

**Design.**

1. **Claim.** A single `find_one_and_update` with an aggregation-pipeline update and `upsert=True` takes the lease only if there is none, or the current one has expired. It sets a fresh `analysis_run_id`, increments `analysis_fence`, and stamps `analysis_started_at` and `analysis_lease_expires_at = $$NOW + 120 s`. The contract status is mirrored to `in_progress`. A live lease results in `409 Conflict`.
2. **Heartbeat.** Every 30 s the owner extends the lease, with a filter on `(contract_id, run_id, fence, lease still active)`. If that update matches nothing the heartbeat stops.
3. **Fenced write.** Results are saved with one conditional `find_one_and_update` requiring the same run ID, fence and an unexpired lease. If another run took over, MongoDB matches nothing, the write is discarded and the request returns `409`.
4. **Release.** Matches on run ID and fence only, so a finished run can never clear a newer run's lock. Releasing also writes (or removes) `last_failure` in the same atomic update.
5. **Recovery.** At startup, expired leases left by crashed processes are cleared (`recover_stale_analysis_locks`).

**Time.** All lease decisions and timestamps use MongoDB's `$$NOW`. Application clocks are never compared with stored deadlines, so host clock skew cannot shorten or extend a lease. This requires MongoDB 4.2 or newer.

**What fencing does not do.** Gemini calls are not transactional. A stalled run may still spend quota; fencing guarantees only that its *results* are discarded.

## 4. Background jobs

`POST /analysis/{id}/jobs` validates ownership and input, claims the lease synchronously (so `404`/`409`/`400` are immediate), then schedules the run with `asyncio.create_task` and returns `202`.

- Tasks are kept in a module-level set (the event loop holds only weak references) and removed on completion.
- `MAX_CONCURRENT_JOBS` caps jobs per process; beyond it the API answers `503` with `Retry-After` *before* any lease is claimed.
- On shutdown, `shutdown_background_jobs()` waits briefly, then cancels. Cancellation runs the same `finally` block as any failure: the lease is released and `last_failure` is set to "The analysis was interrupted."
- `GET /analysis/{id}/status` derives its state from the lease (`in_progress`), then `last_failure` (`failed`), then `last_run` (`succeeded`), else `idle`.

The blocking endpoint (`POST /analysis/analyze/{id}`) runs the same code path in the request, so both share locking, persistence and failure recording.

### Contract status

`contracts.status` reflects the latest run, with one rule: a failed run on a contract that already has saved results leaves the status `processed`, because the earlier analysis is still valid. The failure is visible through `/status`.

## 5. Security model

- **Authentication:** `X-API-Key`, compared in constant time against every configured key. Keys are not stored; an owner ID is derived from the matching key.
- **Authorization:** every contract query includes `owner_id`. Other owners' contracts return `404`, not `403`, so IDs cannot be probed.
- **Abuse limits:** per-key request and analysis-run limits; body-size guard rejects oversized `Content-Length` immediately and counts streamed bytes for chunked bodies; the extension is cross-checked against file content; PDFs have a page cap.
- **Error hygiene:** provider error bodies, file paths and stack traces stay in server logs. Clients receive fixed, sanitized messages (`_public_message` in the Gemini service).
- **Prompt injection:** contract text is wrapped as untrusted data in the prompts, and the free-text `perspective` is length-limited and sanitized.
- **Startup safety:** the process exits with a clear message if auth is enabled but no valid key is configured.

## 6. Scaling and limits

| Concern | Today | To scale out |
| --- | --- | --- |
| Analysis correctness across processes | Safe: fencing is enforced by MongoDB. | n/a |
| Rate limits | Per process, in memory. | Redis-backed limiter or API gateway. |
| Job cap and job survival | Per process; jobs end if the process dies (lease expires after 2 min). | Durable queue (ARQ/Celery) with workers. |
| Gemini quota pacing | Per process. | Shared limiter, since quota is per API project. |
| Large contracts | Rejected above the token budget. | Section-aware chunking and map-reduce. |

## 7. Analysis ID migration (operators)

Analysis keys are canonical lowercase ObjectId strings. Existing mixed-case documents are detected but never changed automatically at startup. Two helpers in `app.database` support a controlled migration:

- `preflight_analysis_contract_ids(collection)` reports canonical, non-canonical, colliding, missing and invalid IDs without writing.
- `normalize_analysis_contract_ids(collection, apply=True)` updates only non-colliding mixed-case IDs and reports failures and collisions.

If duplicate analysis documents exist for one `contract_id`, startup fails with `AnalysisIndexError` until they are resolved manually. Documents are never merged or deleted automatically.

1. Back up the `analysis` collection.
2. Run `preflight_analysis_contract_ids()` and inspect `non_canonical`, `collisions` and `missing_or_invalid`.
3. Resolve each collision by hand; decide which result to keep.
4. Run `normalize_analysis_contract_ids(..., apply=True)` and review `normalized` and `failed`.
5. Restart. Startup must report `unique_analysis_index=True`.

## 8. Decisions worth knowing

| Decision | Reason |
| --- | --- |
| Leases in MongoDB, not Redis | One datastore to operate; the fenced write makes ownership atomic with the data it protects. |
| Server time (`$$NOW`) for leases | Immune to host clock drift. |
| API keys instead of user accounts | Smallest mechanism that gives real isolation for a service-to-service API; the owner ID abstraction leaves room for JWT or OAuth later. |
| Original files deleted after extraction | They were never read again; keeping them added privacy risk, disk growth and made the service stateful. |
| In-process jobs first | Removes request-time coupling now without adding infrastructure; the lease and failure model already support moving execution to a worker. |
| `(str, Enum)` rather than `StrEnum` | Keeps `str()` output stable for existing API consumers. |
