# CIVIX Agentic Voice Assistant — Phase 1 Architecture Audit

**Audit date:** 2026-12-27  
**Scope:** Read-only repository inspection and architecture planning. No application code, data, migrations, dependencies, models, or frontend behavior were changed.  
**Project identity:** The repository documentation and FastAPI app call the product NIVADA; this report uses CIVIX as the requested assistant/project label while referring to the existing application as NIVADA/CIVIX where useful.

## Executive summary

The repository is a server-rendered FastAPI application with a plain HTML/JavaScript frontend, synchronous SQLAlchemy access to PostgreSQL/PostGIS, cookie sessions, CSRF validation, Redis-backed rate limiting/cache plumbing, and a separately launched Python worker. It already covers citizen complaint filing and tracking, officer/admin review, healthcare and ambulance operations, water and waste handling, electricity classification/provider workflows, geographic hierarchy/search, dashboards, and operational metrics.

Two capabilities relevant to the requested experience are already present in the active citizen complaint form: browser SpeechRecognition-based dictation with Marathi, Hindi, and English locale choices, and a Three.js scene loaded as an ES module from jsDelivr. Neither currently implements general conversation, server-side agent orchestration, response speech, or task memory. Thus the future assistant can reuse the existing web delivery model and some visual/frontend conventions without a React migration.

No active Gemini, LangChain, LangGraph, MCP, or LLM tracing dependency/import/implementation was found in the searched application and manifests. `google-genai` is pinned in `requirements.txt`, but this is only a direct provider SDK dependency; no use in active backend code was found. Existing ONNX/transformer code is complaint classification and domain inference, not a general-purpose conversational LLM.

Recommended design: introduce one narrowly scoped authenticated assistant API and an isolated agent service/state graph; expose a small allowlist of typed, read-first CIVIX operations that call existing domain services/queries. Keep authorization in application code on every tool invocation, use existing session identity and CSRF protections, and require explicit confirmation before mutations. Use PostgreSQL for durable conversation/task/audit records and Redis only for short-lived coordination, rate limiting, and optional checkpoint acceleration. MCP is unnecessary for internal calls; add an MCP client only if a real external provider integration is selected. Start with browser speech APIs behind feature detection, with a configurable server STT/TTS provider where consistent Marathi/Hinglish support and reliable browser coverage are requirements.

## 1. Repository scope and evidence

### Directories inspected

- `backend/` and active Python modules below `backend/app/` (auth, admin, complaint, dashboards, database, geography, healthcare, security, services, water, waste, electricity) plus `backend/worker.py`.
- `frontend/` active HTML and JS for user, officer, admin, hospital, and waste-driver surfaces. Backup files were treated as historical evidence only, not as active behavior.
- `migrations/` and `migrations/versions/` (revision inventory and Alembic environment/configuration).
- Root dependency manifests, Docker files, Prometheus/Grafana configuration, startup scripts, and `readme.md`.
- `security_audit/` notes were observed as repository artifacts; conclusions below are based on active source as well as those notes.

### Repository condition

`git status --short` showed many pre-existing modified tracked files, deletions, and untracked active modules, backups, dumps, and local artifacts at audit time. None were changed by this audit. The root contains database dumps/backups, local SQL/schema extracts, model artifacts, and credential-related filenames; their content was not needed for this architecture review and should not be copied into assistant prompts, traces, or reports. This tree is not a clean baseline, so future implementation should first establish which untracked files are intended source and which are local artifacts.

### Relevant active file map

| Area | Main files |
|---|---|
| Application composition/middleware | `backend/main.py` |
| DB engine/session and metrics | `backend/app/db/db.py`, `backend/app/db/metrics.py` |
| Redis/cache | `backend/app/db/redis_client.py`, `backend/app/db/cache.py` |
| Core models | `backend/app/db/model.py` |
| Login/registration | `backend/app/auth/user/user_login.py`, `user_registration.py`, `password_reset.py`, `backend/app/auth/officer/officer_login.py`, `offiice_registration.py`, `backend/app/auth/choose.py` |
| CSRF/rate limiting/password handling | `backend/app/security/csrf.py`, `rate_limit.py`, `password.py` |
| Complaint submit/classification queue | `backend/app/complaint/complaints.py`, `ai_queue.py`, `ai_tasks.py`, `backend/worker.py` |
| Citizen APIs | `backend/app/dashboard/user/user_complaints.py`, `complaint_submission.py`, `user_profile.py`, `map.py`, `insights.py` |
| Officer/admin APIs | `backend/app/dashboard/officer/officer_dashboard.py`, `backend/app/admin/review.py` |
| Geo hierarchy | `backend/app/geo.py` |
| Healthcare/ambulance | `backend/app/healthcare/api.py`, `ambulance_api.py`, `routing.py`, `capability_matching.py`, `inference.py` |
| Water/waste/electricity | `backend/app/water/monitoring.py`, `inference.py`; `backend/app/waste/routes.py`; `backend/app/electricity/inference.py` |
| User assistant-adjacent UI | `frontend/user/submission.html`, `map.html`, `location-search.js`, `user_dashboard.html` |
| Other role UIs | `frontend/officer/officer_dashboard.html`, `frontend/admin/review.html`, `frontend/hospital/{portal,crew,register}.html`, `frontend/waste/*.html` |
| Schema evolution | `alembic.ini`, `migrations/env.py`, `migrations/versions/*.py` |
| Dependencies/deployment | `requirements.txt`, `requirements-prod.txt`, `Dockerfile`, `docker-compose.yml`, `start_worker.ps1`, `start_worker.bat`, `prometheus/prometheus.yml`, `grafana/provisioning/datasources/prometheus.yml` |

## 2. Existing architecture inventory

| Area | Existing implementation | Relevant files | Reusable? | Changes needed? |
|---|---|---|---|---|
| HTTP app | FastAPI application, lifespan setup, static frontend mount, router composition, health endpoints | `backend/main.py` | Yes | Add a small assistant router and lifespan-managed clients only after dependency/config choices are settled. |
| User interface | HTML templates/static pages with inline and local JavaScript; no active frontend build manifest found | `frontend/**` | Yes | Add an assistant surface to an existing citizen page or small standalone static page. Do not migrate the app to React. |
| Authentication | Starlette signed session cookie; user identity in `user_id`, staff identity in `admin_id`, waste driver in `driver_id`; role and approval checks in route helpers | login modules and domain routes | Yes | Assistant must use the current authenticated session, not accept actor IDs/roles from model arguments. Clarify hospital owner/user identity and staff role boundaries per operation. |
| CSRF/security | Middleware validates `X-CSRF-Token` for unsafe requests by authenticated sessions; token route; rate limiting; security headers and Permissions-Policy | `backend/main.py`, `backend/app/security/*` | Yes | Preserve CSRF on assistant writes; add endpoint-specific throttles, request limits, timeouts, prompt/tool injection defenses, and safe logging. |
| DB/ORM | Synchronous SQLAlchemy engine/session and declarative models; PostgreSQL and PostGIS initialization; `Base.metadata.create_all` also appears in app startup | `backend/app/db/db.py`, `model.py`, `main.py` | Yes | Existing domain tables can back read-only queries. Add conversation/task tables only if durable assistant history is approved; reconcile current startup schema creation with Alembic before adding them. |
| Complaint domain | Complaint create endpoint, user-scoped list/detail/verification, officer-scoped queue/detail/status/history, category/department routing, complaint evidence, notification, audit/history structures | complaint/dashboard modules; `Complaint`, `ComplaintHistory`, `ComplaintAIJob`, `Notification`, `AuditLog` | Strongly | Wrap existing service/query paths; do not create a second complaint subsystem. Make writes idempotent and confirmation-gated. |
| AI classification | Existing local inference for complaint category/priority/department and domain-specific water/electricity/healthcare flows; asynchronous job queue | `backend/worker.py`, `complaint/ai_*`, domain inference modules | Partly | Keep deterministic domain inference separate from conversation reasoning; agent may report persisted status but must not claim the model classification is certain. |
| Background work | PostgreSQL `ComplaintAIJob` table claimed with `FOR UPDATE SKIP LOCKED`, retry/backoff and worker heartbeat; Redis is not the queue broker | `ai_queue.py`, `worker.py`, `model.py`, startup scripts | Yes, for patterns | Interactive agent runs need cancellation/deadline semantics; do not overload complaint classification jobs. Prefer request-bound execution initially, then a distinct durable task mechanism if long tasks require it. |
| Redis/cache | `redis.asyncio` client, health check, cache module and SlowAPI storage URI; no Redis service in checked-in compose | Redis/cache/rate-limit modules; `docker-compose.yml` | Yes, with limitations | Can support ephemeral locks/streams/rate limits. Verify deployment-provided Redis and cache correctness. Do not use it as the sole source of durable conversation history. |
| Healthcare | Hospital registration, verification, services, eligibility/predictions, citizen assignment and history, hospital complaint/status; separate ambulance dispatch/GPS flows | `healthcare/api.py`, `ambulance_api.py`, domain services | Yes | Expose carefully selected read tools first; assignment/dispatch/status changes need confirmation and existing service authorization. Healthcare data sensitivity warrants minimal context. |
| Electricity | Complaint subtype inference/review and verified provider catalogue/coverage with citizen selection and provider lookup | `electricity/inference.py`, complaint and user/admin routes, models | Yes | Read tools can use existing lookup/history APIs. Do not expose provider registration/review or officer review to citizen assistant. |
| Water | Water subtype processing and village alerts/notifications; complaint subtype and monitoring | `water/*`, complaint worker | Yes | Assistant can explain existing complaint and public alert state; must avoid making medical/safety claims beyond stored/official data. |
| Waste | Driver accounts, jurisdiction, GPS sharing, monitoring, license and review workflow; complaint subtype/collection tracking | `waste/routes.py`, worker, `WasteDriver`, `WasteCollection` | Yes | Citizen-level data access must not reveal driver personal/GPS data. Staff tools require jurisdiction checks. |
| Geography/maps | Country→state→district→taluka→village data, search/options/summary/map queries, PostGIS geometry; complaint and profile coordinates | `backend/app/geo.py`, `dashboard/user/map.py`, `frontend/user/map.html`, `location-search.js` | Yes | Reuse existing search/geo functions. Current coordinates must be client-provided only after permission; never synthesize coordinates. Validate CRS/ranges and provenance. |
| Dashboards | User complaint history/notifications/insights/map, officer queue/stats/history/notifications, admin review and hospital dashboards | dashboard/admin modules and HTML pages | Yes | Agent should reuse their APIs and authorization rules; avoid duplicating dashboard aggregation. |
| Monitoring | Prometheus FastAPI Instrumentator and DB pool metrics; Prometheus/Grafana compose services | `backend/main.py`, `db/metrics.py`, monitoring config | Yes | Add low-cardinality agent metrics. Add trace sampling/redaction if Langfuse/LangSmith is selected. |
| Tests | Domain tests exist for complaint persistence/location, officer jurisdiction/electricity review, healthcare matching/routing/ambulance/worker, waste jurisdiction/tracking, water monitoring, provider lookup, etc. | `backend/app/**/test*.py`, `conftest.py` | Yes | Add focused agent contract, auth isolation, injection, confirmation, cancellation, multilingual and regression tests in later implementation phase. Tests were not run during this inspection. |

### Reusable service/API opportunities

- Read complaint history and detail through `GET /api/user/complaints` and `GET /api/user/complaints/{complaint_id}`; both are citizen-scoped in the active route implementation.
- Reuse `/api/user/geography/search`, geography option/location APIs, and `/api/user/map` data for place discovery and complaint/map summaries. The current map route is user-authenticated and already handles geographic aggregation.
- Reuse existing healthcare complaint hospitals/predictions/assignment-history endpoints and verified hospital matching logic; add an assistant adapter only where the existing endpoint response is too UI-specific.
- Reuse verified electricity provider lookup/selection endpoints and water/waste status/complaint APIs where an actor has access.
- Reuse `get_db`, model/query helpers, role-specific auth checks, CSRF middleware, cache helpers, worker retry/heartbeat patterns, and Prometheus instrumentation.
- `backend/app/services/jurisdiction_eligibility.py` is a reusable policy service for scoped officer access, not a general assistant permission checker.

### Duplicate functionality / non-equivalent features

- Complaint classification is present in more than one historical/active generation (worker and domain inference modules), but no separate general dialogue or conversational routing service was found.
- Voice functionality in `frontend/user/submission.html` is a complaint-text dictation control. It is not an unrestricted voice assistant.
- Three.js in the same active page draws a low-power decorative city scene. No conversational avatar, state model, animation events, or TTS integration is present.
- Redis exists in app integration, but current complaint job claims and retry records are PostgreSQL-backed. Avoid describing this as a Redis worker queue.
- `ComplaintEmbedding` stores embedding metadata/IDs, and `faiss-cpu` / sentence-transformers exist in `requirements.txt`; this does not verify a deployed vector store or a useful, current semantic retrieval pipeline for assistant memory.

## 3. Existing API/workflow assessment

The API is split by functional routers registered in `backend/main.py`, while route handlers often contain session checks, DB queries, and domain logic directly. This means the safest integration target is an assistant service layer that invokes established services or performs clearly isolated read queries under a user identity, not LLM-selected raw URLs or unrestricted generic HTTP tools.

Current workflows include:

- **Complaint:** authenticated citizen submission with text/image/location; background classification/job state; citizen complaint listing/details, deletion/verification and notifications; officer list/detail/status/history and assignment-oriented handling.
- **Healthcare:** hospital and service verification, complaint hospital options/predictions, citizen assignment and assignment history; hospital workflows; ambulance dispatch/assignment, status and GPS history.
- **Electricity:** subtype inference and manual review state, verified provider catalogue and jurisdiction coverage, citizen provider lookup/selection.
- **Water:** subtype inference, water alerts and notifications, village-level aggregation.
- **Waste:** waste-driver registration and review, jurisdiction, GPS updates/monitoring, complaint subtype and collection tracking.
- **Maps/location:** geography hierarchy and free-text search, map summaries and PostGIS-derived extents/centroids; browser geolocation also exists in user complaint flow, ambulance crew, waste driver, and demo map pages.

For the first agent release, use a small read-only set such as “list my recent complaints”, “explain the latest status of complaint X”, “find hospitals matching my healthcare complaint”, and “look up a place/provider using stored filters”. Defer complaint filing, deletion, verification, hospital assignment, officer status changes, dispatch, and all admin operations until confirmation UX, idempotency, ownership checks, and audit requirements are specified.

## 4. Target natural-language voice architecture

```text
Browser microphone (explicit user action)
  → browser STT or bounded audio upload to chosen STT service
  → assistant request with transcript, session cookie, CSRF token, locale, task/session ID
  → FastAPI assistant endpoint (authentication, CSRF, rate/size limits)
  → agent service (Gemini via LangChain; validated tool calls)
  → LangGraph StateGraph (conversation/task state and interrupts)
  → application-owned authorized tools (small allowlist)
  → existing CIVIX domain services/APIs and PostgreSQL
  → result validation / side-effect verification / audit record
  → concise natural-language response plus optional speech output
  → browser TTS, with accessible text transcript
```

The LLM should receive natural user text and a small tool catalogue; do not add a phrase dictionary, keyword router, or scripted dialogue. Tool choice can be dynamic within the permissions-filtered catalogue for the actor and current page. The model must never decide or expand its own permissions.

Prefer the app’s same-origin API boundary for browser interaction. Keep Gemini credentials server-side. Audio should not be persisted by default; establish retention and consent before any provider logging or storage. Return text and structured state events, not fabricated “success” messages. A tool result must be checked against the persisted state or an authoritative API response before the agent says an operation completed.

## 5. LangChain and function calling

### Gemini integration

`requirements.txt` already pins `google-genai==2.34.0`, but active source does not use it. LangChain’s Gemini integration would ordinarily be supplied by a separate Google integration package; it is not present in either checked manifest. Confirm the selected LangChain integration’s supported Gemini API/model and Python compatibility before pinning packages. A direct Google Gen AI client is also a viable thin integration if LangChain adds little value, but the requested agent stack can use LangChain for structured tool binding and provider invocation.

### Tool schema/design

Use typed Pydantic input/output schemas with strict bounds and explicit optionality. Examples: `complaint_id` positive integer; `limit` clamped to a small maximum; locale from supported values; coordinates bounded to latitude/longitude ranges and tagged with source/time/accuracy. Do not accept `user_id`, `role`, `admin_id`, SQL, filesystem paths, arbitrary URLs, arbitrary API paths, or raw headers as model-controlled fields.

A practical initial catalogue is three to six tools: citizen complaint list/detail, an existing geography search, a specific healthcare/hospital lookup, and possibly a verified electricity provider lookup. Combine closely related read behavior behind a single semantically clear tool only when it maps cleanly to a current domain service. Do not wrap every endpoint. Avoid tools that return whole ORM objects, PII, uploads, driver live GPS, or unbounded lists.

### Dynamic selection, results, errors, and authorization

- Build the available tool set from server-known authenticated identity and role, then execute each call through a server-owned adapter.
- Derive user/session identity from `Request.session`; never trust tool arguments for actor identity. Reapply resource ownership and jurisdiction rules inside each tool call.
- Validate all input with schemas and application policy; add object-level access checks even when a route previously checked them.
- Return a small normalized result with source IDs, status, timestamp, and a user-safe explanation. Strip irrelevant PII and internal stack traces.
- Return structured errors (`not_found`, `not_authorized`, `needs_clarification`, `needs_confirmation`, `retryable`, `failed`) to the graph; do not give raw DB/provider exceptions to Gemini.
- For side effects, have the model propose a typed operation and natural-language confirmation summary; server records a short-lived pending operation bound to user/session and request hash. Execute only after explicit confirmation, revalidate authorization/state, use idempotency keys where supported, and verify resulting state.
- Existing entry points best suited to adapter reuse: `user_complaints.py`, `map.py`, `healthcare/api.py`, `ambulance_api.py`, `admin/review.py`, `waste/routes.py`, and domain inference/services. Keep admin/officer-only tools out of citizen catalogue.

## 6. LangGraph StateGraph and changing tasks

Recommended minimal graph nodes:

1. `ingest_and_guard`: normalize text/locale, identify actor/session, apply request limits and policy checks.
2. `load_context`: load bounded recent turns and active task summary.
3. `model_step`: call Gemini with available tools; allow natural language response, clarification, or a typed tool proposal.
4. `validate_proposal`: validate schema and authorization, classify read vs mutation, detect whether the proposal replaces an active task.
5. `confirm_or_execute`: interrupt for mutation confirmation; otherwise invoke tool with deadline/cancellation token.
6. `verify_and_summarize`: verify tool result and create a concise answer; retry only safe transient failures with bounded policy.
7. `persist_and_respond`: persist approved conversation/task metadata and return text/state events for UI/TTS.

State should include conversation/session IDs, actor ID (server populated), bounded messages or summary, active task ID and status, extracted entities with provenance, pending confirmation ID, tool call IDs/results, cancellation flag, locale, and timestamps. Keep raw transcript/audio out of long-term memory unless separately approved.

Use a stable conversation ID plus LangGraph checkpointing, with a PostgreSQL-backed checkpointer if the selected supported package is compatible; otherwise store graph state in dedicated PostgreSQL tables through an adapter. Redis can provide short TTL locks and pub/sub for active cancellation/progress but should not be the only durable checkpoint. Checkpoint schema versioning and TTL/retention are required.

For “Find a nearby hospital” then “Actually, check my previous electricity complaint instead”: each new user turn should enter the same conversation state, mark an unfinished cancellable task as superseded, signal its cancellation token, and route the new request through `model_step`. The old task’s late tool result must not overwrite the active task or be spoken as current. Some synchronous DB calls may not be interruptible mid-query; use short query deadlines and discard late results. Use explicit graph interrupts for confirmation and resume only with a signed/session-bound pending operation. Support task replacement/cancellation as first-class state transitions, not keyword rules.

## 7. Memory and context strategy

| Memory type | Recommended storage/use |
|---|---|
| Turn/session memory | PostgreSQL conversation/turn records with ownership, minimal content, timestamps, locale, and retention; bounded last turns supplied to model. Redis may cache active session state. |
| Active task/checkpoint | PostgreSQL LangGraph checkpointer or app-owned checkpoint table; Redis TTL cancellation signal/lease. Persist task status and supersession explicitly. |
| Long-term memory | Initially avoid open-ended personal memory. Reuse verified profile village and explicit user preferences only when useful and disclosed. Store structured preferences with a clear edit/delete/retention policy. |
| Summarization | Summarize older conversation turns into a compact, periodically refreshed session summary. Summaries are untrusted context, not authorization evidence. Re-check current records and access on every tool call. |
| Entity tracking | Store typed entities and provenance (user utterance, API result, profile, browser location) with timestamps and confidence. Ask when a referent is ambiguous or stale. |
| Context management | Keep the system policy, current task summary, a few recent turns, and only the tool schemas relevant to actor/current task. Bound model output, tool results, history size and token budget. |
| Privacy | Tenant/actor scoped reads; no cross-user retrieval; encrypt transport/storage; redact sensitive values from logs/traces; support deletion/retention rules. Never use memory as a substitute for authorization. |

PostgreSQL is already available for durable memory. Redis is already integrated but is not configured as a service in checked-in `docker-compose.yml`; deployment supplies `REDIS_URL` (required in production by rate limiting and checked in lifespan). No vector DB is required for session memory or direct complaint lookup. `ComplaintEmbedding` and FAISS dependencies exist, but do not demonstrate an active semantic retrieval service. Add vector retrieval only if evaluation shows users need semantic search across large historical complaint corpora beyond current DB filters; keep retrieval actor-scoped and cite record IDs.

## 8. MCP assessment

MCP is not necessary for internal CIVIX tools. Direct in-process LangChain tools that call existing services are lower latency and preserve explicit session context and current authorization. Creating an MCP server around each internal API would add another protocol and auth boundary without a demonstrated interoperability need.

An MCP client becomes useful when a selected external system already exposes a maintained MCP server (for example, an approved maps/routing or public information provider) or when separately deployed CIVIX services need a standard tool boundary. In that case, use an allowlisted server registry, server-side credentials, per-user delegation only where provider supports it, strict timeouts, output limits, and a capability-to-role map. Never expose arbitrary discovered MCP tools to the model or forward the CIVIX cookie/session to an external server. No MCP package, server, or client was found in active code or manifests.

## 9. Voice and location

### Current frontend facts

- `frontend/user/submission.html` uses `window.SpeechRecognition || window.webkitSpeechRecognition`, interim/final results, and locale options `mr-IN`, `hi-IN`, `en-IN`; it first calls `getUserMedia` and stops the temporary tracks, then starts browser recognition.
- The page has a separate explicit “Use My Current Location” control using `navigator.geolocation.getCurrentPosition`. The user action triggers the browser permission flow. Stored fields include complaint latitude/longitude and a textual address; user profile has village hierarchy.
- Geolocation is also used by waste-driver and ambulance-crew dashboards for operational sharing. It is explicitly started/stopped in those role flows. `Permissions-Policy` in `backend/main.py` currently permits same-origin geolocation but disables microphone and camera (`microphone=()`), which may block the existing page microphone path in supported browsers unless deployment/header behavior differs. This is a concrete compatibility issue to resolve for any assistant and likely existing dictation.
- The Three.js module is loaded from jsDelivr at version 0.160.0 and already has low-power/reduced-motion handling. Network/CSP availability is an external runtime dependency.

### Target behavior

For location-dependent requests, answer first with a natural consent request (“I can use your current location to find nearby hospitals. May I access it?”). Only after the user agrees, call browser geolocation and send real coordinates, accuracy, timestamp, and source to the server. If permission is denied/unavailable, ask for a place or use a clearly labeled stored village if the user accepts. Never infer coordinates from a place name or fabricate GPS data. Enforce geographic bounds and avoid retaining precise coordinates beyond the task unless required by an explicitly approved workflow.

For voice, preserve text input as a fallback and display recognized text before consequential actions. Browser SpeechRecognition has variable browser support and provider behavior; it should not be treated as uniform or inherently private. Browser `speechSynthesis` can provide an initial TTS path with voice availability checks; a server TTS service is needed if consistent voice quality/voice choice across platforms is required. Evaluate English, Marathi, and code-switched Hinglish with native speakers. Locale selection can be user-controlled or inferred by the model from transcript, but do not route using a fixed phrase list. Interrupt playback on new speech/user action, use end-of-utterance detection and echo control, and let a new request replace a running task.

## 10. Monitoring, evaluation, and security

### Minimum effective monitoring

- Keep Prometheus/FastAPI metrics; add agent request counts, latency by stage, tool name/status, interruption/confirmation counts, provider failures, token/input/output counts, and estimated spend. Use bounded labels; never put user IDs, complaint IDs, transcript text, or coordinates in metric labels.
- Add structured application logs with request/conversation correlation IDs and redaction. Log tool identity, authorization decision, result category, and side-effect verification without sensitive content.
- Choose **one** trace/evaluation platform initially. Langfuse is a reasonable self-hostable option if deployment wants data residency/control; LangSmith is a reasonable managed option if operational simplicity and LangGraph-native workflow are prioritized. Either needs prompt/transcript redaction, sampling, access controls, retention, and provider/subprocessor approval. OpenTelemetry is useful for vendor-neutral service spans/metrics and can export to an existing collector; it is complementary and can be added later. Avoid enabling all three at launch.
- Build an offline evaluation set before rollout: natural-language task success, tool selection, authorization denials, refusal/clarification, confirmation behavior, multilingual transcription, task replacement, hallucination rate, latency and cost. Use deterministic mocked CIVIX tool results and a staging DB.

### Security model

- Treat user speech, transcript, retrieved records, attachments, tool output, and MCP output as untrusted input. Defend against prompt injection by keeping policy outside retrieved text, restricting tools to a server-selected allowlist, validating arguments, limiting outputs, and requiring confirmation on mutations.
- Apply object ownership and officer jurisdiction checks in application tools on every invocation. Do not let the model choose role, actor, SQL, route, or arbitrary URL.
- Keep Gemini/STT/TTS secrets on the server, use environment/secret management, rotate and scope credentials, and do not put keys into browser code or prompts.
- Maintain cookie session and CSRF behavior for same-origin writes. Add request/audio byte caps, rate limits by actor/IP, provider timeouts, concurrency limits, abuse detection and cost ceilings.
- Minimize PII sent to LLM providers; redact identifiers and omit unrelated records. For logs/traces, store IDs or redacted summaries rather than raw speech, full complaint text, medical details, or coordinates. Define retention, deletion, consent, and provider data-use settings.
- Require explicit confirmation for complaint create/delete/verification, hospital assignment, dispatch, status updates, provider selection, and officer/admin actions. For high-impact actions, require a fresh server-side review of authorization and resource state after confirmation.
- Use an existing `AuditLog` only after validating its current schema/usage and transaction semantics; consider a dedicated append-only agent tool audit record for invocation/confirmation/result IDs if current fields are insufficient.

## 11. Frontend / Three.js integration

The current plain JavaScript frontend can host an assistant. Keep the interaction in an existing user page (likely user dashboard or a focused assistant panel in the citizen experience) and call the same-origin FastAPI endpoint with session credentials and CSRF token on state-changing requests. No React component is technically required. React Three Fiber is not justified by one existing vanilla Three.js scene.

Reuse patterns and the Three.js module in `frontend/user/submission.html` only if the assistant should share that scene; otherwise extract/reuse the current Three.js setup in a narrowly scoped future frontend module. Use explicit UI states: idle, listening, transcribing, thinking, tool-running, waiting-confirmation, speaking, interrupted, and error. Announce state/accessibility text; show transcripts and tool effects; disable repeat submissions while preserving a cancel/replace action. Keep state visualization separate from authorization and backend execution. Avoid adding controls unrelated to an actual voice/text interaction.

## 12. Compatibility and operational risks

| Risk | Evidence / impact | Recommendation |
|---|---|---|
| Dependency manifests disagree | `requirements.txt` pins FastAPI 0.116.1, SQLAlchemy 2.0.43, Pydantic 2.14.2 and older Transformers; `requirements-prod.txt` pins FastAPI 0.142.2, SQLAlchemy 2.1.3, NumPy 2.4.6 and newer Transformers. Both manifests lack LangChain/LangGraph/MCP and STT/TTS server SDKs. Existing `google-genai` is only in the broad requirements file. | Determine the actual deployment install path and supported Python version; create a tested, bounded dependency set and resolve framework/ORM/NumPy/ONNX conflicts before agent integration. Do not infer compatibility from pins alone. |
| Python version / package support | No `.python-version`, `pyproject.toml`, or CI runtime matrix was found. Several versions in manifests are unusually recent relative to common deployment runtimes. | Verify deployed interpreter and wheels, then lock exact compatible versions in a clean environment. |
| App startup writes schema | `backend/main.py` calls `Base.metadata.create_all`, creates PostGIS extension, and alters `villages.geometry`; Alembic also exists. | Resolve migration ownership and deployment privileges before adding conversation/checkpoint tables. Do not add schema by `create_all` alone. |
| Sync ORM in async API | DB sessions and handlers are mostly synchronous; long LLM/STT waits can occupy request workers if called carelessly. | Use bounded async provider clients or threadpool isolation, concurrency limits, query timeouts and streaming/progress where useful. Keep DB transactions short and outside model waits. |
| Session/role complexity | User, officer/admin, driver and hospital owner flows have distinct guards; authorization is commonly embedded in handlers. | Define a centralized assistant actor context and explicitly supported roles; tools must call policy checks and must not inherit admin capability from a generic `admin_id`. |
| Existing CSRF + microphone policy | CSRF middleware is suitable for write calls, but `Permissions-Policy` blocks microphone. | Adjust policy only in a later authorized implementation and verify browser behavior; keep explicit user gesture and secure context requirements. |
| Incomplete/uncertain backend routes | Some active dashboard/domain logic appears directly in router handlers, and test artifacts/untracked files indicate an evolving tree. | Before implementation, map every target tool to the exact active route/service and test its auth/response contract. No live API/database calls were made in this audit. |
| Interactive cancellation | Current worker queue has retries and stale-job recovery but no conversational task replacement signal. | Add separate task IDs, cancellation tokens, supersession checks and result discard rules. Do not equate worker job lock release with cancellation of an in-flight model/provider call. |
| Location privacy | Precise location is used in complaint and operational GPS workflows. | Consent before assistant location access; include provenance/accuracy; minimize retention and do not reuse operational GPS in a citizen assistant. |
| Third-party latency and spend | LLM, STT, TTS and external MCP providers add variable latency, availability, and cost. | Start with text and one speech path; set per-turn token/time limits, quotas, circuit breakers and cost alerts. Stream only where UI can safely handle partial answers. |
| CDN dependency | Three.js imports from jsDelivr. | Confirm CSP/network policy; consider serving a pinned asset locally if reliable offline/deployment behavior is required. |
| Worktree baseline | Many modifications, deletes, untracked modules and backups are present. | Preserve current tree and establish source-of-truth/branch status before Phase 2. |

### Credential requirements to decide

- Gemini API key/project and model selection, quotas, region/data controls and billing owner.
- If browser STT is insufficient: STT provider credentials, supported Marathi/Hinglish behavior, retention and audio processing terms.
- If server TTS is selected: provider key, voice/language support, audio delivery/storage policy.
- Optional Langfuse/LangSmith/OTel endpoint and credentials, retention/access settings.
- Optional external maps/routing MCP credentials and delegated user authorization model.
- Production Redis URL is already required; verify actual Redis deployment, TLS/auth and persistence policy.

## 13. Implementation roadmap (for a later approved phase)

1. **Baseline and product boundary:** establish clean source-of-truth files/deployment versions; choose supported roles and first use cases; define read-only launch scope, privacy/retention, languages, provider and availability targets.
2. **Dependency and configuration spike:** validate Python/runtime compatibility for Gemini + LangChain + LangGraph and chosen graph checkpointer; pin minimal packages in a clean environment; define secrets and environment validation.
3. **Agent service foundation:** add an isolated assistant service/router in `backend/main.py` composition; derive actor from session, preserve CSRF/rate limits, add schemas, safe errors and small read-only tools over existing domain code.
4. **Conversation state:** add bounded PostgreSQL conversation/task/checkpoint persistence with migration revisions and retention; use Redis only for ephemeral locks/cancellation if available; add replace/cancel semantics.
5. **Text-first evaluation:** exercise unrestricted natural-language input, tool selection, authorization, injection, ambiguity, task switching, timeout/retry, and factual grounding using deterministic fixtures.
6. **Voice UI:** add explicit microphone interaction to the selected existing citizen frontend page; resolve microphone Permissions-Policy; implement speech input and TTS with text fallback, consent and interruption handling; validate en-IN/mr-IN/Hinglish with native speakers.
7. **Confirmed mutations:** after read-only quality/security gates, expose only selected actions with confirmation, idempotency, audit, and result verification; retain existing CIVIX APIs as the system of record.
8. **Monitoring and staged rollout:** add redacted traces/metrics/cost limits and offline evaluation; launch behind a feature flag to a limited cohort; review failure/latency/privacy evidence before widening access.
9. **Optional MCP:** integrate only a specific external provider after a clear use case, security review, registry allowlist, and auth model are approved.

## 14. Testing strategy (future implementation)

- **Unit:** schemas, argument boundaries, actor construction, authorization policy, tool result normalization, state transitions, cancellation/supersession, confirmation tokens, summaries and redaction.
- **API integration:** authenticated and unauthenticated access, citizen-to-citizen isolation, role/jurisdiction checks, CSRF on mutations, rate limits, session expiry, malformed tool calls, provider timeout, safe errors and idempotency.
- **Graph scenarios:** user changes intent during a slow tool; late result is discarded; confirmation pauses/resumes once; cancel then replace; retryable vs terminal failures; checkpoint restart and retention expiry.
- **Domain regression:** tools return the same ownership-filtered records/status as current complaint, map, healthcare, electricity, water and waste APIs. No duplicate writes or altered legacy workflows.
- **Security:** prompt injection in user text and returned records; attempts to request another user’s complaint, admin functions, arbitrary SQL/URL/MCP discovery, oversized audio, replayed confirmation, and sensitive output leakage.
- **Voice/browser:** permission granted/denied, unsupported browsers, no speech/network, Marathi/English/Hinglish, microphone policy, TTS interruption, accessibility/text fallback and reduced motion/WebGL failure.
- **Quality/evaluation:** curated multilingual intents, paraphrases, ambiguity, corrections and task replacement; grounded answer checks, tool precision/recall, false completion rate, hallucination rate, latency and cost. Keep the evaluation set versioned and do not use production PII.
- **Operations:** clean install from the selected manifest, migration upgrade/downgrade rehearsal in disposable DB, Redis unavailable behavior, worker coexistence, provider quota/rate behavior and trace redaction.

## 15. Verified facts, assumptions, and open questions

### Verified from repository source

- FastAPI is active, routers are explicitly composed in `backend/main.py`, and static pages are mounted from `frontend/`.
- PostgreSQL/PostGIS, SQLAlchemy, Alembic, Redis client plumbing, SlowAPI, Prometheus instrumentation, and a separate complaint AI worker are present.
- User/officer/driver identities are represented in session keys; role and ownership checks are performed by active route helpers/handlers. Authenticated unsafe requests pass through CSRF validation.
- Complaint, healthcare, ambulance, water, waste, electricity, geography, map, dashboard, notification, and review workflows have active files/models/routes.
- Browser speech dictation supports the code paths and locale options described above; active Three.js exists in the complaint submission page.
- No active LangChain, LangGraph, MCP, Langfuse, LangSmith, or OpenTelemetry implementation was found in the searched active source/manifests. `google-genai` is pinned but not used by active backend source.
- Existing tests are present; no tests or migrations were run as part of this inspection.

### Assumptions requiring validation

- `requirements-prod.txt` is intended for deployment, but the actual container/build installation path should be checked (`Dockerfile` is the determining source and must be confirmed before Phase 2).
- Redis is expected to be externally provisioned in production because compose contains no Redis service; actual hosted deployment configuration was not inspected.
- Browser SpeechRecognition may use browser/vendor-managed services; exact transcription handling depends on the browser and is not established by repository source.
- LangGraph PostgreSQL checkpointer package/API compatibility and Gemini integration package versions require a clean-environment compatibility spike.

### Questions requiring product/owner approval before implementation

1. Which users get the assistant first: citizens only, or also officers/hospital users/admins? Recommended launch: citizens only, read-only.
2. Which first workflows must it complete, and which mutations are in scope after read-only rollout?
3. Is browser speech recognition acceptable for launch, or is a chosen server STT provider required for consistent Marathi/Hinglish support? What audio retention is allowed?
4. Is browser TTS acceptable, or is a provider voice/style requirement important?
5. What conversation/transcript retention and deletion policy should apply? May any redacted trace provider receive prompts/tool results?
6. Which environment is authoritative for Python and dependency versions, and is the current uncommitted/untracked repository state the intended Phase 2 baseline?
7. Is external maps/routing integration needed now? If yes, which provider and delegated credential model? MCP is not otherwise recommended initially.
8. Should precise current location be available only for one-turn nearby searches, or may the user explicitly save a location preference?
9. What latency, availability, monthly cost, and rollout targets should constrain model/STT/TTS choices?

## Completion report

- **Directories inspected:** active backend, frontend, migrations, dependency/deployment/monitoring configuration, and security audit artifacts listed above.
- **Relevant files inspected:** application composition, models/DB/cache/Redis, complaint/worker, auth/security, domain routers/services, role dashboards, active complaint/map/voice/Three.js frontend code, migrations inventory, manifests and deployment files.
- **Reusable components identified:** existing session/CSRF/rate limits, typed FastAPI/domain APIs, user complaint/map/geography/healthcare/provider read paths, domain models, worker retry patterns, PostgreSQL, Redis client, Prometheus metrics, active plain-JS UI and Three.js scene.
- **Missing capabilities verified:** no active conversational Gemini integration, LangChain, LangGraph, MCP, assistant memory/checkpoint, response TTS, agent cancellation/confirmation graph, or LLM tracing/evaluation pipeline was found. Current voice support is dictation only. No vector DB-backed assistant retrieval is verified.
- **Architecture decisions recommended:** same-origin FastAPI assistant boundary; session-derived actor and filtered tool allowlist; LangChain/Gemini tools over existing domain functions; LangGraph with explicit checkpointed tasks/interrupts and task replacement; PostgreSQL durable context with Redis ephemeral coordination; no internal MCP initially; keep existing non-React frontend and Three.js; read-only first, confirmed writes later; one redacted monitoring/eval platform.
- **Risks identified:** dependency/runtime mismatch and missing agent packages, microphone Permissions-Policy conflict, schema creation plus Alembic ownership, sync DB handlers, authorization fragmentation, audio/PII retention, location sensitivity, provider latency/cost, cancellation semantics, CDN reliance, and highly modified worktree baseline.
- **Questions requiring approval:** the nine product/runtime/privacy decisions listed in section 15.

**PHASE 1 STATUS: COMPLETE** — the repository audit and architecture report are finished. No Phase 2 implementation has started. Awaiting your approval before Phase 2.
