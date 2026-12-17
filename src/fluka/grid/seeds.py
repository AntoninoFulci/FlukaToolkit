from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from fluka.queue.core.fluka import allocate_seed, parse_randomiz


def _generated_inputs(root: Path) -> Iterator[Path]:
    """Never follow links during a scan that may lead to in-place reseeding."""
    if not root.is_dir():
        return
    for combo in root.iterdir():
        if combo.is_symlink() or not combo.is_dir():
            continue
        for run in combo.glob("run_*"):
            if run.is_symlink() or not run.is_dir():
                continue
            for inp in run.glob("simulation_*.inp"):
                if not inp.is_symlink() and inp.is_file():
                    yield inp


def scan_seeds(output_dir: Path) -> tuple[set[int], dict[int, list[Path]]]:
    """Collect occupied seeds and duplicate groups in one pass."""
    seeds: dict[int, list[Path]] = {}
    for inp in _generated_inputs(Path(output_dir)):
        seed = parse_randomiz(inp)
        if seed is not None:
            seeds.setdefault(seed, []).append(inp)
    return set(seeds), {s: sorted(files) for s, files in seeds.items() if len(files) > 1}


def scan_used_seeds(output_dir: Path) -> set[int]:
    """Collect RANDOMIZ seeds from the generated grid inputs."""
    return scan_seeds(output_dir)[0]


def next_seed(used: set[int]) -> int:
    """Allocate a fresh seed not in `used`; records it in `used` and returns it."""
    return allocate_seed(used)


def find_duplicate_seeds(output_dir: Path) -> dict[int, list[Path]]:
    """Return seeds shared by more than one run input under output_dir."""
    return scan_seeds(output_dir)[1]
