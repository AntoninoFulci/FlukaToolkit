from __future__ import annotations

import random
import re
from pathlib import Path

from fluka.grid.grid import validate_combo_name
from fluka.queue.core.fluka import patch_cards

_DEFINE = re.compile(r"^(#define[ \t]+(\S+)[ \t]+)\S+", re.MULTILINE)


def create_run_workspace(output_dir: Path, combo: str, run_idx: int) -> Path:
    validate_combo_name(combo)
    if (output_dir / combo).is_symlink():
        raise ValueError(f"Refusing symlinked grid directory: {output_dir / combo}")
    run_dir = output_dir / combo / f"run_{run_idx:04d}"
    run_dir.mkdir(parents=True)
    return run_dir


def patch_inp(
    template: Path,
    output: Path,
    params: dict,
    seed: int,
    primaries: int | None = None,
) -> None:
    def replace_define(match: re.Match[str]) -> str:
        name = match[2]
        return f"{match[1]}{params[name]}" if name in params else match[0]

    text = _DEFINE.sub(replace_define, template.read_text())
    output.write_text(patch_cards(text, seed, primaries))


def generate_seed() -> int:
    return random.randint(1, int(9e7))


def reseed_inp(inp_path: Path, seed: int) -> None:
    """Rewrite only the RANDOMIZ line of an existing input with a new seed."""
    inp_path.write_text(patch_cards(inp_path.read_text(), seed, None))
