from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from fluka.queue.backends.base import (
    SCHEDULER_RESOURCE_KEYS,
    validate_positive_int,
    validate_safe_text,
)
from fluka.queue.core.fluka import patch_cards


@dataclass
class FlukaConfig:
    input: Path
    custom_executable: str | None = None
    rfluka_path: str | None = None
    primaries: int | None = None
    use_dpm: bool = False


@dataclass
class GridConfig:
    parameters: dict[str, list]
    runs_per_combo: int


@dataclass
class ExecutionConfig:
    max_parallel: int
    backend: str = "ts"  # ts | slurm | lsf | condor
    queue: str | None = None  # partition (slurm) / queue (lsf) / universe (condor)
    mem: str = "1500"
    time: str = "1-00:00:00"  # slurm/lsf time limit D-HH:MM:SS
    ntasks: int = 1
    nodes: int = 1
    gres: str = "disk:1G"  # slurm only
    ncpu: int = 1  # condor only
    disk: int = 100000  # condor request_disk (kB)
    condor_max_runtime: int = 86400  # condor +MaxRuntime (seconds)
    transfer_files: str = "yes"
    stdout: str = "job_$(Cluster)_$(Process).out"
    stderr: str = "job_$(Cluster)_$(Process).err"
    log: str = "job_$(Cluster)_$(Process).log"
    farm_out: str = "/farm_out"  # slurm: accessible out/err/sentinel dir
    configured_resources: frozenset[str] = field(default_factory=frozenset)


@dataclass
class Config:
    fluka: FlukaConfig
    output_dir: Path
    grid: GridConfig
    execution: ExecutionConfig


def load_config(view: dict) -> Config:
    for key in ("input", "output", "parameters", "runs_per_combo"):
        if view.get(key) is None:
            raise ValueError(f"Missing required grid field: {key}")
    inp = Path(view["input"])  # already resolved by simconfig.resolve
    return Config(
        fluka=FlukaConfig(
            input=inp,
            custom_executable=view.get("custom_executable"),
            rfluka_path=view.get("rfluka_path"),
            primaries=view.get("primaries"),
            use_dpm=bool(view.get("use_dpm", False)),
        ),
        output_dir=Path(view["output"]),
        grid=GridConfig(
            parameters=view["parameters"],
            runs_per_combo=view["runs_per_combo"],
        ),
        execution=ExecutionConfig(
            max_parallel=view.get("max_parallel", 1),
            backend=view.get("backend", "ts"),
            queue=view.get("queue"),
            mem=view.get("mem", "1500"),
            time=view.get("time", "1-00:00:00"),
            ntasks=view.get("ntasks", 1),
            nodes=view.get("nodes", 1),
            gres=view.get("gres", "disk:1G"),
            ncpu=view.get("ncpu", 1),
            disk=view.get("disk", 100000),
            condor_max_runtime=view.get("condor_max_runtime", 86400),
            transfer_files=view.get("transfer_files", "yes"),
            stdout=view.get("stdout", "job_$(Cluster)_$(Process).out"),
            stderr=view.get("stderr", "job_$(Cluster)_$(Process).err"),
            log=view.get("log", "job_$(Cluster)_$(Process).log"),
            farm_out=view.get("farm_out", "/farm_out"),
            configured_resources=frozenset(key for key in view if key in SCHEDULER_RESOURCE_KEYS),
        ),
    )


def validate_grid(config: Config) -> None:
    """Validate the grid shape before expanding it or modifying any output."""
    validate_positive_int("grid", "runs_per_combo", config.grid.runs_per_combo)
    validate_positive_int("grid", "max_parallel", config.execution.max_parallel)
    if config.fluka.primaries is not None:
        validate_positive_int("grid", "primaries", config.fluka.primaries)

    params = config.grid.parameters
    if not isinstance(params, dict) or not params:
        raise ValueError("grid.parameters must be a non-empty mapping")
    for key, values in params.items():
        validate_safe_text("grid", "parameters key", key)
        if not isinstance(values, list) or not values:
            raise ValueError(f"grid.parameters.{key} must be a non-empty list")
        for value in values:
            if not isinstance(value, (int, float)):
                validate_safe_text("grid", f"parameters.{key}", value)


def validate_config(config: Config) -> None:
    validate_grid(config)
    inp_text = config.fluka.input.read_text()
    for param in config.grid.parameters:
        if not re.search(rf"^#define[ \t]+{re.escape(param)}[ \t]+\S", inp_text, re.MULTILINE):
            raise ValueError(
                f"Parameter '{param}' not found as '#define {param}' in {config.fluka.input}"
            )

    patch_cards(inp_text, 1, config.fluka.primaries, source=config.fluka.input)

    if config.fluka.rfluka_path is None:
        try:
            subprocess.run(
                ["fluka-config", "--bin"],
                capture_output=True,
                text=True,
                check=True,
            )
        except (FileNotFoundError, subprocess.CalledProcessError) as exc:
            raise RuntimeError(
                "fluka-config not found. Install FLUKA or set fluka.rfluka_path in config."
            ) from exc

    valid_backends = {"ts", "slurm", "lsf", "condor"}
    if (
        not isinstance(config.execution.backend, str)
        or config.execution.backend not in valid_backends
    ):
        raise ValueError(
            f"Unknown execution.backend {config.execution.backend!r}. "
            f"Valid: {sorted(valid_backends)}"
        )

    if config.fluka.use_dpm and config.fluka.custom_executable:
        raise ValueError(
            "fluka.use_dpm and fluka.custom_executable are mutually exclusive; set only one."
        )
