from __future__ import annotations

from pathlib import Path

import yaml

GENERAL_KEYS = (
    "input",
    "backend",
    "output",
    "primaries",
    "use_dpm",
    "custom_executable",
    "rfluka_path",
)

# keys whose values are filesystem paths, resolved relative to the config dir
_PATH_KEYS = ("input", "output", "custom_executable", "rfluka_path", "farm_out")


def config_relative_path(value: str, config_dir: Path) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"Expected a non-empty path, got {value!r}")
    return str(config_dir / value)


def load_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as error:
        raise ValueError(f"{path}: invalid YAML: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level must be a mapping")
    return data


def load_sim(path) -> dict:
    data = load_yaml(Path(path))
    if not isinstance(data.get("general"), dict):
        raise ValueError(f"{path}: missing required 'general' section")
    return data


def _section(data: dict, key: str) -> dict:
    section = data.get(key)
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ValueError(f"section '{key}' must be a mapping")
    return section


def launch_tool(data: dict) -> str:
    grid = _section(data, "grid")
    if "parameters" in grid:
        if not grid["parameters"]:
            raise ValueError("grid.parameters must be a non-empty mapping")
        return "grid"
    return "submit"


def _merged(data: dict, tool: str) -> dict:
    view = dict(data["general"])
    if tool == "grid":
        view.update(_section(data, "submit"))
    if tool == "analysis":
        view.pop("output", None)  # analysis.output names the workbook
    view.update(_section(data, tool))
    if tool == "submit" and view.get("output") is None and isinstance(view.get("input"), str):
        view["output"] = Path(view["input"]).stem
    return view


def _results_path(data: dict, config_dir: Path) -> str | None:
    view = _merged(data, launch_tool(data))
    if view.get("output") is None:
        return None
    return config_relative_path(view["output"], config_dir)


def result_directory(path: str | Path) -> Path:
    """Use the same output as the launch phase, including section overrides."""
    output = _results_path(load_sim(path), Path(path).absolute().parent)
    if not output:
        raise ValueError(f"{path}: missing results directory (general.output)")
    return Path(output)


def resolve(path, tool: str) -> dict:
    data = load_sim(path)
    config_dir = Path(path).absolute().parent
    merged = _merged(data, tool)
    for k in (*_PATH_KEYS, "exe_path"):
        if k == "output" and tool == "analysis":
            continue
        if merged.get(k) is not None:
            merged[k] = config_relative_path(merged[k], config_dir)
    if merged.get("routines") is not None:
        if not isinstance(merged["routines"], list):
            raise ValueError("custom_exe.routines must be a list of paths")
        merged["routines"] = [config_relative_path(r, config_dir) for r in merged["routines"]]
    if tool == "analysis":
        merged["_general_output"] = _results_path(data, config_dir)
    elif data["general"].get("output"):
        merged["_general_output"] = config_relative_path(data["general"]["output"], config_dir)
    merged["_config_dir"] = str(config_dir)
    return merged
