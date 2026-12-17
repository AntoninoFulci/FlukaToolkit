import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from fluka.queue import service as queue_service
from fluka.queue.backends.base import JobInfo
from fluka.queue.core.config import SubmissionConfig
from fluka.queue.service import (
    PreparedJob,
    SubmissionBatchError,
    submit_jobs,
    submit_prepared,
)
from fluka.run.manifest import load_manifest, manifest_path_for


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


def test_manifest_write_failure_keeps_success_and_does_not_resubmit(tmp_path, monkeypatch):
    output = tmp_path / "write-failure"
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=2)
    backend = RecordingBackend()
    real_record_job = queue_service.record_job
    calls = 0

    def fail_once(path, job):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("disk full")
        real_record_job(path, job)

    monkeypatch.setattr(queue_service, "record_job", fail_once)

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, _prepared(output, (1, 2)), backend)

    assert backend.attempted == [1, 2]
    assert exc.value.summary.results == (
        (1, "Submitted batch job 4201"),
        (2, "Submitted batch job 4202"),
    )
    assert [failure.iteration for failure in exc.value.failures] == [1]
    assert "manifest recording failed" in str(exc.value.failures[0].error)
    assert [(job.run_idx, job.job_id) for job in load_manifest(manifest_path_for(output))] == [
        (2, "4202")
    ]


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


@pytest.mark.parametrize("stored", [[], {"jobs": None}, {"jobs": [{}]}])
def test_malformed_manifest_structure_keeps_successes_and_continues(tmp_path, stored):
    output = tmp_path / "malformed-structure"
    output.mkdir()
    manifest_path_for(output).write_text(json.dumps(stored))
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=2)
    backend = RecordingBackend()

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, _prepared(output, (1, 2)), backend)

    assert backend.attempted == [1, 2]
    assert exc.value.summary.results == (
        (1, "Submitted batch job 4201"),
        (2, "Submitted batch job 4202"),
    )
    assert [failure.iteration for failure in exc.value.failures] == [1, 2]
    assert all("manifest recording failed" in str(f.error) for f in exc.value.failures)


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


def test_submit_jobs_validates_before_prepare(monkeypatch):
    backend = Mock()
    backend.validate.side_effect = ValueError("slurm: invalid nodes=True")
    prepare = Mock()
    monkeypatch.setattr("fluka.queue.service.prepare_jobs", prepare)
    config = SubmissionConfig(backend="slurm", input="sim.inp", njobs=1, nodes=True)

    with pytest.raises(ValueError, match="nodes"):
        submit_jobs(config, "/fluka", {"slurm": backend})

    backend.validate.assert_called_once_with(config)
    prepare.assert_not_called()


def test_submit_prepared_attempts_all_jobs_then_raises(tmp_path):
    class FakeBackend:
        def __init__(self):
            self.calls = 0

        def generate_script(self, job_info, job_dir, config):
            return str(Path(job_dir) / "job.sh")

        def submit(self, script_path, job_info, config):
            self.calls += 1
            if job_info.iteration == 2:
                raise RuntimeError("queue down")
            return f"job {job_info.iteration}"

        def manifest_extra(self, job_info, job_dir, config):
            return {}

    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=3, dry_run=True)
    prepared = [
        PreparedJob(
            i,
            tmp_path / f"job_{i:04d}",
            JobInfo("sim.inp", i, "/fluka", None),
        )
        for i in (1, 2, 3)
    ]
    backend = FakeBackend()

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, prepared, backend)

    assert backend.calls == 3
    assert [failure.iteration for failure in exc.value.failures] == [2]


def test_submit_prepared_aggregates_oserror_and_attempts_later_jobs(tmp_path):
    class MissingSchedulerBackend:
        def __init__(self):
            self.attempted = []

        def generate_script(self, job_info, job_dir, config):
            return str(Path(job_dir) / "job.sh")

        def submit(self, script_path, job_info, config):
            self.attempted.append(job_info.iteration)
            if job_info.iteration == 2:
                raise FileNotFoundError("scheduler command missing")
            return f"job {job_info.iteration}"

        def manifest_extra(self, job_info, job_dir, config):
            return {}

    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=3)
    prepared = [
        PreparedJob(i, tmp_path / f"job_{i:04d}", JobInfo("sim.inp", i, "/fluka", None))
        for i in (1, 2, 3)
    ]
    backend = MissingSchedulerBackend()

    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, prepared, backend)

    assert backend.attempted == [1, 2, 3]
    assert [failure.iteration for failure in exc.value.failures] == [2]
    assert exc.value.summary.results == ((1, "job 1"), (3, "job 3"))


@pytest.mark.parametrize("text", ["START 1.\n", "RANDOMIZ 1. 2.\n", "RANDOMIZ 1. 2.\nSTART\n"])
def test_bad_input_rejected_before_output_created(tmp_path, text):
    src = tmp_path / "bad.inp"
    src.write_text(text)
    output = tmp_path / "out"
    config = SubmissionConfig(
        backend="ts", input=str(src), output_dir=str(output), njobs=1, nprim=1000000000
    )
    with pytest.raises(ValueError):
        queue_service.prepare_jobs(config, "/bin")
    assert not output.exists()


def test_empty_scheduler_reply_is_reported_without_repeating_submissions(tmp_path):
    class EmptyReplyBackend(RecordingBackend):
        def submit(self, script_path, job_info, config):
            self.attempted.append(job_info.iteration)
            return "" if job_info.iteration == 1 else "12"

    backend = EmptyReplyBackend()
    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=2)
    with pytest.raises(SubmissionBatchError) as exc:
        submit_prepared(config, _prepared(tmp_path, (1, 2)), backend)
    assert backend.attempted == [1, 2]
    assert [f.iteration for f in exc.value.failures] == [1]
    assert [j.job_id for j in load_manifest(manifest_path_for(tmp_path))] == ["12"]
