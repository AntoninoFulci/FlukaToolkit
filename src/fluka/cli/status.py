from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from tabulate import tabulate

from fluka.cli._common import cli_errors
from fluka.queue.backends.registry import new_backends
from fluka.run import status as S
from fluka.run.manifest import load_manifest, manifest_path_for
from fluka.run.orchestrator import analyze_phase
from fluka.run.simconfig import result_directory
from fluka.run.status import all_terminal, resolve_all, summary_counts


def _output_dir(cfg_path) -> Path:
    path = Path(cfg_path)
    return path if path.is_dir() else result_directory(path)


def build_status(cfg_path) -> list[S.JobStatus]:
    out_dir = _output_dir(cfg_path)
    jobs = load_manifest(manifest_path_for(out_dir))
    if not jobs:
        print(
            f"no jobs recorded for {out_dir}; run fluka-grid or fluka-submit first",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return resolve_all(jobs, new_backends())


def render_table(statuses) -> str:
    rows = [[s.job.combo, s.job.run_name, s.job.backend, s.state, s.detail] for s in statuses]
    table = tabulate(rows, headers=["combo", "run", "backend", "state", "detail"])
    counts = summary_counts(statuses)
    summary = "  ".join(f"{k}={v}" for k, v in counts.items() if v)
    return f"{table}\n\n{summary}"


def _emit(statuses, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(
                [
                    {
                        "combo": s.job.combo,
                        "run": s.job.run_name,
                        "backend": s.job.backend,
                        "state": s.state,
                        "detail": s.detail,
                    }
                    for s in statuses
                ]
            )
        )
    else:
        print(render_table(statuses))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Report FLUKA job status")
    ap.add_argument("config", type=Path, help="sim.yaml or actual output directory")
    ap.add_argument(
        "--watch",
        nargs="?",
        const=15,
        type=int,
        default=None,
        metavar="SEC",
        help="poll every SEC seconds until all jobs finish",
    )
    ap.add_argument(
        "--collect", action="store_true", help="when all jobs are DONE, run collect+analyze"
    )
    ap.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    args = ap.parse_args(argv)

    if args.watch is not None and args.watch <= 0:
        ap.error("--watch interval must be positive")
    if args.collect and args.config.is_dir():
        ap.error("--collect requires a simulation YAML file")

    with cli_errors():
        while True:
            statuses = build_status(args.config)
            _emit(statuses, args.json)
            if args.watch is None or all_terminal(statuses):
                break
            time.sleep(args.watch)

        if not args.collect:
            return
        if not all_terminal(statuses):
            print("jobs still pending; nothing to collect yet", file=sys.stderr)
            return
        failed = [s for s in statuses if s.state == S.FAIL]
        if failed:
            names = ", ".join(f"{s.job.combo}/{s.job.run_name}" for s in failed)
            print(f"refusing to collect: failed jobs: {names}", file=sys.stderr)
            raise SystemExit(1)
        analyze_phase(args.config)


if __name__ == "__main__":
    main()
