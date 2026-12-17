from pathlib import Path

import pytest

from fluka.cli import grid, submit
from fluka.cli._common import load_sim, resolve
from fluka.grid.run import GridSubmissionBatchError, GridSubmissionFailure
from fluka.queue.service import (
    SubmissionBatchError,
    SubmissionFailure,
    SubmissionSummary,
)


def test_common_reexports_resolve_merges_general_into_tool(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("general:\n  backend: ts\nanalysis:\n  units: [21]\n")
    cfg = resolve(p, "analysis")
    assert cfg["backend"] == "ts"  # from general
    assert cfg["units"] == [21]  # from tool section


def test_common_reexports_resolve_tool_overrides_general(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("general:\n  backend: ts\nsubmit:\n  backend: slurm\n")
    cfg = resolve(p, "submit")
    assert cfg["backend"] == "slurm"


def test_common_reexports_load_sim_returns_raw_sections(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("general:\n  backend: ts\nanalysis:\n  units: [21]\n")
    data = load_sim(p)
    assert data["analysis"]["units"] == [21]


def test_common_reexports_load_sim_requires_general(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("analysis: {units: [21]}\n")
    with pytest.raises(Exception):
        load_sim(p)


def test_submit_grid_does_not_submit_base_input_after_grid(monkeypatch):
    """Grid runner already submits each generated input; base submit would duplicate work."""
    calls = []
    monkeypatch.setattr("sys.argv", ["fluka-submit", "--grid", "sim.yaml"])
    monkeypatch.setattr("fluka.cli.grid.run_sim", lambda path: calls.append(("grid", path)))
    monkeypatch.setattr(submit, "run_sim", lambda path: calls.append(("submit", path)))
    submit.main()
    assert calls == [("grid", Path("sim.yaml"))]


def test_grid_main_reports_all_submission_failures_and_exits_one(monkeypatch, capsys):
    error = GridSubmissionBatchError(
        (
            GridSubmissionFailure("beame0.05", 2, "run_0002", RuntimeError("queue down")),
            GridSubmissionFailure("beame0.1", 1, "run_0001", FileNotFoundError("sbatch missing")),
        )
    )
    monkeypatch.setattr(
        grid,
        "run_sim",
        lambda path: (_ for _ in ()).throw(error),
    )
    monkeypatch.setattr("sys.argv", ["fluka-grid", "sim.yaml"])

    with pytest.raises(SystemExit) as exc:
        grid.main()

    assert exc.value.code == 1
    stderr = capsys.readouterr().err
    assert "beame0.05/run_0002: queue down" in stderr
    assert "beame0.1/run_0001: sbatch missing" in stderr


def test_collect_sim_raises_on_nonzero_result(monkeypatch):
    monkeypatch.setattr(submit, "resolve", lambda path, tool: {"output": "/runs"})
    monkeypatch.setattr("fluka.queue.collect_results.main", lambda path, **kwargs: 1)

    with pytest.raises(submit.CollectionError, match="collection failed"):
        submit.collect_sim(Path("sim.yaml"))


def test_submit_main_configures_logging_and_reports_batch_details(monkeypatch, caplog):
    configured = []
    summary = SubmissionSummary(
        results=((1, "job 101"),),
        failures=(SubmissionFailure(2, RuntimeError("queue down")),),
    )
    monkeypatch.setattr(submit, "configure_logging", lambda: configured.append(True), raising=False)
    monkeypatch.setattr(
        submit,
        "run_sim",
        lambda path: (_ for _ in ()).throw(SubmissionBatchError(summary)),
    )
    monkeypatch.setattr("sys.argv", ["fluka-submit", "sim.yaml"])

    with caplog.at_level("INFO"), pytest.raises(SystemExit) as exc:
        submit.main()

    assert exc.value.code == 1
    assert configured == [True]
    assert "Job 1: job 101" in caplog.text
    assert "Job 2 fallito: queue down" in caplog.text
