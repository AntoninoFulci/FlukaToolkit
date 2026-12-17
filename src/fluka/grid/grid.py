from itertools import product
from pathlib import Path


def generate_combinations(parameters: dict[str, list]) -> list[dict]:
    keys = list(parameters.keys())
    values = list(parameters.values())
    return [dict(zip(keys, combo)) for combo in product(*values)]


def validate_combo_name(name: str) -> None:
    if name in {"", ".", ".."} or Path(name).name != name or "\\" in name or "\x00" in name:
        raise ValueError(f"Grid combination must be a single directory name: {name!r}")


def combo_name(params: dict) -> str:
    name = "_".join(f"{k}{v}" for k, v in params.items())
    validate_combo_name(name)
    return name
