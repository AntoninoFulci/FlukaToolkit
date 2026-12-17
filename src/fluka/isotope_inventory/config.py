from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path


@dataclass
class AnalysisConfig:
    directory: Path
    units: list[int]
    isotopes: list[tuple[int, int]]
    volume: float
    executable: str = "usrsuw"
    output: str = "isotopes.xlsx"


def _positive_integer(value: object, field: str) -> int:
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"analysis.{field} requires positive integers")
    return value


def load_analysis_config(view: dict) -> AnalysisConfig:
    for field in ("run", "units", "volume", "isotopes"):
        if field not in view:
            raise ValueError(f"analysis.{field} is required")
    base = view.get("_general_output")
    if not base:
        raise ValueError("general.output is required to locate the analysis run")
    for key in ("run", "executable", "output"):
        if key in view and (not isinstance(view[key], str) or not view[key].strip()):
            raise ValueError(f"analysis.{key} must be a non-empty path")
    directory = Path(base) / view["run"]
    if not directory.is_dir():
        raise ValueError(f"analysis run directory does not exist: {directory}")
    if not isinstance(view["units"], list) or not view["units"]:
        raise ValueError("analysis.units must list at least one unit number")
    units = [_positive_integer(u, "units") for u in view["units"]]
    if not isinstance(view["isotopes"], dict):
        raise ValueError("analysis.isotopes must map Z to one or more mass numbers")
    isotopes: list[tuple[int, int]] = []
    for k, v in view["isotopes"].items():
        z = _positive_integer(k, "isotopes")
        for mass in v if isinstance(v, list) else [v]:
            isotopes.append((z, _positive_integer(mass, "isotopes")))
    isotopes.sort()
    if not isotopes:
        raise ValueError("analysis.isotopes must list at least one Z: A pair")
    try:
        volume = float(view["volume"])
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("analysis.volume must be a positive finite number") from error
    if isinstance(view["volume"], bool) or not math.isfinite(volume) or volume <= 0:
        raise ValueError("analysis.volume must be a positive finite number")
    return AnalysisConfig(
        directory=directory,
        units=units,
        isotopes=isotopes,
        volume=volume,
        executable=view.get("executable", "usrsuw"),
        output=view.get("output", "isotopes.xlsx"),
    )
