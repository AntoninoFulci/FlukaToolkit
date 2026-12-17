import subprocess
from pathlib import Path

import pytest

from fluka.queue.backends import ts
from fluka.queue.backends.base import JobInfo
from fluka.queue.backends.ts import TSBackend
from fluka.queue.core.config import SubmissionConfig
from fluka.run import status as S
from fluka.run.manifest import Job


def _job(run_dir):
    return Job(
        combo="c1",
        run_idx=1,
        run_name="run_0001",
        run_dir=str(run_dir),
        backend="ts",
        job_id="5",
        input_file="s.inp",
        submitted_at="t",
        extra={},
    )


def test_sentinel_path(tmp_path):
    b = TSBackend()
    assert Path(b._sentinel_path(_job(tmp_path))) == Path(tmp_path) / ".fluka_status"


@pytest.mark.parametrize(
    ("message", "state"),
    [("running", S.RUNNING), ("queued", S.PENDING), ("allocating", S.PENDING), ("finished", None)],
)
@pytest.mark.parametrize("command", ["ts", "tsp"])
def test_submission_status_and_slots_use_same_command(monkeypatch, command, message, state):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=message + "\n", stderr="")

    monkeypatch.setattr("shutil.which", lambda tool: tool if tool == command else None)
    monkeypatch.setattr(subprocess, "run", fake_run)
    backend = TSBackend()
    assert backend._queue_state(_job("/x")) == state
    ts.set_ts_slots(2)
    backend.submit(None, JobInfo("s.inp", 1, "/fluka", None), SubmissionConfig("ts", "s.inp", 1))
    assert calls[:2] == [[command, "-s", "5"], [command, "-S", "2"]]
    assert calls[2][0] == command


def test_set_slots_reports_scheduler_error(monkeypatch):
    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no slots")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="no slots"):
        ts.set_ts_slots(2)


def test_queue_state_accepts_status_on_stderr(monkeypatch):
    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="queued\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert TSBackend()._queue_state(_job("/x")) == S.PENDING


def test_queue_state_absent(monkeypatch):
    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unknown jobid")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert TSBackend()._queue_state(_job("/x")) is None


def test_submit_wraps_sentinel(monkeypatch):
    captured = {}

    def fake_run(cmd, **kw):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="9", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    ji = JobInfo(input_file="s.inp", iteration=1, fluka_path="/f", custom_exe=None)
    config = SubmissionConfig(backend="ts", input="s.inp", njobs=1)
    TSBackend().submit(None, ji, config)
    joined = " ".join(captured["cmd"])
    assert "FLUKA_STATUS rc=$rc" in joined and ".fluka_status" in joined
