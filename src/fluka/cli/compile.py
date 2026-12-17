from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from fluka.cli._common import cli_errors
from fluka.run.simconfig import resolve


def _root_output_dir() -> Path:
    return Path(str(files("fluka").joinpath("root_output")))


_ROOT_DIR = _root_output_dir()
_DEFAULTS_DIR = _ROOT_DIR / "routines"
_BASE = ("usrini.f", "usrout.f", "mgdraw.f")


def resolve_routines(routines, defaults_dir=_DEFAULTS_DIR, use_defaults=True) -> list[Path]:
    if not use_defaults:
        custom_routines = [Path(r) for r in (routines or [])]
        names = {p.name for p in custom_routines}
        if "usrini.f" not in names or "usrout.f" not in names:
            print(
                "warning: ROOT open/close routines (usrini.f/usrout.f) missing; "
                "dump.root may not be produced",
                file=sys.stderr,
            )
        return custom_routines
    resolved: dict[str, Path] = {n: Path(defaults_dir) / n for n in _BASE}
    extras: list[Path] = []
    for r in routines or []:
        p = Path(r)
        if p.name in _BASE:
            resolved[p.name] = p
        else:
            extras.append(p)
    return [resolved[n] for n in _BASE] + extras


def build_command(section: dict, build_dir, resolved_routines) -> list[str]:
    use_rntuple = "1" if section.get("rntuple") else "0"
    name = section.get("name") or "rootfluka"
    # Make expands NAME and OBJS again in targets and shell recipes.
    if not isinstance(name, str) or not re.fullmatch(r"[\w][\w.-]*", name):
        raise ValueError(f"Invalid custom_exe.name: {name!r}")
    for path in resolved_routines:
        if not re.fullmatch(r"[\w][\w.-]*\.f", Path(path).name):
            raise ValueError(f"Expected a simple .f routine filename: {path}")
    objs = [Path(r).with_suffix(".o").name for r in resolved_routines]
    if len(set(objs)) != len(objs):
        raise ValueError("Duplicate object names in custom_exe.routines")
    return [
        "make",
        "-C",
        str(build_dir),
        f"USE_RNTUPLE={use_rntuple}",
        f"NAME={name}",
        f"OBJS={' '.join(objs)}",
    ]


def _exe_path(section) -> Path:
    if section.get("exe_path"):
        return Path(section["exe_path"])
    return Path(section["_config_dir"]) / ".fluka" / "fluka_custom_exe"


def compile_exe(section: dict, *, force: bool = False) -> Path:
    exe = _exe_path(section)
    if exe.exists() and not force:
        return exe
    name = section.get("name") or "rootfluka"
    routines = resolve_routines(
        section.get("routines"), _DEFAULTS_DIR, use_defaults=section.get("use_defaults", True)
    )
    with tempfile.TemporaryDirectory(prefix="fluka-compile-") as work:
        build_dir = Path(work)
        command = build_command(section, build_dir, routines)
        shutil.copy(_ROOT_DIR / "Makefile", build_dir)
        shutil.copytree(_ROOT_DIR / "src", build_dir / "src")
        for f in routines:
            shutil.copy(f, build_dir / Path(f).name)
        subprocess.run(command, check=True)
        built = build_dir / "RootFlukaExecutables" / name
        if not built.is_file():
            raise RuntimeError(f"expected compiled binary not found: {built}")
        exe.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=exe.parent) as stage:
            staged = Path(stage) / exe.name
            shutil.copyfile(built, staged)
            staged.chmod(0o755)
            staged.replace(exe)
        return exe


def run_sim(path) -> None:
    exe = compile_exe(resolve(path, "custom_exe"), force=True)
    print(f"compiled: {exe}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Compile FLUKA ROOT-output routines")
    ap.add_argument("config", type=Path, help="sim.yaml")
    with cli_errors():
        run_sim(ap.parse_args().config)
