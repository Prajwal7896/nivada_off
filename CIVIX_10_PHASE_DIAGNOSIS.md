# CIVIX 10 Phase Diagnosis

Date: 2026-12-29

## Scope and constraints

Inspected the active FastAPI application, assistant modules, frontend assistant and complaint voice paths, SQLAlchemy/Redis setup, dependency manifests, route and middleware registration, migrations inventory, and available backend tests. The working tree was already extensively modified before this diagnosis; existing changes, backups, datasets, and database artifacts were left intact. No database operation or migration was run.

## Architecture

The existing application is a FastAPI service with server-served HTML/JavaScript, SQLAlchemy/PostgreSQL domain services, a separate complaint worker, Redis client/cache plumbing, session-cookie authentication, CSRF middleware, and role-specific routes for citizens, officers, admins, healthcare, water, waste, and electricity. The assistant is integrated as one citizen router. Its graph uses LangChain tools and LangGraph; tools are allowlisted, typed, read-only except for local complaint-draft validation, and bound to the authenticated citizen ID. Conversation context uses citizen-keyed Redis records with bounded in-process fallback. No MCP client/server, MCP dependency, persistent conversation table, or durable long-term assistant memory was found.

## Verified findings and repairs

| ID | Finding | Action | Verification |
|---|---|---|---|
| A1 | When conversation compression failed after the history limit, the API returned an answer but skipped saving the current exchange. | Changed the fallback to retain the latest bounded turns and prior summary; updated the assistant regression test. | Code path and expected test reviewed; execution blocked by unavailable Python runtime. |
| A2 | Gemini client retries were explicitly disabled, so transient provider failures received no adapter retry. | Enabled two provider retries; the graph’s existing outer timeout continues to bound request duration. | Code/config reviewed; live provider call unavailable because no Gemini key was configured in `.env`; execution blocked. |
| A3 | Runtime virtualenv launchers refer to `C:\Users\prajw\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.11_qbz5n2kfra8p0\python.exe`, which cannot be launched here. | No safe in-repository repair: the underlying interpreter is absent from this environment. | Confirmed focused pytest and pytest launcher both fail before collection with “Unable to create process”. |
| A4 | No MCP implementation or MCP dependency exists. | No parallel integration added; no external MCP provider/use case is configured. | Confirmed by source and dependency search. |
| A5 | Assistant memory is short-lived (Redis TTL 30 minutes; process-local fallback). No durable long-term memory exists. | No migration introduced because no existing durable assistant storage or approved retention behavior exists. | Confirmed by memory implementation and model/migration inventory. |

## Phase status

| Phase | Status | Bugs found | Bugs fixed | Tests passed | Pending |
|---|---|---:|---:|---:|---|
| 1. Architecture | Inspected | 2 | 0 | 0 | Runtime import/circularity checks; full startup |
| 2. Gemini | Partial repair | 1 | 1 implemented | 0 | Execute regression tests and verify against live Gemini credentials/model |
| 3. Function Calling | Inspected | 0 | 0 | 0 | Execute tests; broader adversarial/runtime checks |
| 4. LangGraph | Inspected | 0 | 0 | 0 | Execute workflow tests and live provider validation |
| 5. CIVIX APIs | Inspected | 0 | 0 | 0 | End-to-end integration against running services |
| 6. Memory | Partial repair | 1 | 1 implemented | 0 | Execute regression test; decide and implement durable retention if required |
| 7. MCP | Not implemented | 1 capability gap | 0 | 0 | Requires an actual MCP integration/use case and executable environment |
| 8. Voice | Inspected | 0 | 0 | 0 | Browser/device permission and language testing |
| 9. Security & Database | Partial static review | 0 | 0 | 0 | Live DB/Redis, migrations, transaction and deployment security checks |
| 10. Verification | Blocked | 1 environment blocker | 0 verified | 0 | Restore a usable Python 3.11 runtime, then run suites and service checks |

## Verification record

- Test inventory: 23 backend test modules and 218 test methods found by source scan.
- Focused assistant command attempted: `venv\\Scripts\\python.exe -m pytest backend/app/assistant/test_assistant.py -q` — blocked before test collection because the configured interpreter cannot be created.
- Alternate `venv\\Scripts\\pytest.exe` attempt — same interpreter-launch failure.
- `git diff --check` was run; it reported whitespace warnings in pre-existing modified files outside the assistant changes. Assistant files are currently untracked in the pre-existing working tree, so ordinary tracked-file diff checks do not cover them.
- No tests passed or failed; none executed. No migrations created. No database writes performed.

## External and remaining blockers

- Gemini credentials and a reachable Gemini endpoint were unavailable for live verification. The local `.env` contains no Gemini key setting.
- PostgreSQL and Redis connectivity, Alembic current revision, application/worker startup, and department workflows were not run.
- MCP is absent; there is no configured external MCP service to test.
- Voice behavior depends on browser support, microphone permission, and browser speech services; source inspection cannot verify device behavior.
- The new and adjusted assistant tests need to be run once the virtualenv Python interpreter is restored. The broad repository test suite and frontend checks remain outstanding.
