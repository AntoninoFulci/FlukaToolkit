"""Check the supplied simulations without requiring a FLUKA installation."""

from pathlib import Path

import pytest

from fluka.grid.config import load_config, validate_config
from fluka.grid.grid import combo_name, generate_combinations
from fluka.isotope_inventory.config import load_analysis_config
from fluka.run.simconfig import resolve


@pytest.mark.parametrize("filename", ["simple/example.yaml", "smoke/smoke.yaml"])
def test_example_grid_and_detector_times_match_analysis(filename, tmp_path):
    path = Path(__file__).resolve().parents[2] / "examples" / filename
    grid = load_config(resolve(path, "grid") | {"rfluka_path": "/example/bin"})
    validate_config(grid)
    first = generate_combinations(grid.grid.parameters)[0]
    run = tmp_path / combo_name(first) / "run_0001"
    run.mkdir(parents=True)
    analysis = load_analysis_config(resolve(path, "analysis") | {"_general_output": tmp_path})
    assert analysis.directory == run

    lines = grid.fluka.input.read_text().splitlines()
    assert {"USRICALL", "USROCALL"} <= set(lines)
    units = {
        int(line[20:30]) * -1: line[70:].strip() for line in lines if line.startswith("RESNUCLE")
    }
    cooling = {
        line[40:50].strip(): int(line[10:20])
        for line in lines
        if line.startswith("DCYSCORE") and line[70:].strip() == "RESNUCLE"
    }
    assert [cooling[units[unit]] for unit in analysis.units] == [1, 2]
