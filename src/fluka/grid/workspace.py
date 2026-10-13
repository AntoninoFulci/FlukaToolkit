from __future__ import annotations

import random
import re
from pathlib import Path


def create_run_workspace(output_dir: Path, combo: str, run_idx: int) -> Path:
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
    lines = template.read_text().splitlines(keepends=True)
    result = []
    free_format = False
    for line in lines:
        if re.match(r"^FREE(?:\s|$)", line):
            free_format = True
        elif re.match(r"^FIXED(?:\s|$)", line):
            free_format = False
        patched = line
        for name, value in params.items():
            patched = re.sub(
                rf"^(#define\s+{re.escape(name)}\s+)\S+",
                rf"\g<1>{value}",
                patched,
            )
        if re.match(r"^RANDOMIZ\s", patched):
            patched = f"RANDOMIZ          1.{seed:>10d}\n"
        if primaries is not None and re.match(r"^START\s", patched):
            value = f"{primaries}."
            if not free_format and patched[:10].strip() == "START":
                if len(value) > 10:
                    raise ValueError("START primaries must fit in a 10-character FLUKA field")
                body = patched.rstrip("\r\n")
                patched = f"{'START':<10}{value:>10}{body[20:]}{patched[len(body) :]}"
            else:
                patched = re.sub(r"^(START\s+)\S+", rf"\g<1>{value}", patched)
        result.append(patched)
    output.write_text("".join(result))


def generate_seed() -> int:
    return random.randint(1, int(9e7))


def reseed_inp(inp_path: Path, seed: int) -> None:
    """Rewrite only the RANDOMIZ line of an existing input with a new seed."""
    lines = inp_path.read_text().splitlines(keepends=True)
    out = []
    for line in lines:
        if re.match(r"^RANDOMIZ\s", line):
            line = f"RANDOMIZ          1.{seed:>10d}\n"
        out.append(line)
    inp_path.write_text("".join(out))
