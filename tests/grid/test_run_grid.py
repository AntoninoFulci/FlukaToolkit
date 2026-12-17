import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from fluka.grid import run as run_grid
from fluka.grid.config import ExecutionConfig
from fluka.grid.seeds import scan_used_seeds


def make_project(tmp_path, backend="ts", runs_per_combo=2, params=None):
    inp = tmp_path / "example.inp"
    inp.write_text("#define beame 0.5\n#define mat GALLIUM\nRANDOMIZ         1.0\nSTOP\n")
    cfg = {
        "general": {
            "input": str(inp),
            "backend": backend,
            "output": str(tmp_path / "results"),
            "rfluka_path": "/fluka/bin",
        },
        "submit": {"max_parallel": 4},
        "grid": {
            "parameters": params or {"beame": [0.05, 0.1], "mat": ["GALLIUM"]},
            "runs_per_combo": runs_per_combo,
        },
    }
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(yaml.dump(cfg))
    return cfg_path


def run_main(argv):
    with patch.object(sys, "argv", ["run_grid.py"] + argv):
        run_grid.main()
    return run_grid


# --- main() end-to-end (submission delegated to queue_adapter) -----------------


def test_dry_run_passes_dry_flag_and_skips_confirm(tmp_path):
    cfg_path = make_project(tmp_path)
    with (
        patch("fluka.grid.backends.queue_adapter.submit_run", return_value="[dry run]") as m,
        patch.object(run_grid, "_set_ts_slots") as set_slots,
    ):
        run_main([str(cfg_path), "--dry-run"])
    # 2 combos × 2 runs = 4 submissions, all dry
    assert m.call_count == 4
    assert all(c.kwargs["dry_run"] is True for c in m.call_args_list)
    # ts slot-setting (`ts -S`) must NOT run in dry-run mode
    set_slots.assert_not_called()


def test_submits_correct_number_of_jobs(tmp_path):
    cfg_path = make_project(tmp_path)
    with (
        patch("builtins.input", return_value="yes"),
        patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="1\n")),
        patch("fluka.grid.backends.queue_adapter.submit_run", return_value="job") as m,
    ):
        run_main([str(cfg_path)])
    # 2 combos × 2 runs = 4 submissions
    assert m.call_count == 4


def test_ts_slots_set_before_submit(tmp_path):
    cfg_path = make_project(tmp_path, backend="ts")
    with (
        patch("builtins.input", return_value="yes"),
        patch("fluka.queue.backends.ts.task_spooler_command", return_value="tsp"),
        patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="")) as mock_sub,
        patch("fluka.grid.backends.queue_adapter.submit_run", return_value="job"),
    ):
        run_main([str(cfg_path)])
    assert mock_sub.call_args.args[0] == ["tsp", "-S", "4"]


def test_run_config_validates_execution_before_any_side_effect(tmp_path, monkeypatch):
    cfg_path = make_project(tmp_path, backend="ts")
    raw = yaml.safe_load(cfg_path.read_text())
    raw["submit"]["mem"] = "2000"
    cfg_path.write_text(yaml.dump(raw))
    config = run_grid.load_config(run_grid.resolve(cfg_path, "grid"))
    config.output_dir.mkdir()
    marker = config.output_dir / "keep.txt"
    marker.write_text("keep")

    def unexpected(*args, **kwargs):
        raise AssertionError("side effect happened before execution validation")

    monkeypatch.setattr("builtins.input", unexpected)
    monkeypatch.setattr(Path, "mkdir", unexpected)
    monkeypatch.setattr(run_grid, "_resolve_rfluka", unexpected)
    monkeypatch.setattr(run_grid, "_print_summary", unexpected)
    monkeypatch.setattr(run_grid, "_set_ts_slots", unexpected)
    monkeypatch.setattr(run_grid, "create_run_workspace", unexpected)
    monkeypatch.setattr(run_grid, "patch_inp", unexpected)

    with pytest.raises(ValueError, match=r"ts.*unsupported.*mem"):
        run_grid.run_config(config, reset=True)

    assert marker.read_text() == "keep"


def test_run_config_aggregates_failures_after_all_combinations(tmp_path, monkeypatch):
    cfg_path = make_project(
        tmp_path,
        backend="slurm",
        runs_per_combo=2,
        params={"beame": [0.05, 0.1]},
    )
    config = run_grid.load_config(run_grid.resolve(cfg_path, "grid"))
    attempted = []

    def submit(**kwargs):
        combo = Path(kwargs["run_dir"]).parent.name
        run_idx = kwargs["iteration"]
        attempted.append((combo, run_idx))
        if (combo, run_idx) in {("beame0.05", 2), ("beame0.1", 1)}:
            raise RuntimeError(f"queue down for {combo}/{run_idx}")
        return f"Submitted batch job {len(attempted)}"

    monkeypatch.setattr(run_grid, "_resolve_rfluka", lambda cfg: Path("/fake/bin"))
    monkeypatch.setattr(run_grid, "_print_summary", lambda config, args, rfluka: None)
    monkeypatch.setattr(run_grid.queue_adapter, "submit_run", submit)

    with pytest.raises(run_grid.GridSubmissionBatchError) as exc:
        run_grid.run_config(config)

    assert attempted == [
        ("beame0.05", 1),
        ("beame0.05", 2),
        ("beame0.1", 1),
        ("beame0.1", 2),
    ]
    assert [
        (failure.combo, failure.run_idx, str(failure.error)) for failure in exc.value.failures
    ] == [
        ("beame0.05", 2, "queue down for beame0.05/2"),
        ("beame0.1", 1, "queue down for beame0.1/1"),
    ]


def test_reset_deletes_output_dir(tmp_path, monkeypatch):
    cfg_path = make_project(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    marker = results / "old.txt"
    marker.write_text("stale")

    monkeypatch.setattr("builtins.input", lambda _: "yes")
    with (
        patch("subprocess.run", return_value=MagicMock(returncode=0, stdout="")),
        patch("fluka.grid.backends.queue_adapter.submit_run", return_value="job"),
    ):
        run_main([str(cfg_path), "--reset"])

    assert not marker.exists()  # output dir was wiped
    assert results.exists()  # and recreated for fresh submission


def test_reset_aborts_on_no(tmp_path, monkeypatch, capsys):
    cfg_path = make_project(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    marker = results / "keep_me.txt"
    marker.write_text("important")

    monkeypatch.setattr("builtins.input", lambda _: "no")
    with pytest.raises(SystemExit):
        run_main([str(cfg_path), "--reset"])

    assert marker.exists()
    assert "Aborted" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({"beame": [1, 1]}, FileExistsError),
        ({"beame": [1, "/../../outside"]}, ValueError),
        ({"beame": [r"\..\outside"]}, ValueError),
        ({"beame": []}, ValueError),
    ],
)
def test_reset_preflights_every_combo_before_deletion(tmp_path, params, error):
    config = run_grid.load_config(run_grid.resolve(make_project(tmp_path, params=params), "grid"))
    config.output_dir.mkdir()
    marker = config.output_dir / "keep.txt"
    marker.write_text("keep")
    with patch("builtins.input") as prompt, pytest.raises(error):
        run_grid.run_config(config, reset=True)
    prompt.assert_not_called()
    assert marker.read_text() == "keep"


def test_reset_refuses_output_containing_template(tmp_path):
    config = run_grid.load_config(run_grid.resolve(make_project(tmp_path), "grid"))
    config.output_dir = tmp_path
    with patch("builtins.input") as prompt, pytest.raises(ValueError, match="input"):
        run_grid.run_config(config, reset=True)
    prompt.assert_not_called()
    assert config.fluka.input.exists()


@pytest.mark.parametrize("reset", [False, True])
def test_preflight_refuses_symlinked_combo_before_first_run(tmp_path, reset):
    config = run_grid.load_config(run_grid.resolve(make_project(tmp_path), "grid"))
    config.output_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = config.output_dir / "beame0.1_matGALLIUM"
    link.symlink_to(outside, target_is_directory=True)
    with patch("builtins.input") as prompt, pytest.raises(ValueError, match="symlink"):
        run_grid.run_config(config, reset=reset)
    prompt.assert_not_called()
    assert list(outside.iterdir()) == []
    assert list(config.output_dir.iterdir()) == [link]


def test_grid_scans_old_inputs_once_and_shares_allocated_seeds(tmp_path):
    from fluka.grid import seeds

    config = run_grid.load_config(run_grid.resolve(make_project(tmp_path), "grid"))
    existing = config.output_dir / "old" / "run_0001" / "simulation_0001.inp"
    existing.parent.mkdir(parents=True)
    existing.write_text("RANDOMIZ 1. 10.\n")
    with (
        patch.object(seeds, "parse_randomiz", wraps=seeds.parse_randomiz) as parse,
        patch("fluka.queue.core.fluka.random.randint", side_effect=[10, 11, 12, 11, 13, 14]),
        patch.object(run_grid.queue_adapter, "submit_run", return_value="[dry run]"),
    ):
        run_grid.run_config(config, dry_run=True)
    parse.assert_called_once_with(existing)
    assert scan_used_seeds(config.output_dir) == {10, 11, 12, 13, 14}


def test_check_seeds_reports_duplicates(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    (out / "c1" / "run_0001").mkdir(parents=True)
    (out / "c2" / "run_0001").mkdir(parents=True)
    (out / "c1" / "run_0001" / "simulation_0001.inp").write_text("RANDOMIZ          1.       999\n")
    (out / "c2" / "run_0001" / "simulation_0001.inp").write_text("RANDOMIZ          1.       999\n")

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "general:\n  input: sim.inp\n  rfluka_path: /fake/bin\n"
        f"  output: {out}\n"
        "submit:\n  max_parallel: 4\n"
        "grid:\n  parameters:\n    beame: [0.1]\n  runs_per_combo: 1\n"
    )
    (tmp_path / "sim.inp").write_text("#define beame 0.1\nRANDOMIZ 1. 1.\nSTART 1000.\nSTOP\n")

    monkeypatch.setattr(sys, "argv", ["run_grid.py", str(cfg_file), "--check-seeds"])
    with pytest.raises(SystemExit) as exc:
        run_grid.main()
    assert exc.value.code != 0
    assert "999" in capsys.readouterr().out


# --- _submit_combo unit tests --------------------------------------------------


def _make_cfg(tmp_path, backend="slurm", runs_per_combo=2):
    template = tmp_path / "sim.inp"
    template.write_text("#define beame 0.1\nRANDOMIZ          1.        1.\nSTART 1000.\nSTOP\n")

    class _F:
        input = template
        primaries = None
        use_dpm = False
        custom_executable = None

    class _G:
        pass

    cfg = MagicMock()
    cfg.fluka = _F()
    cfg.grid = _G()
    cfg.grid.runs_per_combo = runs_per_combo
    cfg.output_dir = tmp_path / "out"
    cfg.execution = ExecutionConfig(max_parallel=4, backend=backend, farm_out="/farm_out")
    cfg.output_dir.mkdir()
    return cfg


def test_submit_combo_calls_adapter_per_run(tmp_path):
    cfg = _make_cfg(tmp_path, backend="slurm", runs_per_combo=2)
    args = MagicMock(dry_run=False)
    with patch.object(run_grid.queue_adapter, "submit_run", return_value="12345") as m:
        run_grid._submit_combo({"beame": 0.1}, cfg, Path("/fake/bin"), args)
    assert m.call_count == 2
    assert all(c.kwargs["backend_name"] == "slurm" for c in m.call_args_list)


def test_submit_combo_attempts_later_runs_and_returns_failure_context(tmp_path):
    cfg = _make_cfg(tmp_path, backend="slurm", runs_per_combo=3)
    args = MagicMock(dry_run=False)
    attempted = []

    def submit(**kwargs):
        attempted.append(kwargs["iteration"])
        if kwargs["iteration"] == 2:
            raise RuntimeError("queue down")
        return f"Submitted batch job {1000 + kwargs['iteration']}"

    with patch.object(run_grid.queue_adapter, "submit_run", side_effect=submit):
        failures = run_grid._submit_combo({"beame": 0.1}, cfg, Path("/fake/bin"), args)

    assert attempted == [1, 2, 3]
    assert len(failures) == 1
    failure = failures[0]
    assert (failure.combo, failure.run_idx, failure.run_name) == (
        "beame0.1",
        2,
        "run_0002",
    )
    assert str(failure.error) == "queue down"


def test_submit_combo_allocates_unique_seeds(tmp_path):
    cfg = _make_cfg(tmp_path, backend="ts", runs_per_combo=3)
    args = MagicMock(dry_run=False)
    with patch.object(run_grid.queue_adapter, "submit_run", return_value="job"):
        run_grid._submit_combo({"beame": 0.1}, cfg, Path("/fake/bin"), args)
    seeds = scan_used_seeds(cfg.output_dir)
    assert len(seeds) == 3  # three distinct seeds, no collisions


def test_submit_combo_dry_run_passes_flag(tmp_path):
    cfg = _make_cfg(tmp_path, backend="slurm", runs_per_combo=1)
    args = MagicMock(dry_run=True)
    with patch.object(run_grid.queue_adapter, "submit_run", return_value="[dry run]") as m:
        run_grid._submit_combo({"beame": 0.1}, cfg, Path("/fake/bin"), args)
    assert m.call_count == 1
    assert m.call_args.kwargs["dry_run"] is True


def test_submit_combo_repairs_duplicate_without_abort(tmp_path):
    from fluka.grid.seeds import find_duplicate_seeds

    cfg = _make_cfg(tmp_path, backend="slurm", runs_per_combo=1)
    out = cfg.output_dir
    # two pre-existing inputs (other combos) sharing the same seed
    for combo in ("c1", "c2"):
        d = out / combo / "run_0001"
        d.mkdir(parents=True)
        (d / "simulation_0001.inp").write_text("RANDOMIZ          1.       999\nSTART 1.\nSTOP\n")
    assert set(find_duplicate_seeds(out)) == {999}

    args = MagicMock(dry_run=False)
    with patch.object(run_grid.queue_adapter, "submit_run", return_value="job"):
        # must NOT raise SystemExit; repairs the duplicate and proceeds to submit
        run_grid._submit_combo({"beame": 0.1}, cfg, Path("/fake/bin"), args)

    assert find_duplicate_seeds(out) == {}  # duplicate was regenerated away


def test_run_config_refuses_existing_workspace_before_any_submission(tmp_path, monkeypatch):
    config = run_grid.load_config(run_grid.resolve(make_project(tmp_path), "grid"))
    existing = config.output_dir / "beame0.1_matGALLIUM" / "run_0002"
    existing.mkdir(parents=True)
    original = existing / "simulation_0002.inp"
    original.write_text("keep original input\n")
    monkeypatch.setattr(run_grid, "_print_summary", lambda *args: None)
    monkeypatch.setattr(run_grid, "_set_ts_slots", lambda *args: None)
    submitted = []
    monkeypatch.setattr(run_grid.queue_adapter, "submit_run", lambda **kw: submitted.append(kw))

    with pytest.raises(FileExistsError, match="run_0002"):
        run_grid.run_config(config)

    assert submitted == []
    assert original.read_text() == "keep original input\n"
    assert not (config.output_dir / "beame0.05_matGALLIUM").exists()


def test_submit_combo_records_manifest_failures_and_attempts_remaining_jobs(tmp_path, monkeypatch):
    cfg = _make_cfg(tmp_path, runs_per_combo=2)
    attempted = []

    def submit(**kwargs):
        attempted.append(kwargs["iteration"])
        return "12345"

    def fail_record(*args):
        raise OSError("disk full")

    monkeypatch.setattr(run_grid.queue_adapter, "submit_run", submit)
    monkeypatch.setattr(run_grid, "record_job", fail_record)
    failures = run_grid._submit_combo(
        {"beame": 0.1}, cfg, Path("/fake/bin"), MagicMock(dry_run=False)
    )

    assert attempted == [1, 2]
    assert len(failures) == 2
    assert all("submitted but manifest recording failed" in str(f.error) for f in failures)
