import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml as _yaml


def test_no_subcommand_exits(capsys):
    sys.argv = ["launch_jobs.py"]
    import importlib

    from fluka.queue import launch_jobs

    importlib.reload(launch_jobs)
    with pytest.raises(SystemExit):
        launch_jobs.main()


def test_invalid_extension_exits():
    sys.argv = ["launch_jobs.py", "ts", "-f", "input.txt", "-n", "1"]
    import importlib

    from fluka.queue import launch_jobs

    importlib.reload(launch_jobs)
    with pytest.raises(SystemExit) as exc:
        launch_jobs.main()
    assert exc.value.code == 1


def test_run_submission_raises_validation_error_instead_of_system_exit():
    from fluka.queue.core.config import SubmissionConfig
    from fluka.queue.launch_jobs import run_submission

    config = SubmissionConfig(backend="ts", input="not-an-input.txt", njobs=1)
    with pytest.raises(ValueError, match="must end with .inp"):
        run_submission(config)


def test_main_translates_submission_error_to_exit_one(monkeypatch):
    from fluka.queue import launch_jobs

    def fail(config):
        raise ValueError("invalid submission")

    monkeypatch.setattr(launch_jobs, "run_submission", fail, raising=False)
    monkeypatch.setattr("sys.argv", ["launch_jobs.py", "ts", "-f", "input.inp", "-n", "1"])
    with pytest.raises(SystemExit) as exc:
        launch_jobs.main()
    assert exc.value.code == 1


def test_main_does_not_hide_unexpected_submission_errors(monkeypatch):
    from fluka.queue import launch_jobs

    def fail(config):
        raise AssertionError("programming defect")

    monkeypatch.setattr(launch_jobs, "run_submission", fail, raising=False)
    monkeypatch.setattr("sys.argv", ["launch_jobs.py", "ts", "-f", "input.inp", "-n", "1"])
    with pytest.raises(AssertionError, match="programming defect"):
        launch_jobs.main()


def test_ts_dry_run_creates_job_dirs(tmp_path, monkeypatch):
    inp = tmp_path / "myinput.inp"
    inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")

    sys.argv = ["launch_jobs.py", "ts", "-f", str(inp), "-n", "3", "-w"]
    monkeypatch.chdir(tmp_path)

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=True),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        launch_jobs.main()

    output_dir = tmp_path / "myinput"
    assert output_dir.is_dir()
    assert len(list(output_dir.iterdir())) == 3


def test_lsf_dry_run_creates_sh_files(tmp_path, monkeypatch):
    inp = tmp_path / "sim.inp"
    inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")

    sys.argv = ["launch_jobs.py", "lsf", "-f", str(inp), "-n", "2", "-w"]
    monkeypatch.chdir(tmp_path)

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=True),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        launch_jobs.main()

    output_dir = tmp_path / "sim"
    sh_files = list(output_dir.rglob("*.sh"))
    assert len(sh_files) == 2


def test_yaml_mode_ts_dry_run(tmp_path, monkeypatch):
    inp = tmp_path / "sim.inp"
    inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")

    cfg = tmp_path / "config.yaml"
    cfg.write_text(_yaml.dump({"backend": "ts", "input": str(inp), "njobs": 2, "dry_run": True}))

    monkeypatch.chdir(tmp_path)
    sys.argv = ["launch_jobs.py", str(cfg)]

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=True),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        launch_jobs.main()

    output_dir = tmp_path / "sim"
    assert output_dir.is_dir()
    assert len(list(output_dir.iterdir())) == 2


def test_yaml_mode_lsf_dry_run(tmp_path, monkeypatch):
    inp = tmp_path / "sim.inp"
    inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")

    cfg = tmp_path / "config.yaml"
    cfg.write_text(_yaml.dump({"backend": "lsf", "input": str(inp), "njobs": 2, "dry_run": True}))

    monkeypatch.chdir(tmp_path)
    sys.argv = ["launch_jobs.py", str(cfg)]

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=True),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        launch_jobs.main()

    sh_files = list((tmp_path / "sim").rglob("*.sh"))
    assert len(sh_files) == 2


def test_yaml_mode_invalid_input_extension_exits(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(_yaml.dump({"backend": "ts", "input": "sim.txt", "njobs": 1}))

    sys.argv = ["launch_jobs.py", str(cfg)]

    with patch(
        "fluka.queue.core.fluka.detect_fluka_path",
        return_value=("/usr/local/bin", "/usr/local/fluka"),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        with pytest.raises(SystemExit):
            launch_jobs.main()


def test_yaml_mode_missing_backend_exits(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(_yaml.dump({"input": "sim.inp", "njobs": 1}))  # no backend key

    sys.argv = ["launch_jobs.py", str(cfg)]

    import importlib

    from fluka.queue import launch_jobs

    importlib.reload(launch_jobs)
    with pytest.raises(SystemExit):
        launch_jobs.main()


def test_folder_mode_runs_all_yamls(tmp_path, monkeypatch):
    configs_dir = tmp_path / "configs"
    configs_dir.mkdir()
    for stem in ["sim_a", "sim_b"]:
        inp = tmp_path / f"{stem}.inp"
        inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")
        (configs_dir / f"{stem}.yaml").write_text(
            _yaml.dump(
                {
                    "backend": "ts",
                    "input": str(inp),
                    "njobs": 1,
                    "dry_run": True,
                }
            )
        )

    monkeypatch.chdir(tmp_path)
    sys.argv = ["launch_jobs.py", str(configs_dir)]

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=True),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        launch_jobs.main()

    # Two YAMLs with the same input create two output dirs (sim/ and sim_1/)
    output_dirs = [d for d in tmp_path.iterdir() if d.is_dir() and d.name != "configs"]
    assert len(output_dirs) == 2


def test_folder_mode_empty_dir_warns(tmp_path, caplog):
    configs_dir = tmp_path / "configs"
    configs_dir.mkdir()

    sys.argv = ["launch_jobs.py", str(configs_dir)]

    import importlib

    from fluka.queue import launch_jobs

    importlib.reload(launch_jobs)

    import logging

    with caplog.at_level(logging.WARNING):
        launch_jobs.main()

    assert "Nessun file YAML" in caplog.text


def test_folder_mode_skips_invalid_continues_valid(tmp_path, monkeypatch, caplog):
    inp = tmp_path / "sim.inp"
    inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")

    configs_dir = tmp_path / "configs"
    configs_dir.mkdir()
    (configs_dir / "bad.yaml").write_text(
        _yaml.dump({"backend": "nonexistent", "input": str(inp), "njobs": 1})
    )
    (configs_dir / "good.yaml").write_text(
        _yaml.dump({"backend": "ts", "input": str(inp), "njobs": 1, "dry_run": True})
    )

    monkeypatch.chdir(tmp_path)
    sys.argv = ["launch_jobs.py", str(configs_dir)]

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=True),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        import logging

        with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exc:
            launch_jobs.main()
        assert exc.value.code == 1

    assert "non valido" in caplog.text
    output_dirs = [d for d in tmp_path.iterdir() if d.is_dir() and d.name != "configs"]
    assert len(output_dirs) == 1  # only good.yaml creates a dir


def test_folder_mode_cancelled_by_user(tmp_path, monkeypatch, caplog):
    inp = tmp_path / "sim.inp"
    inp.write_text("RANDOMIZ          1.  12345678\nSTOP\n")

    configs_dir = tmp_path / "configs"
    configs_dir.mkdir()
    (configs_dir / "a.yaml").write_text(
        _yaml.dump({"backend": "ts", "input": str(inp), "njobs": 1, "dry_run": True})
    )

    monkeypatch.chdir(tmp_path)
    sys.argv = ["launch_jobs.py", str(configs_dir)]

    import logging

    with (
        patch(
            "fluka.queue.core.fluka.detect_fluka_path",
            return_value=("/usr/local/bin", "/usr/local/fluka"),
        ),
        patch("fluka.queue.core.display.confirm", return_value=False),
        caplog.at_level(logging.INFO),
    ):
        import importlib

        from fluka.queue import launch_jobs

        importlib.reload(launch_jobs)
        launch_jobs.main()

    assert "Lancio annullato" in caplog.text
    output_dirs = [d for d in tmp_path.iterdir() if d.is_dir() and d.name != "configs"]
    assert len(output_dirs) == 0  # no jobs executed


def test_submit_jobs_aborts_on_duplicate_seeds(tmp_path, monkeypatch):
    from fluka.queue import service
    from fluka.queue.core.config import SubmissionConfig

    submitted = []

    class StubBackend:
        def validate(self, args):
            pass

        def generate_script(self, job_info, job_dir, args):
            return None

        def submit(self, script_path, job_info, args):
            submitted.append(job_info)
            return "ok"

    backends = {"stub": StubBackend()}
    # Force the on-disk verification to report a duplicate.
    monkeypatch.setattr(
        service.fluka,
        "find_duplicate_seeds",
        lambda output_dir: {
            123: [tmp_path / "job_0001" / "a.inp", tmp_path / "job_0002" / "b.inp"]
        },
    )

    src = tmp_path / "sim.inp"
    src.write_text("RANDOMIZ          1.  1\n")
    args = SubmissionConfig(
        backend="stub",
        input=str(src),
        njobs=2,
        custom_exe=None,
        output_dir=str(tmp_path / "out"),
        nprim=None,
    )
    with pytest.raises(RuntimeError, match="Seed RANDOMIZ duplicati"):
        service.submit_jobs(args, fluka_path="/fake/fluka", backends=backends)
    assert submitted == []  # aborted before any submission


def test_prepare_jobs_gives_ts_an_absolute_input_path(tmp_path, monkeypatch):
    """TS backend must know job directory; relative input is absent from caller cwd."""
    from fluka.queue.core.config import SubmissionConfig
    from fluka.queue.service import prepare_jobs

    src = tmp_path / "sim.inp"
    src.write_text("RANDOMIZ          1.  1\n")
    args = SubmissionConfig(
        backend="ts",
        input=str(src),
        njobs=1,
        custom_exe=None,
        output_dir=str(tmp_path / "out"),
        nprim=None,
        dry_run=True,
        use_dpm=False,
    )
    prepared = prepare_jobs(args, fluka_path="/fake/fluka")
    submitted_input = Path(prepared[0].job_info.input_file)
    assert submitted_input.is_absolute()
    assert submitted_input.parent.name == "job_0001"


@pytest.mark.parametrize("dry_run", [True, False])
def test_standalone_honors_rfluka_bin_and_sets_slots_once(tmp_path, monkeypatch, dry_run):
    from fluka.cli import submit
    from fluka.queue.backends.ts import TSBackend
    from fluka.queue.core.config import build_submit_args
    from fluka.run.simconfig import resolve

    (tmp_path / "input.inp").write_text("RANDOMIZ 1.0 1.\nSTART\n")
    p = tmp_path / "sim.yaml"
    p.write_text(
        "general: {input: input.inp, output: out, backend: ts, rfluka_path: mybin}\n"
        "submit: {njobs: 2, max_parallel: 3}\n"
    )
    slots, launches = [], []
    monkeypatch.setattr("fluka.queue.core.display.confirm", lambda: True)
    monkeypatch.setattr("fluka.queue.core.fluka.detect_fluka_path", lambda: pytest.fail("auto"))
    monkeypatch.setattr("fluka.queue.service.set_ts_slots", slots.append)

    def submit_job(self, script, info, args):
        launches.append(info.fluka_path)
        return "123"

    monkeypatch.setattr(TSBackend, "submit", submit_job)
    cfg = build_submit_args(resolve(p, "submit"), submit.BACKENDS)
    cfg.dry_run = dry_run
    submit.run_submission(cfg)
    assert slots == ([] if dry_run else [3])
    assert launches == [str(tmp_path / "mybin")] * 2


@pytest.mark.parametrize("benchmark", [False, True])
def test_invalid_yaml_counts_as_folder_failure_without_skipping_valid_runs(
    tmp_path, monkeypatch, benchmark
):
    from fluka.queue import launch_jobs

    (tmp_path / "invalid.yaml").write_text("backend: [")
    (tmp_path / "ok.yaml").write_text(
        "backend: ts\ninput: ok.inp\nnjobs: 1\ndry_run: true\nrfluka_path: ./bin\n"
    )
    (tmp_path / "ok.inp").write_text("RANDOMIZ 1.0 1.\nSTART\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(launch_jobs.display, "confirm", lambda *_: True)
    monkeypatch.setattr(launch_jobs.fluka, "detect_fluka_path", lambda: pytest.fail("auto"))
    count = (
        launch_jobs.run_benchmark("extensive", str(tmp_path))
        if benchmark
        else launch_jobs.run_folder(str(tmp_path))
    )
    assert count == 1
    assert (tmp_path / "ok" / "job_0001" / "ok_0001.inp").exists()
