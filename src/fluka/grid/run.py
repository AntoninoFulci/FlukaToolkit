#!/usr/bin/env python3
from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from fluka.grid.backends import queue_adapter
from fluka.grid.backends.queue_adapter import manifest_extra
from fluka.grid.config import Config, load_config, validate_config, validate_grid
from fluka.grid.grid import combo_name, generate_combinations
from fluka.grid.seeds import find_duplicate_seeds, next_seed, scan_seeds
from fluka.grid.workspace import create_run_workspace, patch_inp, reseed_inp
from fluka.queue.backends.ts import set_ts_slots as _set_ts_slots
from fluka.run.manifest import Job, manifest_path_for, parse_job_id, record_job
from fluka.run.simconfig import resolve


@dataclass(frozen=True, slots=True)
class GridSubmissionFailure:
    combo: str
    run_idx: int
    run_name: str
    error: OSError | RuntimeError


class GridSubmissionBatchError(RuntimeError):
    def __init__(self, failures: tuple[GridSubmissionFailure, ...]):
        self.failures = failures
        details = "\n".join(
            f"- {failure.combo}/{failure.run_name}: {failure.error}" for failure in failures
        )
        super().__init__(f"{len(failures)} grid submission(s) failed:\n{details}")


def _parse_args():
    import argparse

    p = argparse.ArgumentParser(
        description="FLUKA grid search launcher: generate input files and submit them "
        "to the configured queue."
    )
    p.add_argument("config", type=Path)
    p.add_argument("--reset", action="store_true", help="Delete output dir and start fresh")
    p.add_argument("--dry-run", action="store_true", help="Print commands without submitting")
    p.add_argument(
        "--check-seeds",
        action="store_true",
        help="Audit the output dir for duplicate RANDOMIZ seeds and exit",
    )
    return p.parse_args()


def _print_summary(config, args, rfluka_bin) -> None:
    from math import prod

    from colorama import Fore, Style
    from colorama import init as colorama_init
    from tabulate import tabulate

    colorama_init(autoreset=True)
    C, M, B, Y, G = Fore.CYAN, Fore.MAGENTA, Fore.BLUE, Fore.YELLOW, Fore.GREEN
    RE = Style.RESET_ALL

    n_combos = prod(len(v) for v in config.grid.parameters.values())
    n_jobs = n_combos * config.grid.runs_per_combo

    rows = [["Field", "Value"]]
    rows.append([f"{C}Input{RE}", f"{M}{config.fluka.input}{RE}"])
    rows.append([f"{C}Output dir{RE}", f"{M}{config.output_dir}{RE}"])
    rows.append([f"{C}Backend{RE}", f"{M}{config.execution.backend}{RE}"])
    rows.append([f"{C}rfluka bin{RE}", f"{M}{rfluka_bin}{RE}"])
    if config.fluka.custom_executable:
        rows.append([f"{C}Custom exe{RE}", f"{M}{config.fluka.custom_executable}{RE}"])
    if config.fluka.primaries:
        rows.append([f"{C}Primaries{RE}", f"{M}{config.fluka.primaries}{RE}"])
    rows.append(["", ""])
    for param, values in config.grid.parameters.items():
        rows.append([f"{B}  {param}{RE}", f"{Y}{', '.join(str(v) for v in values)}{RE}"])
    rows.append(["", ""])
    rows.append([f"{C}Runs / combo{RE}", f"{M}{config.grid.runs_per_combo}{RE}"])
    rows.append([f"{C}Max parallel{RE}", f"{M}{config.execution.max_parallel}{RE}"])
    rows.append([f"{G}Total combos{RE}", f"{G}{n_combos}{RE}"])
    rows.append([f"{G}Total jobs{RE}", f"{G}{n_jobs}{RE}"])
    rows.append([f"{Y}Dry run{RE}", f"{Y}{args.dry_run}{RE}"])

    print(tabulate(rows, headers="firstrow", tablefmt="simple_outline"))

    if not args.dry_run:
        confirm = input("Proceed with launching jobs? (yes/no): ")
        if confirm.strip().lower() not in ("yes", "y"):
            print("Aborted.")
            sys.exit(0)


def _resolve_rfluka(config) -> Path:
    import subprocess

    if config.fluka.rfluka_path:
        return Path(config.fluka.rfluka_path)
    result = subprocess.run(["fluka-config", "--bin"], capture_output=True, text=True, check=True)
    return Path(result.stdout.strip())


def _preflight_workspaces(config: Config, combinations: list[dict], *, reset: bool) -> None:
    output = config.output_dir
    if reset and (
        output.is_symlink() or config.fluka.input.resolve().is_relative_to(output.resolve())
    ):
        raise ValueError(f"Cannot reset a symlink or a directory containing the input: {output}")

    planned: set[Path] = set()
    for params in combinations:
        combo = output / combo_name(params)
        if combo.is_symlink():
            raise ValueError(f"Grid combination cannot be a symlink: {combo}")
        if combo in planned:
            raise FileExistsError(f"Run workspace is repeated: {combo}")
        planned.add(combo)
        if reset or not combo.exists():
            continue
        if not combo.is_dir():
            raise FileExistsError(f"Grid combination is not a directory: {combo}")
        for index in range(1, config.grid.runs_per_combo + 1):
            run_dir = combo / f"run_{index:04d}"
            if run_dir.exists() or run_dir.is_symlink():
                raise FileExistsError(f"Run workspace already exists: {run_dir}")


def _prepare_seeds(output_dir: Path) -> set[int]:
    """Repair existing duplicates once. Each next_seed call reserves its result."""
    used, duplicates = scan_seeds(output_dir)
    for seed, files in sorted(duplicates.items()):
        shared = ", ".join(f"{f.parent.parent.name}/{f.parent.name}" for f in files)
        print(f"[seed] duplicate seed {seed} found in: {shared}")
        for path in files[1:]:
            new = next_seed(used)
            reseed_inp(path, new)
            print(
                f"[seed]   {path.parent.parent.name}/{path.parent.name}: reseeded {seed} -> {new}"
            )
    return used


def _submit_combo(
    params, config, rfluka_bin, args, *, used: set[int] | None = None
) -> tuple[GridSubmissionFailure, ...]:
    name = combo_name(params)
    n_runs = config.grid.runs_per_combo
    failures: list[GridSubmissionFailure] = []

    # Prepare the entire combination before sending its first job.
    if used is None:
        used = _prepare_seeds(config.output_dir)
    prepared = []  # (run_idx, run_name, run_dir, inp_path)
    for i in range(1, n_runs + 1):
        run_name = f"run_{i:04d}"
        run_dir = create_run_workspace(config.output_dir, name, i)
        seed = next_seed(used)
        inp_path = run_dir / f"simulation_{i:04d}.inp"
        patch_inp(config.fluka.input, inp_path, params, seed, config.fluka.primaries)
        prepared.append((i, run_name, run_dir, inp_path))

    submitted = 0
    for i, run_name, run_dir, inp_path in prepared:
        try:
            job_id = queue_adapter.submit_run(
                backend_name=config.execution.backend,
                config=config,
                run_dir=run_dir,
                inp_filename=inp_path.name,
                iteration=i,
                fluka_bin=str(rfluka_bin),
                dry_run=args.dry_run,
            )
        except (OSError, RuntimeError) as error:
            failures.append(GridSubmissionFailure(name, i, run_name, error))
            continue
        submitted += 1
        print(f"[{config.execution.backend}] {name}/{run_name}: {job_id}")
        if not args.dry_run:
            try:
                record_job(
                    manifest_path_for(config.output_dir),
                    Job(
                        combo=name,
                        run_idx=i,
                        run_name=run_name,
                        run_dir=str(run_dir),
                        backend=config.execution.backend,
                        job_id=parse_job_id(config.execution.backend, job_id),
                        input_file=inp_path.name,
                        submitted_at=datetime.now(timezone.utc).isoformat(),
                        extra=manifest_extra(
                            config.execution.backend, config, run_dir, inp_path.name
                        ),
                    ),
                )
            except (OSError, ValueError) as error:
                failure = RuntimeError(f"submitted but manifest recording failed: {error}")
                failures.append(GridSubmissionFailure(name, i, run_name, failure))

    action = "Prepared" if args.dry_run else "Submitted"
    print(f"{action} {name}: {submitted}/{n_runs} runs via {config.execution.backend}.")
    return tuple(failures)


def run_config(config, *, dry_run: bool = False, reset: bool = False) -> None:
    """Run the grid submission for an already-loaded, validated `Config`.

    This is the reusable seam for other entrypoints (e.g. `fluka.cli.grid`)
    that already have a `Config` object and don't want to go through argv.
    """
    queue_adapter.validate_execution_config(config, dry_run=dry_run)
    validate_grid(config)
    combinations = generate_combinations(config.grid.parameters)
    _preflight_workspaces(config, combinations, reset=reset)

    from types import SimpleNamespace

    args = SimpleNamespace(dry_run=dry_run)

    rfluka_bin = _resolve_rfluka(config)
    _print_summary(config, args, rfluka_bin)

    if reset and config.output_dir.exists():
        import shutil

        confirm = input(f"Delete {config.output_dir} and all contents? [yes/N] ")
        if confirm.strip().lower() not in ("yes", "y"):
            print("Aborted.")
            sys.exit(0)
        shutil.rmtree(config.output_dir)
        print(f"Deleted {config.output_dir}")

    config.output_dir.mkdir(parents=True, exist_ok=True)

    if config.execution.backend == "ts" and not dry_run:
        _set_ts_slots(config.execution.max_parallel)

    failures: list[GridSubmissionFailure] = []
    used = _prepare_seeds(config.output_dir)
    for params in combinations:
        failures.extend(_submit_combo(params, config, rfluka_bin, args, used=used))

    if failures:
        raise GridSubmissionBatchError(tuple(failures))


def main() -> None:
    args = _parse_args()

    config = load_config(resolve(args.config, "grid"))
    validate_config(config)

    if args.check_seeds:
        dups = find_duplicate_seeds(config.output_dir)
        if dups:
            for seed, files in sorted(dups.items()):
                shared = ", ".join(f"{f.parent.parent.name}/{f.parent.name}" for f in files)
                print(f"duplicate seed {seed}: {shared}")
            sys.exit(f"{len(dups)} duplicate seed(s) found in {config.output_dir}")
        print(f"No duplicate seeds in {config.output_dir}")
        return

    run_config(config, dry_run=args.dry_run, reset=args.reset)


if __name__ == "__main__":
    main()
