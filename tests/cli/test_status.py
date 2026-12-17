import json
from pathlib import Path

import pytest

import fluka.cli.status as C
from fluka.run import status as S
from fluka.run.manifest import Job, manifest_path_for, record_job


@pytest.fixture(autouse=True)
def offline_scheduler(monkeypatch):
    monkeypatch.setattr("fluka.queue.backends.ts.TSBackend._queue_state", lambda self, job: None)


def _write_manifest(out_dir, backend="ts"):
    record_job(
        manifest_path_for(out_dir),
        Job(
            combo="c1",
            run_idx=1,
            run_name="run_0001",
            run_dir=str(out_dir / "c1" / "run_0001"),
            backend=backend,
            job_id="1",
            input_file="s.inp",
            submitted_at="t",
            extra={},
        ),
    )


def _sim_yaml(tmp_path, out_dir):
    p = tmp_path / "sim.yaml"
    p.write_text(
        "general:\n"
        "  input: example.inp\n"
        "  backend: ts\n"
        f"  output: {out_dir}\n"
        "  primaries: 1000\n"
        "grid:\n"
        "  parameters: { beame: [0.1] }\n"
        "  runs_per_combo: 2\n"
    )
    return p


def test_output_dir_helper(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("general:\n  output: /out\n")
    assert C._output_dir(p) == Path("/out")


def test_output_dir_relative_resolves_to_config_dir(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("general:\n  output: results/\n")
    assert C._output_dir(p) == tmp_path / "results"


def test_output_dir_missing_raises(tmp_path):
    p = tmp_path / "sim.yaml"
    p.write_text("general: {}\n")
    with pytest.raises(ValueError, match="output"):
        C._output_dir(p)


def test_build_status_reports_done(tmp_path):
    out = tmp_path / "results"
    (out / "c1" / "run_0001").mkdir(parents=True)
    (out / "c1" / "run_0001" / ".fluka_status").write_text("FLUKA_STATUS rc=0")
    _write_manifest(out)
    sim = _sim_yaml(tmp_path, out)
    statuses = C.build_status(sim)
    assert len(statuses) == 1 and statuses[0].state == S.DONE


def test_render_table_contains_states(tmp_path):
    out = tmp_path / "results"
    (out / "c1" / "run_0001").mkdir(parents=True)
    (out / "c1" / "run_0001" / ".fluka_status").write_text("FLUKA_STATUS rc=0")
    _write_manifest(out)
    sim = _sim_yaml(tmp_path, out)
    txt = C.render_table(C.build_status(sim))
    assert "DONE" in txt and "run_0001" in txt


def test_missing_manifest_errors(tmp_path):
    out = tmp_path / "results"
    out.mkdir()
    sim = _sim_yaml(tmp_path, out)
    with pytest.raises(SystemExit):
        C.main([str(sim)])


def test_collect_refuses_on_fail(tmp_path, monkeypatch):
    out = tmp_path / "results"
    (out / "c1" / "run_0001").mkdir(parents=True)
    (out / "c1" / "run_0001" / ".fluka_status").write_text("FLUKA_STATUS rc=1")
    _write_manifest(out)
    sim = _sim_yaml(tmp_path, out)
    called = {"analyze": False}
    monkeypatch.setattr(C, "analyze_phase", lambda p: called.__setitem__("analyze", True))
    with pytest.raises(SystemExit):
        C.main([str(sim), "--collect"])
    assert called["analyze"] is False


def test_collect_runs_when_all_done(tmp_path, monkeypatch):
    out = tmp_path / "results"
    (out / "c1" / "run_0001").mkdir(parents=True)
    (out / "c1" / "run_0001" / ".fluka_status").write_text("FLUKA_STATUS rc=0")
    _write_manifest(out)
    sim = _sim_yaml(tmp_path, out)
    called = {"analyze": False}
    monkeypatch.setattr(C, "analyze_phase", lambda p: called.__setitem__("analyze", True))
    C.main([str(sim), "--collect"])
    assert called["analyze"] is True


def test_json_output(tmp_path, capsys):
    out = tmp_path / "results"
    (out / "c1" / "run_0001").mkdir(parents=True)
    (out / "c1" / "run_0001" / ".fluka_status").write_text("FLUKA_STATUS rc=0")
    _write_manifest(out)
    sim = _sim_yaml(tmp_path, out)
    C.main([str(sim), "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data[0]["state"] == "DONE"


def test_status_supports_actual_output_directory_after_collision(tmp_path):
    actual = tmp_path / "out_1"
    _write_manifest(actual)
    assert C.build_status(actual)[0].job.run_dir.startswith(str(actual))


def test_collect_polls_only_once_per_iteration(tmp_path, monkeypatch):
    out = tmp_path / "results"
    _write_manifest(out)
    sim = _sim_yaml(tmp_path, out)
    states = iter([S.RUNNING, S.DONE])
    analyses = []
    monkeypatch.setattr(
        "fluka.queue.backends.ts.TSBackend.job_state", lambda *_: (next(states), "")
    )
    monkeypatch.setattr(C, "analyze_phase", analyses.append)
    monkeypatch.setattr(C.time, "sleep", lambda _: None)
    C.main([str(sim), "--watch", "1", "--collect"])
    assert analyses == [sim]


@pytest.mark.parametrize("seconds", ["0", "-1"])
def test_watch_requires_positive_interval(tmp_path, seconds):
    with pytest.raises(SystemExit) as exc:
        C.main([str(tmp_path / "sim.yaml"), "--watch", seconds])
    assert exc.value.code == 2


def test_invalid_manifest_is_cli_error_without_traceback(tmp_path, capsys):
    out = tmp_path / "results"
    out.mkdir()
    manifest_path_for(out).write_text('{"jobs": [{}]}')
    with pytest.raises(SystemExit) as exc:
        C.main([str(_sim_yaml(tmp_path, out))])
    assert exc.value.code == 1
    assert "Invalid manifest" in capsys.readouterr().err
