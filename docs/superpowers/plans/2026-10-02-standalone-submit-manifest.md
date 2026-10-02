# Standalone Submission Manifest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record successful jobs from every standalone submission path in the existing manifest so `fluka-status` can monitor them.

**Architecture:** Queue backends own their status metadata through one `manifest_extra()` contract. The standalone submission service records each scheduler success immediately beside the actual output directory, while the grid adapter delegates its existing metadata helper to the same backend contract.

**Tech Stack:** Python 3.10+, stdlib `dataclasses`, `datetime`, `pathlib`, existing queue backends and manifest module, pytest, Ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-10-02-standalone-submit-manifest-design.md`

## Global Constraints

- Cover modern `fluka-submit sim.yaml`, legacy YAML, direct backend flags, folder mode, and benchmark mode through their shared `submit_jobs()` service.
- Preserve the existing manifest JSON schema and `SubmissionSummary.results: tuple[tuple[int, str], ...]`.
- Record only successful, non-dry-run scheduler submissions.
- Record each success before attempting the next prepared job.
- Preserve successful scheduler results when another submission or manifest write fails.
- Never retry scheduler submission after a manifest-write failure.
- Convert only manifest I/O and malformed-existing-manifest failures into batch failures; do not swallow programming errors.
- Keep grid identity and recording in `fluka.grid.run`; share only backend metadata ownership.
- Keep manifest writes sequential; add no locking, migration, deduplication, dependency, cancellation, status redesign, collection change, or analysis change.
- Do not push, publish, or open a pull request without separate user authorization.

## Review Focus

- Filesystem setup selects a suffixed output directory instead of the configured name: write manifest beside `PreparedJob.job_dir.parent`, covered in Task 3.
- Existing manifest contains malformed JSON after scheduler success: preserve result, report one manifest batch failure, and do not resubmit, covered in Task 3.
- Task Spooler stores an absolute generated input path: manifest stores only its filename, covered in Task 3.
- Scheduler output does not match a known ID pattern: preserve current `parse_job_id()` fallback text, covered in Task 3.
- Backend metadata code raises an unexpected programming error: propagate it instead of converting it into a submission failure, covered in Task 3.

---

### Task 1: Move manifest metadata ownership into queue backends

**Files:**
- Modify: `src/fluka/queue/backends/base.py`
- Modify: `src/fluka/queue/backends/slurm.py`
- Modify: `src/fluka/queue/backends/lsf.py`
- Modify: `src/fluka/queue/backends/htcondor.py`
- Modify: `tests/queue/backends/test_base.py`
- Modify: `tests/queue/backends/test_slurm.py`
- Modify: `tests/queue/backends/test_lsf.py`
- Modify: `tests/queue/backends/test_htcondor.py`

**Interfaces:**
- Consumes: existing `JobInfo`, `SubmissionConfig`, backend status metadata currently assembled by `queue_adapter.manifest_extra()`.
- Produces: `QueueBackend.manifest_extra(job_info: JobInfo, job_dir: str | Path, args: SubmissionConfig) -> dict[str, object]`, inherited as `{}` by Task Spooler and overridden by Slurm, LSF, and HTCondor.

- [ ] **Step 1: Add failing base and backend metadata tests**

Append to `tests/queue/backends/test_base.py`:

```python
def test_manifest_extra_defaults_to_empty_mapping(tmp_path):
    backend = ConcreteBackend()
    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=1)
    info = JobInfo("sim_0001.inp", 1, "/fluka", None)

    assert backend.manifest_extra(info, tmp_path, config) == {}
```

Append to `tests/queue/backends/test_slurm.py` and import `getpass`:

```python
def test_manifest_extra_describes_slurm_sentinel(tmp_path):
    info = JobInfo("nested/sim_0001.inp", 1, "/fluka", None)

    assert BACKEND.manifest_extra(info, tmp_path, make_args(farm_out="/shared/farm")) == {
        "farm_out": "/shared/farm",
        "user": getpass.getuser(),
        "job_name": "sim_0001.inp",
    }
```

Append to `tests/queue/backends/test_lsf.py`:

```python
def test_manifest_extra_records_lsf_job_directory(tmp_path):
    info = JobInfo("sim_0001.inp", 1, "/fluka", None)

    assert BACKEND.manifest_extra(info, tmp_path, make_args()) == {
        "job_dir": str(tmp_path)
    }
```

Append to `tests/queue/backends/test_htcondor.py`:

```python
def test_manifest_extra_uses_effective_condor_patterns(tmp_path):
    info = JobInfo("sim_0001.inp", 1, "/fluka", None)
    config = make_args(
        stdout="logs/custom.out",
        stderr="logs/custom.err",
        log="logs/custom.log",
    )

    assert BACKEND.manifest_extra(info, tmp_path, config) == {
        "output": "logs/custom.out",
        "error": "logs/custom.err",
        "log": "logs/custom.log",
    }
```

- [ ] **Step 2: Run metadata tests and verify RED**

Run:

```bash
python3 -m pytest \
  tests/queue/backends/test_base.py::test_manifest_extra_defaults_to_empty_mapping \
  tests/queue/backends/test_slurm.py::test_manifest_extra_describes_slurm_sentinel \
  tests/queue/backends/test_lsf.py::test_manifest_extra_records_lsf_job_directory \
  tests/queue/backends/test_htcondor.py::test_manifest_extra_uses_effective_condor_patterns -q
```

Expected: four failures because `manifest_extra` does not exist.

- [ ] **Step 3: Add backend metadata contract**

In `src/fluka/queue/backends/base.py`, add before `job_state()`:

```python
def manifest_extra(
    self,
    job_info: JobInfo,
    job_dir: str | _Path,
    args: "SubmissionConfig",
) -> dict[str, object]:
    return {}
```

In `src/fluka/queue/backends/slurm.py`, import `getpass` and add:

```python
def manifest_extra(
    self, job_info: JobInfo, job_dir: str | Path, args: "SubmissionConfig"
) -> dict[str, object]:
    return {
        "farm_out": args.farm_out,
        "user": getpass.getuser(),
        "job_name": Path(job_info.input_file).name,
    }
```

In `src/fluka/queue/backends/lsf.py`, add:

```python
def manifest_extra(
    self, job_info: JobInfo, job_dir: str | Path, args: "SubmissionConfig"
) -> dict[str, object]:
    return {"job_dir": str(job_dir)}
```

In `src/fluka/queue/backends/htcondor.py`, add:

```python
def manifest_extra(
    self, job_info: JobInfo, job_dir: str | Path, args: "SubmissionConfig"
) -> dict[str, object]:
    return {
        "output": args.stdout,
        "error": args.stderr,
        "log": args.log,
    }
```

- [ ] **Step 4: Run backend suites and verify GREEN**

Run:

```bash
python3 -m pytest tests/queue/backends -q
```

Expected: all backend tests pass.

- [ ] **Step 5: Commit backend metadata ownership**

```bash
git add src/fluka/queue/backends tests/queue/backends
git commit -m "refactor(queue): own manifest metadata in backends"
```

---

### Task 2: Delegate grid metadata through backend contract

**Files:**
- Modify: `src/fluka/grid/backends/queue_adapter.py`
- Modify: `tests/grid/test_queue_adapter.py`
- Test: `tests/grid/test_farm_out_extra.py`
- Test: `tests/grid/test_submit_records_manifest.py`

**Interfaces:**
- Consumes: `QueueBackend.manifest_extra()` from Task 1 and existing `_build_submission_config()`.
- Produces: existing `queue_adapter.manifest_extra(backend_name, config, run_dir, input_file) -> dict[str, object]` signature with backend delegation and no backend-specific dictionaries.

- [ ] **Step 1: Add failing delegation test**

Append to `tests/grid/test_queue_adapter.py`:

```python
def test_manifest_extra_delegates_to_selected_backend(tmp_path, monkeypatch):
    observed = {}

    def metadata(self, job_info, job_dir, submission):
        observed.update(
            input_file=job_info.input_file,
            job_dir=job_dir,
            stdout=submission.stdout,
        )
        return {"delegated": True}

    monkeypatch.setattr(queue_adapter.BACKEND_TYPES["condor"], "manifest_extra", metadata)
    cfg = _config("condor")
    cfg.execution.stdout = "logs/custom.out"

    extra = queue_adapter.manifest_extra("condor", cfg, tmp_path, "simulation.inp")

    assert extra == {"delegated": True}
    assert observed == {
        "input_file": "simulation.inp",
        "job_dir": tmp_path,
        "stdout": "logs/custom.out",
    }
```

- [ ] **Step 2: Run delegation test and verify RED**

Run:

```bash
python3 -m pytest tests/grid/test_queue_adapter.py::test_manifest_extra_delegates_to_selected_backend -q
```

Expected: FAIL because current helper returns its hardcoded Condor mapping without invoking the patched backend method.

- [ ] **Step 3: Replace grid metadata branches with delegation**

Remove the now-unused `getpass` import from
`src/fluka/grid/backends/queue_adapter.py`, then replace
`queue_adapter.manifest_extra()` with:

```python
def manifest_extra(backend_name: str, config, run_dir, input_file) -> dict[str, object]:
    """Build backend status metadata stored in the run manifest."""
    if backend_name not in BACKEND_TYPES:
        raise ValueError(f"Unknown backend: {backend_name!r}")
    submission = _build_submission_config(backend_name, config, dry_run=False)
    info = JobInfo(
        input_file=str(input_file),
        iteration=0,
        fluka_path="",
        custom_exe=config.fluka.custom_executable,
        use_dpm=bool(getattr(config.fluka, "use_dpm", False)),
    )
    return BACKEND_TYPES[backend_name]().manifest_extra(info, run_dir, submission)
```

The synthetic iteration and empty FLUKA path are intentionally unused metadata-only
fields; backend implementations consume input filename, job directory, and typed
submission values only.

- [ ] **Step 4: Run grid metadata and manifest regression tests**

Run:

```bash
python3 -m pytest \
  tests/grid/test_queue_adapter.py \
  tests/grid/test_farm_out_extra.py \
  tests/grid/test_submit_records_manifest.py -q
```

Expected: all tests pass, including existing Slurm, LSF, Condor, TS, dry-run, and partial-failure manifest behavior.

- [ ] **Step 5: Commit grid delegation**

```bash
git add src/fluka/grid/backends/queue_adapter.py tests/grid
git commit -m "refactor(grid): delegate manifest metadata"
```

---

### Task 3: Record standalone successes in submission service

**Files:**
- Modify: `src/fluka/queue/service.py`
- Modify: `tests/queue/test_service.py`

**Interfaces:**
- Consumes: backend `manifest_extra()`, `Job`, `manifest_path_for()`, `parse_job_id()`, and `record_job()`.
- Produces: internal `ManifestRecordError(RuntimeError)` and `_record_success(config: SubmissionConfig, job: PreparedJob, backend: QueueBackend, result: str) -> None`; preserves public `SubmissionSummary` and `SubmissionBatchError` shapes.

- [ ] **Step 1: Add reusable recording backend and success test**

Add imports to `tests/queue/test_service.py`:

```python
from fluka.run.manifest import load_manifest, manifest_path_for
```

Add this test backend and test:

```python
class RecordingBackend:
    def __init__(self, failures=()):
        self.failures = set(failures)
        self.attempted = []

    def generate_script(self, job_info, job_dir, config):
        return str(Path(job_dir) / "job.sh")

    def submit(self, script_path, job_info, config):
        self.attempted.append(job_info.iteration)
        if job_info.iteration in self.failures:
            raise RuntimeError("queue down")
        return f"Submitted batch job {4200 + job_info.iteration}"

    def manifest_extra(self, job_info, job_dir, config):
        return {"job_dir": str(job_dir)}


def _prepared(output_dir, iterations=(1,)):
    jobs = []
    for iteration in iterations:
        job_dir = output_dir / f"job_{iteration:04d}"
        job_dir.mkdir(parents=True)
        jobs.append(
            PreparedJob(
                iteration,
                job_dir,
                JobInfo(str(job_dir / f"sim_{iteration:04d}.inp"), iteration, "/fluka", None),
            )
        )
    return jobs


def test_submit_prepared_records_success_beside_actual_output(tmp_path):
    requested = tmp_path / "requested"
    actual = tmp_path / "requested_1"
    config = SubmissionConfig(
        backend="slurm", input="nested/sim.inp", njobs=1, output_dir=str(requested)
    )

    summary = submit_prepared(config, _prepared(actual), RecordingBackend())

    assert summary.results == ((1, "Submitted batch job 4201"),)
    jobs = load_manifest(manifest_path_for(actual))
    assert len(jobs) == 1
    assert jobs[0].combo == "sim"
    assert jobs[0].run_idx == 1
    assert jobs[0].run_name == "job_0001"
    assert jobs[0].run_dir == str(actual / "job_0001")
    assert jobs[0].backend == "slurm"
    assert jobs[0].job_id == "4201"
    assert jobs[0].input_file == "sim_0001.inp"
    assert jobs[0].submitted_at.endswith("+00:00")
    assert jobs[0].extra == {"job_dir": str(actual / "job_0001")}
    assert not manifest_path_for(requested).exists()
```

- [ ] **Step 2: Run standalone success test and verify RED**

Run:

```bash
python3 -m pytest tests/queue/test_service.py::test_submit_prepared_records_success_beside_actual_output -q
```

Expected: FAIL because `submit_prepared()` does not create a manifest.

- [ ] **Step 3: Add minimal standalone recording implementation**

Add imports to `src/fluka/queue/service.py`:

```python
from datetime import datetime, timezone

from fluka.run.manifest import Job, manifest_path_for, parse_job_id, record_job
```

Add after `SubmissionBatchError`:

```python
class ManifestRecordError(RuntimeError):
    pass


def _record_success(
    config: SubmissionConfig,
    job: PreparedJob,
    backend: QueueBackend,
    result: str,
) -> None:
    extra = backend.manifest_extra(job.job_info, job.job_dir, config)
    manifest_job = Job(
        combo=Path(config.input).stem,
        run_idx=job.iteration,
        run_name=job.job_dir.name,
        run_dir=str(job.job_dir),
        backend=config.backend,
        job_id=parse_job_id(config.backend, result),
        input_file=Path(job.job_info.input_file).name,
        submitted_at=datetime.now(timezone.utc).isoformat(),
        extra=extra,
    )
    try:
        record_job(manifest_path_for(job.job_dir.parent), manifest_job)
    except (OSError, ValueError) as error:
        raise ManifestRecordError(
            f"job {job.iteration}: submitted but manifest recording failed: {error}"
        ) from error
```

Extend the success branch in `submit_prepared()`:

```python
else:
    results.append((job.iteration, result))
    if not config.dry_run:
        try:
            _record_success(config, job, backend, result)
        except ManifestRecordError as error:
            failures.append(SubmissionFailure(job.iteration, error))
```

- [ ] **Step 4: Run success test and verify GREEN**

Run:

```bash
python3 -m pytest tests/queue/test_service.py::test_submit_prepared_records_success_beside_actual_output -q
```

Expected: PASS.

- [ ] **Step 5: Add dry-run, partial scheduler failure, and raw-ID tests**

Append:

```python
def test_submit_prepared_dry_run_never_records_manifest(tmp_path):
    class DryRunBackend(RecordingBackend):
        def manifest_extra(self, job_info, job_dir, config):
            raise AssertionError("dry run must not build manifest metadata")

    output = tmp_path / "dry"
    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=1, dry_run=True)

    submit_prepared(config, _prepared(output), DryRunBackend())

    assert not manifest_path_for(output).exists()


def test_submit_prepared_records_only_scheduler_successes(tmp_path):
    output = tmp_path / "partial"
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=3)
    backend = RecordingBackend(failures={2})

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, _prepared(output, (1, 2, 3)), backend)

    assert backend.attempted == [1, 2, 3]
    assert exc.value.summary.results == (
        (1, "Submitted batch job 4201"),
        (3, "Submitted batch job 4203"),
    )
    assert [(job.run_idx, job.job_id) for job in load_manifest(manifest_path_for(output))] == [
        (1, "4201"),
        (3, "4203"),
    ]


def test_submit_prepared_preserves_unparsed_scheduler_output(tmp_path):
    class RawBackend(RecordingBackend):
        def submit(self, script_path, job_info, config):
            return "scheduler accepted opaque-id"

    output = tmp_path / "raw"
    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=1)

    submit_prepared(config, _prepared(output), RawBackend())

    assert load_manifest(manifest_path_for(output))[0].job_id == "scheduler accepted opaque-id"
```

Also add `manifest_extra()` returning `{}` to existing local fake backend classes in
`test_submit_prepared_attempts_all_jobs_then_raises` and
`test_submit_prepared_aggregates_oserror_and_attempts_later_jobs`, because every real
backend now implements that contract.

- [ ] **Step 6: Run behavior tests and verify GREEN**

Run:

```bash
python3 -m pytest \
  tests/queue/test_service.py::test_submit_prepared_dry_run_never_records_manifest \
  tests/queue/test_service.py::test_submit_prepared_records_only_scheduler_successes \
  tests/queue/test_service.py::test_submit_prepared_preserves_unparsed_scheduler_output -q
```

Expected: all tests pass.

- [ ] **Step 7: Add manifest failure and programming-error tests**

Append:

```python
def test_manifest_write_failure_keeps_success_and_does_not_resubmit(tmp_path, monkeypatch):
    output = tmp_path / "write-failure"
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=2)
    backend = RecordingBackend()
    calls = 0

    def fail_once(path, job):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("disk full")

    monkeypatch.setattr("fluka.queue.service.record_job", fail_once)

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, _prepared(output, (1, 2)), backend)

    assert backend.attempted == [1, 2]
    assert exc.value.summary.results == (
        (1, "Submitted batch job 4201"),
        (2, "Submitted batch job 4202"),
    )
    assert [failure.iteration for failure in exc.value.failures] == [1]
    assert "manifest recording failed" in str(exc.value.failures[0].error)


def test_malformed_manifest_becomes_batch_failure_after_scheduler_success(tmp_path):
    output = tmp_path / "malformed"
    output.mkdir()
    manifest_path_for(output).write_text("{")
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=1)
    backend = RecordingBackend()

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, _prepared(output), backend)

    assert backend.attempted == [1]
    assert exc.value.summary.results == ((1, "Submitted batch job 4201"),)
    assert [failure.iteration for failure in exc.value.failures] == [1]


def test_unexpected_manifest_metadata_error_is_not_swallowed(tmp_path):
    class BrokenMetadataBackend(RecordingBackend):
        def manifest_extra(self, job_info, job_dir, config):
            raise AssertionError("metadata bug")

    output = tmp_path / "broken"
    backend = BrokenMetadataBackend()
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=1)

    with pytest.raises(AssertionError, match="metadata bug"):
        submit_prepared(config, _prepared(output), backend)

    assert backend.attempted == [1]
```

- [ ] **Step 8: Run full service and standalone CLI suites**

Run:

```bash
python3 -m pytest tests/queue/test_service.py tests/queue/test_launch_jobs.py tests/run/test_cli_dispatch.py -q
```

Expected: all tests pass. Existing direct, YAML, folder, benchmark, and modern CLI
routing remains green while service tests prove shared recording behavior.

- [ ] **Step 9: Commit standalone recording**

```bash
git add src/fluka/queue/service.py tests/queue/test_service.py
git commit -m "feat(queue): record standalone job manifests"
```

---

### Task 4: Document coverage and run release gates

**Files:**
- Modify: `wiki/fluka-status.md`

**Interfaces:**
- Consumes: finished standalone recording behavior from Tasks 1–3.
- Produces: user-facing statement that every submission path is monitorable and dry-run/failed submissions create no phantom entries.

- [ ] **Step 1: Replace grid-only v1 limitation**

Replace the `## v1 limitation: manifest recording is grid-path only` section with:

```markdown
## Submission coverage

Manifest recording covers grid submissions and every standalone submission mode:
`fluka-submit sim.yaml`, legacy YAML, direct backend flags, folder mode, and benchmark
mode. Each successful scheduler submission is recorded immediately, so successful
jobs remain visible even when another job in the same batch fails.

Dry runs and failed scheduler submissions do not create manifest entries. If a
scheduler accepts a job but its manifest entry cannot be written, submission exits
non-zero and reports the recording failure without submitting that job again.
```

- [ ] **Step 2: Run focused queue/grid/status suites**

Run:

```bash
python3 -m pytest tests/queue tests/grid tests/run -q
```

Expected: all focused tests pass.

- [ ] **Step 3: Run lint, formatting, and types**

Run:

```bash
python3 -m ruff check src tests
python3 -m ruff format --check src tests
python3 -m mypy
```

Expected: all commands exit 0; mypy reports no issues in its configured source files.

- [ ] **Step 4: Run full coverage suite**

Run:

```bash
python3 -m pytest --cov=fluka --cov-report=term-missing
```

Expected: all tests pass and total coverage remains at least 90%.

- [ ] **Step 5: Build distributions**

Run:

```bash
python3 -m build
```

Expected: sdist and wheel build successfully. If isolated dependency installation is
blocked by sandbox DNS, rerun the identical command with approved network access.

- [ ] **Step 6: Commit documentation**

```bash
git add wiki/fluka-status.md
git commit -m "docs: document standalone status coverage"
```

- [ ] **Step 7: Verify final branch state**

Run:

```bash
git status --short --branch
git log --oneline -6
```

Expected: clean worktree with backend metadata, grid delegation, standalone recording,
and documentation commits above the approved design commit.

## Plan Self-Review

- Spec coverage: backend ownership → Task 1; shared grid metadata → Task 2; standalone
  success/error recording → Task 3; submission-path documentation and repository gates
  → Task 4.
- Type consistency: every backend method uses
  `manifest_extra(JobInfo, str | Path, SubmissionConfig) -> dict[str, object]`; grid and
  service consume that exact contract.
- Compatibility: `SubmissionSummary.results`, manifest JSON, status parsing, and grid
  identity remain unchanged.
- Review Focus: actual output path, malformed manifest, absolute input normalization,
  raw scheduler ID fallback, and unexpected metadata errors each have a named Task 3
  regression test.
- Scope: no cancellation, concurrency, schema migration, deduplication, collection,
  analysis, or dependency work enters implementation.
