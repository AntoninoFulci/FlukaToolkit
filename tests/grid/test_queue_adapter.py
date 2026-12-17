from pathlib import Path
from types import SimpleNamespace

import pytest

from fluka.grid.backends import queue_adapter
from fluka.queue.core.config import SubmissionConfig


def _config(backend):
    execution = SimpleNamespace(
        backend=backend,
        queue=None,
        mem="2000",
        time="2-00:00:00",
        ntasks=1,
        nodes=1,
        gres="disk:1G",
        ncpu=2,
        disk=100000,
        condor_max_runtime=86400,
        transfer_files="yes",
        stdout="job_$(Cluster)_$(Process).out",
        stderr="job_$(Cluster)_$(Process).err",
        log="job_$(Cluster)_$(Process).log",
        max_parallel=4,
        farm_out="/farm_out",
        configured_resources=frozenset(),
    )
    fluka = SimpleNamespace(custom_executable=None, use_dpm=False)
    return SimpleNamespace(execution=execution, fluka=fluka)


def test_submit_run_ts_dpm_passes_d_flag(tmp_path):
    run_dir = tmp_path / "c1" / "run_0001"
    run_dir.mkdir(parents=True)
    (run_dir / "simulation_0001.inp").write_text("RANDOMIZ 1. 1.\n")
    cfg = _config("ts")
    cfg.fluka.use_dpm = True
    result = queue_adapter.submit_run(
        backend_name="ts",
        config=cfg,
        run_dir=run_dir,
        inp_filename="simulation_0001.inp",
        iteration=1,
        fluka_bin="/fake/fluka/bin",
        dry_run=True,
    )
    assert "-d" in result.split()
    assert "-e" not in result.split()


def test_build_submission_config_slurm_defaults_queue():
    config = queue_adapter._build_submission_config("slurm", _config("slurm"), dry_run=True)
    assert isinstance(config, SubmissionConfig)
    assert config.queue == "production"
    assert config.mem == "2000"
    assert config.gres == "disk:1G"
    assert config.dry_run is True


def test_build_submission_config_condor_defaults_universe():
    config = queue_adapter._build_submission_config("condor", _config("condor"), dry_run=True)
    assert isinstance(config, SubmissionConfig)
    assert config.queue == "vanilla"
    assert config.ncpu == 2
    assert config.time == 86400
    assert config.transfer_files == "yes"
    assert config.stdout == "job_$(Cluster)_$(Process).out"
    assert config.stderr == "job_$(Cluster)_$(Process).err"
    assert config.log == "job_$(Cluster)_$(Process).log"


@pytest.mark.parametrize(
    ("configured", "time", "condor_max_runtime", "expected"),
    [
        (frozenset({"time", "condor_max_runtime"}), 123, 456, 456),
        (frozenset({"time"}), 123, 86400, 123),
        (frozenset(), "2-00:00:00", 999, 86400),
    ],
)
def test_build_submission_config_condor_runtime_precedence(
    configured, time, condor_max_runtime, expected
):
    cfg = _config("condor")
    cfg.execution.configured_resources = configured
    cfg.execution.time = time
    cfg.execution.condor_max_runtime = condor_max_runtime

    submission = queue_adapter._build_submission_config("condor", cfg, dry_run=True)

    assert submission.time == expected


def test_build_submission_config_condor_propagates_submit_fields():
    cfg = _config("condor")
    cfg.execution.transfer_files = "if_needed"
    cfg.execution.stdout = "logs/custom.out"
    cfg.execution.stderr = "logs/custom.err"
    cfg.execution.log = "logs/custom.log"

    submission = queue_adapter._build_submission_config("condor", cfg, dry_run=True)

    assert submission.transfer_files == "if_needed"
    assert submission.stdout == "logs/custom.out"
    assert submission.stderr == "logs/custom.err"
    assert submission.log == "logs/custom.log"


def test_manifest_extra_uses_effective_condor_patterns(tmp_path):
    cfg = _config("condor")
    cfg.execution.stdout = "logs/custom.out"
    cfg.execution.stderr = "logs/custom.err"
    cfg.execution.log = "logs/custom.log"

    extra = queue_adapter.manifest_extra("condor", cfg, tmp_path, "simulation.inp")

    assert extra == {
        "output": "logs/custom.out",
        "error": "logs/custom.err",
        "log": "logs/custom.log",
    }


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


def test_submit_run_slurm_dry_run(tmp_path):
    run_dir = tmp_path / "c1" / "run_0001"
    run_dir.mkdir(parents=True)
    (run_dir / "simulation_0001.inp").write_text("RANDOMIZ 1. 1.\n")
    result = queue_adapter.submit_run(
        backend_name="slurm",
        config=_config("slurm"),
        run_dir=run_dir,
        inp_filename="simulation_0001.inp",
        iteration=1,
        fluka_bin="/fake/fluka/bin",
        dry_run=True,
    )
    assert result.startswith("[dry run] sbatch")
    # generate_script wrote the job script into the run dir
    assert (run_dir / "job_0001.sh").exists()


def test_build_submission_config_unknown_backend_raises():
    cfg = SimpleNamespace(
        execution=SimpleNamespace(
            backend="pbs",
            queue=None,
            mem="1500",
            time="1-00:00:00",
            ntasks=1,
            nodes=1,
            gres="disk:1G",
            ncpu=1,
            disk=100000,
            condor_max_runtime=86400,
            max_parallel=4,
        ),
        fluka=SimpleNamespace(custom_executable=None),
    )
    with pytest.raises(ValueError, match="Unknown backend"):
        queue_adapter._build_submission_config("pbs", cfg, dry_run=True)


def test_build_submission_config_ts_minimal():
    config = queue_adapter._build_submission_config("ts", _config("ts"), dry_run=True)
    assert isinstance(config, SubmissionConfig)
    assert config.dry_run is True
    assert config.queue is None


def test_submit_run_ts_dry_run(tmp_path, monkeypatch):
    monkeypatch.setattr("fluka.queue.backends.ts.task_spooler_command", lambda: "ts")
    run_dir = tmp_path / "c1" / "run_0001"
    run_dir.mkdir(parents=True)
    (run_dir / "simulation_0001.inp").write_text("RANDOMIZ 1. 1.\n")
    result = queue_adapter.submit_run(
        backend_name="ts",
        config=_config("ts"),
        run_dir=run_dir,
        inp_filename="simulation_0001.inp",
        iteration=1,
        fluka_bin="/fake/fluka/bin",
        dry_run=True,
    )
    assert result.startswith("[dry run] ts bash -c")
    assert "rfluka" in result
    assert "FLUKA_STATUS" in result


def test_ts_adapter_does_not_change_process_cwd(tmp_path, monkeypatch):
    run_dir = tmp_path / "run_0001"
    run_dir.mkdir()
    (run_dir / "simulation.inp").write_text("RANDOMIZ 1. 1.\n")
    observed = []

    def observe_cwd(self, script_path, job_info, config):
        observed.append(Path.cwd())
        return "1"

    monkeypatch.setattr(queue_adapter.BACKEND_TYPES["ts"], "submit", observe_cwd)
    before = Path.cwd()
    queue_adapter.submit_run("ts", _config("ts"), run_dir, "simulation.inp", 1, "/fluka", False)

    assert observed == [before]
    assert Path.cwd() == before


def test_build_submission_config_lsf_has_expected_values():
    config = queue_adapter._build_submission_config("lsf", _config("lsf"), dry_run=True)
    assert isinstance(config, SubmissionConfig)
    assert config.queue == "normal"
    assert config.mem == "2000"
    assert config.ntasks == 1
    assert config.time == "2-00:00:00"


def test_submit_run_rejects_resource_not_supported_by_backend(tmp_path):
    run_dir = tmp_path / "run_0001"
    run_dir.mkdir()
    cfg = _config("lsf")
    cfg.execution.configured_resources = frozenset({"nodes"})

    with pytest.raises(ValueError, match=r"lsf.*unsupported.*nodes"):
        queue_adapter.submit_run(
            backend_name="lsf",
            config=cfg,
            run_dir=run_dir,
            inp_filename="simulation.inp",
            iteration=1,
            fluka_bin="/fake/fluka/bin",
            dry_run=True,
        )


def test_submit_run_condor_dry_run(tmp_path):
    run_dir = tmp_path / "c1" / "run_0001"
    run_dir.mkdir(parents=True)
    (run_dir / "simulation_0001.inp").write_text("RANDOMIZ 1. 1.\n")
    result = queue_adapter.submit_run(
        backend_name="condor",
        config=_config("condor"),
        run_dir=run_dir,
        inp_filename="simulation_0001.inp",
        iteration=1,
        fluka_bin="/fake/fluka/bin",
        dry_run=True,
    )
    assert result.startswith("[dry run] condor_submit")
    assert (run_dir / "job_0001.sh").exists()
