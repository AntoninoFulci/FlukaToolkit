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


def _config_relative_path(value, config_dir: Path) -> str:
    path = Path(value)
    return str(path if path.is_absolute() else config_dir / path)


def load_sim(path) -> dict:
    p = Path(path)
    data = yaml.safe_load(p.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p}: top level must be a mapping")
    if "general" not in data or not isinstance(data["general"], dict):
        raise ValueError(f"{p}: missing required 'general' section")
    return data


def resolve(path, tool: str) -> dict:
    p = Path(path)
    data = load_sim(p)
    config_dir = p.parent if p.is_absolute() else Path.cwd() / p.parent
    merged: dict = {}
    # general provides defaults (but skip "output" for analysis tool since
    # general.output is a run directory path, while analysis.output is an xlsx filename)
    for k, v in data["general"].items():
        if k == "output" and tool == "analysis":
            continue
        merged[k] = v
    # grid reuses submit's batch-resource defaults (max_parallel, mem, farm_out, ...)
    if tool == "grid":
        submit_section = data.get("submit") or {}
        if isinstance(submit_section, dict):
            for k, v in submit_section.items():
                merged[k] = v
    # tool section overrides / adds
    section = data.get(tool) or {}
    if not isinstance(section, dict):
        raise ValueError(f"{p}: section '{tool}' must be a mapping")
    for k, v in section.items():
        merged[k] = v
    # resolve path-valued keys relative to the config dir
    for k in _PATH_KEYS:
        # skip "output" for analysis tool: it's just a filename (xlsx), not a path
        if k == "output" and tool == "analysis":
            continue
        if merged.get(k):
            merged[k] = _config_relative_path(merged[k], config_dir)
    # routines: list of paths relative to config dir
    if merged.get("routines"):
        merged["routines"] = [_config_relative_path(r, config_dir) for r in merged["routines"]]
    if merged.get("exe_path"):
        merged["exe_path"] = _config_relative_path(merged["exe_path"], config_dir)
    # keep the shared general.output available under a non-clashing name so an
    # analysis section's `output` (an xlsx filename) never overwrites the dir
    if data["general"].get("output"):
        merged["_general_output"] = _config_relative_path(data["general"]["output"], config_dir)
    merged["_config_dir"] = str(config_dir)
    return merged
