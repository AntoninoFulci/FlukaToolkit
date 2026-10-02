from pathlib import Path

import pytest

from fluka.run.simconfig import load_sim, resolve


def _write(tmp_path, text):
    p = tmp_path / "sim.yaml"
    p.write_text(text)
    return p


BASE = """
general:
  input: example.inp
  backend: ts
  output: results/
  primaries: 1000
submit:
  njobs: 2
  mem: "1500"
grid:
  parameters: { beame: [0.1] }
  runs_per_combo: 2
"""


def test_load_sim_requires_general(tmp_path):
    p = _write(tmp_path, "submit: {njobs: 1}\n")
    with pytest.raises(Exception):
        load_sim(p)


def test_resolve_merges_general_into_tool(tmp_path):
    p = _write(tmp_path, BASE)
    g = resolve(p, "grid")
    assert g["backend"] == "ts"  # from general
    assert g["primaries"] == 1000  # from general
    assert g["parameters"] == {"beame": [0.1]}  # from grid
    assert g["runs_per_combo"] == 2


def test_resolve_tool_overrides_general(tmp_path):
    p = _write(tmp_path, BASE + "\nsubmit:\n  backend: slurm\n  njobs: 2\n")
    s = resolve(p, "submit")
    assert s["backend"] == "slurm"  # submit overrides general.ts


def test_resolve_paths_relative_to_config_dir(tmp_path):
    p = _write(tmp_path, BASE)
    g = resolve(p, "grid")
    assert Path(g["input"]).is_absolute()
    assert Path(g["input"]) == (tmp_path / "example.inp")
    assert Path(g["output"]) == (tmp_path / "results")


def test_resolve_farm_out_relative_to_config_dir(tmp_path):
    p = _write(tmp_path, BASE.replace('mem: "1500"', "farm_out: farm results"))
    view = resolve(p, "submit")
    assert Path(view["farm_out"]) == tmp_path / "farm results"


def test_resolve_paths_stay_absolute_after_cwd_change(tmp_path, monkeypatch):
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    _write(config_dir, BASE)
    monkeypatch.chdir(tmp_path)
    view = resolve(Path("configs/sim.yaml"), "submit")
    monkeypatch.chdir(tmp_path.parent)
    assert Path(view["input"]) == config_dir / "example.inp"
    assert Path(view["input"]).is_absolute()


def test_resolve_missing_tool_section(tmp_path):
    p = _write(tmp_path, BASE)
    # analysis section absent -> resolve still returns general-only view (no crash);
    # required-field errors are raised by the tool loader, not resolve.
    a = resolve(p, "analysis")
    assert a["backend"] == "ts"


def test_resolve_custom_exe_path_and_defaults(tmp_path):
    from fluka.run.simconfig import resolve

    p = tmp_path / "sim.yaml"
    p.write_text(
        "general:\n  input: x.inp\n  backend: ts\n  output: out/\n  recompile: true\n"
        "custom_exe:\n  use_defaults: false\n  exe_path: build/myexe\n  routines: [mine.f]\n"
    )
    v = resolve(p, "custom_exe")
    assert v["use_defaults"] is False
    assert v["recompile"] is True  # from general
    from pathlib import Path

    assert Path(v["exe_path"]) == (tmp_path / "build" / "myexe")  # resolved rel config dir
