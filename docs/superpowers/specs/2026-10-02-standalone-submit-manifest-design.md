# Standalone Submission Manifest Design

**Date:** 2026-10-02

## Objective

Record every successful non-grid submission in the existing run manifest so
`fluka-status` can monitor jobs launched through all standalone submission paths:
modern `fluka-submit sim.yaml`, legacy YAML, direct backend flags, folder mode, and
benchmark mode.

The grid and standalone paths must use one backend-owned source for manifest metadata.
Partial submission failures must preserve records for every scheduler submission that
already succeeded.

## Current State

Grid submission records successful jobs in `src/fluka/grid/run.py`. Standalone
submission flows all converge on `fluka.queue.service.submit_jobs()`, but that service
returns only `(iteration, scheduler_output)` tuples and never writes a manifest.
Consequently, `fluka-status` cannot see jobs created by a plain `fluka-submit` run.

Backend-specific manifest metadata is currently assembled by
`fluka.grid.backends.queue_adapter.manifest_extra()`. This places scheduler knowledge
in the grid adapter even though standalone submissions require the same metadata.

## Decisions

- The submission service owns standalone manifest recording because every standalone
  entrypoint already passes through it.
- Each queue backend owns its manifest metadata through a concrete or inherited
  `manifest_extra()` method.
- The grid adapter keeps its current helper as a compatibility seam, but delegates to
  the selected backend instead of rebuilding backend-specific dictionaries.
- Existing manifest schema, status resolution, `SubmissionSummary.results`, CLI flags,
  and scheduler submission behavior remain unchanged.
- No manifest entry is created for a dry run or a failed scheduler submission.
- A successful scheduler submission is recorded immediately, before attempting the
  next prepared job.
- Manifest-write failure never retries or re-submits the scheduler job. The scheduler
  result remains in `SubmissionSummary.results`, the recording error becomes a batch
  failure for the same iteration, remaining jobs are still attempted, and the command
  exits non-zero after the batch.

## Backend Metadata Contract

`QueueBackend` gains this non-abstract method:

```python
def manifest_extra(
    self,
    job_info: JobInfo,
    job_dir: str | Path,
    args: SubmissionConfig,
) -> dict[str, object]:
    return {}
```

Concrete behavior:

| Backend | Manifest `extra` |
| --- | --- |
| Task Spooler | `{}` inherited from `QueueBackend` |
| LSF | `{"job_dir": str(job_dir)}` |
| Slurm | `farm_out`, current user, and input filename as `job_name` |
| HTCondor | effective `stdout`, `stderr`, and `log` patterns mapped to `output`, `error`, and `log` |

Values come from the typed `SubmissionConfig` used for the actual submission. This
keeps defaulting, aliases, and explicit overrides identical between scheduler behavior
and status metadata.

## Standalone Recording

After `backend.submit()` succeeds, `submit_prepared()` appends its existing result
tuple and, unless `config.dry_run` is true, creates a `Job` with:

- `combo`: input filename stem;
- `run_idx`: prepared iteration;
- `run_name`: actual job-directory name;
- `run_dir`: actual job-directory path;
- `backend`: selected backend name;
- `job_id`: parsed from scheduler output with `parse_job_id()`;
- `input_file`: generated input filename without parent directories;
- `submitted_at`: current UTC timestamp in ISO 8601 form;
- `extra`: `backend.manifest_extra(...)`.

The manifest path is derived from `prepared_job.job_dir.parent`, not from the requested
configuration value. This records beside the output directory actually chosen by
filesystem setup, including collision-generated suffixes.

All standalone entrypoints gain this behavior automatically because direct flags,
single YAML, folder mode, benchmark mode, and modern `fluka-submit` call
`submit_jobs()`.

## Partial Failures and Error Boundaries

Scheduler `OSError` and `RuntimeError` behavior remains unchanged: record the failure,
attempt later jobs, and raise one `SubmissionBatchError` after the batch.

Manifest I/O or malformed-existing-manifest failures are converted to a contextual
`RuntimeError` stored in `SubmissionFailure`. The successful scheduler result remains
present in the summary, making clear that the job exists even though monitoring data
could not be persisted. Unexpected programming errors are not swallowed.

Manifest recording remains sequential. No locking or concurrent-writer protocol is
introduced because one submission service writes jobs serially in one process.

## Grid Integration

Grid recording stays in `fluka.grid.run` because grid identity includes parameter
combination names and run names unavailable to the standalone service. Its existing
recording timing and schema remain unchanged.

`queue_adapter.manifest_extra()` constructs the same typed submission configuration
used by grid submission, constructs the corresponding `JobInfo`, and delegates to
`QueueBackend.manifest_extra()`. Backend-specific mapping logic therefore exists only
in backend classes.

## Compatibility

- Existing manifest JSON needs no migration.
- Existing `SubmissionSummary.results` remains `tuple[tuple[int, str], ...]`.
- Existing partial-failure aggregation and logging remain valid.
- Dry runs continue creating prepared job files but never create phantom manifest
  entries.
- Repeated invocations retain current append-only manifest behavior.
- `fluka-status` needs no parser or resolver change.

## Files and Ownership

- `src/fluka/queue/backends/base.py`: default manifest metadata contract.
- `src/fluka/queue/backends/slurm.py`: Slurm status metadata.
- `src/fluka/queue/backends/lsf.py`: LSF status metadata.
- `src/fluka/queue/backends/htcondor.py`: HTCondor status metadata.
- `src/fluka/queue/service.py`: standalone success recording and manifest error
  aggregation.
- `src/fluka/grid/backends/queue_adapter.py`: compatibility wrapper delegating backend
  metadata construction.
- `tests/queue/backends/`: exact backend metadata tests.
- `tests/queue/test_service.py`: success, dry-run, partial-failure, actual-output-path,
  and manifest-write failure tests.
- `tests/grid/`: grid metadata regression coverage.
- `wiki/fluka-status.md`: remove grid-only limitation and document all submission
  paths.

## Testing

Focused tests must prove:

1. Standalone success writes one valid `Job` per submitted job.
2. Dry-run success writes no manifest.
3. Scheduler failure records only successful iterations and still attempts later jobs.
4. Manifest-write failure preserves scheduler success, attempts later jobs, raises one
   batch error, and never invokes scheduler submission twice.
5. Manifest lands beside the actual output directory selected by setup.
6. Each backend returns exact metadata from effective typed values.
7. Grid records unchanged metadata through the delegating compatibility helper.
8. Direct, YAML, folder, benchmark, and modern CLI routes retain their existing
   submission behavior because they share `submit_jobs()`.

Repository gates:

```bash
python3 -m pytest tests/queue tests/grid tests/run -q
python3 -m ruff check src tests
python3 -m ruff format --check src tests
python3 -m mypy
python3 -m pytest --cov=fluka --cov-report=term-missing
python3 -m build
```

## Non-Goals

- No manifest schema migration or deduplication policy.
- No concurrent manifest writer support.
- No scheduler cancellation or interrupt handling.
- No status-state redesign.
- No changes to collection or analysis behavior.
- No new dependency.
