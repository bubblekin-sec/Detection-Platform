# Porting the workflow engine

For whoever (a person or a coding agent) moves this package into another FastAPI application. It is written to be
read without access to the repository it came from. The design is in that repository's
`docs/plans/workflow-builder.md`.

Status: **slice 1 of 9.** Workflows of `tool` steps can be defined, validated, versioned, queued, run, cancelled and
inspected. Skills, `for_each`, `condition`, agent steps and the assistant tool set are not built yet; their places in
the format are reserved (see "What is not here yet").

## What this package is

A workflow is a JSON document: an ordered list of steps, each calling a registered **tool** (a Python function with
pydantic input and output models), with step inputs wired to the run's input or to earlier steps' outputs. The engine
validates documents, stores them as immutable versions, queues runs, and executes them step by step, recording each
step's output, error and token use.

It depends only on the Python standard library, `pydantic` (v2) and `sqlalchemy` (2.x). `tests/test_package.py`
fails if any other import appears, including one from the host application.

| Module | Holds |
| --- | --- |
| `definitions.py` | The document model (format version 1) and the reference syntax |
| `validation.py` | `validate_workflow`, `validate_run_input`, `Caps` (platform maximums), `Invalid` (list of `"field: message"`) |
| `registry.py` | `ToolRegistry`, `Tool`, `ToolContext` (`record_tokens`), `ToolError` |
| `store.py` | The four `wf_` tables (own `EngineBase` metadata) and their statements |
| `runner.py` | `claim_and_run_next`, the only function a host needs to execute runs |
| `generate.py` | Writes `schema/workflow-v1.schema.json` and `sql/*.sql`; a test fails if they are stale |
| `tests/` | The engine's own tests, on PostgreSQL and SQL Server |

## Steps to port

1. **Copy this folder unchanged** next to the host's application package, so `import workflow_engine` works. If a
   change inside it seems necessary, the need almost always belongs in the host's adapter code instead.
2. **Create the tables.** The engine's tests build their tables from the scripts in `sql/`, so those are exactly what
   was tested.
   - With Alembic: copy the source repository's `api/migrations/versions/0011_workflow_engine_tables.py`, set its
     `revision` and `down_revision` to fit the host's history, and add `workflow_engine.store.EngineBase.metadata` to
     `target_metadata` in the host's `env.py` (a list is accepted).
   - Without Alembic: run `sql/mssql.sql` (Azure SQL / SQL Server; batches separated by `GO`) or `sql/postgresql.sql`.
3. **Register tools.** Build one `ToolRegistry` at start-up and register the host's tools. A tool is
   `fn(given: InputModel, context: ToolContext) -> OutputModel`. Raise `ToolError("message")` for a failure the user
   should read; any other exception is recorded as an internal error without its message. Call
   `context.record_tokens(n)` for model tokens spent. Tools read and propose only: never register one that approves,
   deploys or pushes.
4. **Add HTTP routes** that call the engine. The source repository's `api/app/workflows/router.py` is a complete example:
   - `PUT /api/workflows/{slug}`: `validate_workflow(document, registry, caps)` then `store.save_workflow`. Return
     `Invalid.errors` as a 422 and `VersionConflict` as a 409.
   - `POST /api/workflows/{slug}/runs`: `validate_run_input`, then `store.queue_run`.
   - `GET /api/workflow-runs/{id}`, `POST /api/workflow-runs/{id}/cancel` (`store.request_cancel`). Cancel is
     immediate for a queued run, and for a running one whose runner is gone (when you pass a liveness check, step 6).
     Otherwise it sets `cancel_requested` and the run stops before its next step; a request during the last step is
     too late and the run ends `succeeded`.
   - `GET /api/workflow-schema`: serve `generate.json_schema()`. (Not under `/api/workflows/`, where it would hide
     a workflow whose slug is `schema`.)
5. **Supply identity.** `save_workflow(author=...)` and `queue_run(started_by=...)` take plain strings. Pass the
   signed-in user. The source repository passes `"local"`, as it has no sign-in.
6. **Run the runner.** Something must call
   `claim_and_run_next(session_factory, registry, runner_id=..., settings=RunnerSettings(...))` in a loop, sleeping
   briefly when it returns `None`. Runs take minutes, so never call it inside a request.
   - `runner_id` must identify this runner process (the source repository uses `hostname:pid`). Each run records the
     runner that claimed it, and only that runner may write to it.
   - `RunnerSettings.stale_after` (default 30 minutes): a running run with no progress for this long is failed by the
     next runner. It must exceed the longest single step.
   - `RunnerSettings.is_alive` (optional): a function `runner_id -> bool`. With it, a run whose runner died is failed
     by the next runner at once and can be cancelled at once (pass the same function to `request_cancel`). Without
     it, such a run stays `running` until `stale_after`. The source repository backs it with its worker-heartbeat
     table (`api/app/workflows/__init__.py`, `runner_alive`).
   - A background thread started in the API's lifespan is enough to begin with. A restart interrupts the run in
     progress, which is then failed as described above and can be started again.
   - A separate worker process is the durable choice. Any number of runners may share the queue: the claim locks the
     row and skips locked rows (`FOR UPDATE SKIP LOCKED` on PostgreSQL, `WITH (UPDLOCK, ROWLOCK, READPAST)` on
     SQL Server), and `tests/test_store.py` proves two runners never claim the same run on both databases.
7. **Set the caps** from the host's settings: `Caps(max_token_budget=..., max_steps=...)` for validation, and the same
   budget maximum when queueing.
8. **Run the engine's tests** against the host's database (below).

## Database notes

- Generic column types only: JSON is stored as text on SQL Server (`NVARCHAR(max)`) and never queried by path;
  timestamps are timezone-aware (`DATETIMEOFFSET` on SQL Server) and always come from the caller's clock.
- All text columns are Unicode (`NVARCHAR`), so SQL Server compares them with the driver's NVARCHAR parameters
  without converting the column, which would turn the queue claim's index seek into a scan. Name lengths are
  validated in UTF-16 units, the way SQL Server counts them.
- The SQL Server tests run with `READ_COMMITTED_SNAPSHOT ON`, the Azure SQL Database default.
- SQLAlchemy silently ignores `with_for_update(skip_locked=True)` on SQL Server. The engine adds the table hint
  itself; keep it if you ever touch `store.lock_next_queued`.
- `wf_step_results.item_key` is `''` (never NULL) outside a `for_each`, because the two databases treat NULLs in unique
  constraints differently.

## Testing

From the folder that contains `workflow_engine/`:

```
pytest workflow_engine/tests
```

| Variable | Default | Notes |
| --- | --- | --- |
| `WORKFLOW_TEST_BACKENDS` | `postgresql,mssql` | A host with only SQL Server sets `mssql`. |
| `WORKFLOW_TEST_POSTGRES_URL` | `postgresql+psycopg://detection:detection@127.0.0.1:5432/workflow_test` | |
| `WORKFLOW_TEST_MSSQL_URL` | `mssql+mssqlpython://sa:Detection-test-1@127.0.0.1:1433/workflow_test?TrustServerCertificate=yes` | |

A selected backend that is unreachable, or whose driver isn't installed, stops the session, except SQL Server with
every variable left at its default, which is skipped. The tests create the `workflow_test` database if it is missing
(the login needs that right), set `READ_COMMITTED_SNAPSHOT ON` on SQL Server, and drop and recreate the engine's tables
from `sql/<dialect>.sql`, so never point them at a database with real data. Any SQL Server driver SQLAlchemy supports
works (`mssql+pyodbc://...` with ODBC Driver 18, for example); the source repository uses `mssql-python`, which needs
no system driver.

## What is not here yet

Planned, in order, with the document format extended rather than changed:

- Skill steps (instructions, input and output schema, model tier), and a `ModelClient` interface for the host's model
  endpoint.
- `for_each` and `condition` steps, `succeeded_with_errors`, and re-running from failed steps.
- `CatalogProvider` (detection catalog search) and `DraftSink` (where drafted rules go for review) interfaces.
- Agent steps (tool calling with turn and token limits).
- An assistant tool set: functions with JSON schemas that a chat assistant registers to draft and validate workflows.
- Triggers other than manual, and export of definitions to files.
