import getpass
import os
import shlex
import subprocess
from argparse import ArgumentParser
from pathlib import Path
from string import Template
from typing import TYPE_CHECKING

from fluka.queue.backends.base import (
    JobInfo,
    QueueBackend,
    validate_positive_int,
    validate_positive_memory,
    validate_safe_text,
)
from fluka.queue.core.display import COLORS
from fluka.queue.core.utils import parse_time_to_seconds

if TYPE_CHECKING:
    from fluka.queue.core.config import SubmissionConfig

_DEFAULT_QUEUE = "production"
_MAX_TIME = "4-00:00:00"

_MAX_TIME_SECONDS = parse_time_to_seconds(_MAX_TIME)

_SCRIPT_TEMPLATE = Template("""\
#!/bin/bash

FARM_OUT=$farm_out
JOB_DIR=$job_dir
STATUS="$$FARM_OUT/$$USER/$$SLURM_JOB_NAME-$$SLURM_JOB_ID.fluka_status"

finish() {
    local rc=$$?
    echo "FLUKA_STATUS rc=$$rc" > "$$STATUS" || exit 1
    exit "$$rc"
}
trap finish EXIT

# Isolate this run even if the scheduler's scratch directory is shared.
SCRATCH=$${SLURM_TMPDIR:-/scratch/slurm/$$SLURM_JOB_ID}
WORK_DIR=$$(mktemp -d "$$SCRATCH/fluka.XXXXXXXX") || exit 1
cd "$$WORK_DIR" || exit 1

# Mirror FLUKA diagnostics while the job runs.
while true; do
    cp fluka_*/*.err "$$FARM_OUT/$$USER/$$SLURM_JOB_NAME-$$SLURM_JOB_ID-live.err" 2>/dev/null
    sleep 30
done > /dev/null 2>&1 &
WATCHER_PID=$$!

echo
echo Launching FLUKA run...
$fluka_command
rc=$$?
kill $$WATCHER_PID 2>/dev/null

# ROOT is optional. RESNUCLEi analysis also needs raw units such as sim001_fort.21.
shopt -s nullglob
for file in ./*.root ./*.rnc ./*.[0-9]*; do
    [[ -f "$$file" && ! -L "$$file" ]] || continue
    # mv -n may report success when it skipped an existing destination.
    if ! mv -n "$$file" "$$JOB_DIR/" || [[ -e "$$file" ]]; then
        echo "Cannot transfer $$file to $$JOB_DIR" >&2
        if (( rc == 0 )); then rc=1; fi
    fi
done
exit "$$rc"
""")


class SlurmBackend(QueueBackend):
    supported_resource_keys = frozenset(
        {"queue", "mem", "ntasks", "nodes", "time", "gres", "farm_out"}
    )

    def add_args(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "-q",
            "--queue",
            type=str,
            default=_DEFAULT_QUEUE,
            help=f"Partizione SLURM su cui inviare i job (default: {_DEFAULT_QUEUE})",
        )
        parser.add_argument(
            "-m",
            "--mem",
            type=str,
            default="1500",
            help="Memoria richiesta per nodo in MB (default: 1500)",
        )
        parser.add_argument(
            "-t",
            "--ntasks",
            type=int,
            default=1,
            help="Numero di task SLURM per job, corrisponde a --ntasks (default: 1)",
        )
        parser.add_argument(
            "-o",
            "--nodes",
            type=int,
            default=1,
            help="Numero di nodi richiesti per job, corrisponde a --nodes (default: 1)",
        )
        parser.add_argument(
            "-T",
            "--time",
            type=str,
            default="1-00:00:00",
            help="Limite di tempo massimo nel formato D-HH:MM:SS, max 4-00:00:00 "
            "(default: 1-00:00:00)",
        )
        parser.add_argument(
            "-g",
            "--gres",
            type=str,
            default="disk:1G",
            help="Risorse generiche SLURM (--gres), es. disk:2G o gpu:1 (default: disk:1G)",
        )
        parser.add_argument(
            "--farm-out",
            dest="farm_out",
            type=str,
            default="/farm_out",
            help="Directory accessibile dove finiscono out/err/sentinel (default: /farm_out)",
        )

    def validate(self, args: "SubmissionConfig") -> None:
        validate_safe_text("slurm", "queue", args.queue)
        validate_positive_memory("slurm", "mem", args.mem)
        validate_positive_int("slurm", "ntasks", args.ntasks)
        validate_positive_int("slurm", "nodes", args.nodes)
        validate_safe_text("slurm", "gres", args.gres)
        validate_safe_text("slurm", "farm_out", args.farm_out)
        if not isinstance(args.time, str):
            raise ValueError(f"slurm: invalid time={args.time!r}; expected D-HH:MM:SS")
        try:
            seconds = parse_time_to_seconds(args.time)
        except ValueError as error:
            raise ValueError(f"slurm: invalid time={args.time!r}; expected D-HH:MM:SS") from error
        if seconds <= 0 or seconds > _MAX_TIME_SECONDS:
            raise ValueError(
                f"slurm: invalid time={args.time!r}; expected positive and <= {_MAX_TIME}"
            )

    def generate_script(self, job_info: JobInfo, job_dir: str, args: "SubmissionConfig") -> str:

        input_path = Path(job_info.input_file)
        if not input_path.is_absolute():
            input_path = Path(job_dir) / input_path
        fluka_parts = job_info.command_args(str(input_path))

        content = _SCRIPT_TEMPLATE.substitute(
            fluka_command=shlex.join(fluka_parts),
            job_dir=shlex.quote(job_dir),
            farm_out=shlex.quote(args.farm_out),
        )
        script_path = os.path.join(job_dir, f"job_{job_info.iteration:04d}.sh")
        with open(script_path, "w") as f:
            f.write(content)
        os.chmod(script_path, 0o755)
        return script_path

    def submit(self, script_path: str | None, job_info: JobInfo, args: "SubmissionConfig") -> str:
        if script_path is None:
            raise RuntimeError("SlurmBackend requires a script file (script_path cannot be None)")
        output_path = str(Path(args.farm_out) / "%u/%x-%j-%N.out")
        error_path = str(Path(args.farm_out) / "%u/%x-%j-%N.err")
        command = [
            "sbatch",
            f"--job-name={job_info.input_file}",
            f"--nodes={args.nodes}",
            f"--mem={args.mem}",
            f"--ntasks={args.ntasks}",
            f"--time={args.time}",
            f"--gres={args.gres}",
            f"--output={output_path}",
            f"--error={error_path}",
            f"--partition={args.queue}",
            script_path,
        ]
        if args.dry_run:
            return f"[dry run] {shlex.join(command)}"
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip())
        return result.stdout.strip()

    def table_rows(
        self, args: "SubmissionConfig", fluka_path: str, fluka_folder: str
    ) -> list[list[str]]:
        C = COLORS
        return [
            ["-q", f"{C['M']}Partizione{C['RE']}", f"{C['M']}{args.queue}{C['RE']}"],
            ["-m", f"{C['C']}Memoria (MB){C['RE']}", f"{C['C']}{args.mem}{C['RE']}"],
            ["-t", f"{C['C']}N. task{C['RE']}", f"{C['C']}{args.ntasks}{C['RE']}"],
            ["-o", f"{C['C']}N. nodi{C['RE']}", f"{C['C']}{args.nodes}{C['RE']}"],
            ["-T", f"{C['C']}Time limit{C['RE']}", f"{C['C']}{args.time}{C['RE']}"],
            ["-g", f"{C['C']}GRES{C['RE']}", f"{C['C']}{args.gres}{C['RE']}"],
            [" ", f"{C['B']}FLUKA bin{C['RE']}", f"{C['B']}{fluka_path}{C['RE']}"],
            [" ", f"{C['B']}FLUKA folder{C['RE']}", f"{C['B']}{fluka_folder}{C['RE']}"],
        ]

    def manifest_extra(
        self, job_info: JobInfo, job_dir: str | Path, args: "SubmissionConfig"
    ) -> dict[str, object]:
        return {
            "farm_out": args.farm_out,
            "user": getpass.getuser(),
            "job_name": Path(job_info.input_file).name,
        }

    def set_priority_queue(self, args: "SubmissionConfig", queue_name: str) -> None:
        args.queue = queue_name

    def _sentinel_path(self, job):
        e = job.extra
        if not all(isinstance(e.get(k), str) and e[k] for k in ("farm_out", "user", "job_name")):
            raise ValueError(f"Missing Slurm status metadata for job {job.job_id}")
        return Path(e["farm_out"]) / e["user"] / f"{e['job_name']}-{job.job_id}.fluka_status"

    def _queue_state(self, job):
        from fluka.run.status import PENDING, RUNNING

        try:
            r = subprocess.run(
                ["squeue", "-j", job.job_id, "-h", "-o", "%t"], capture_output=True, text=True
            )
        except (FileNotFoundError, OSError):
            # squeue not installed on this host; fall back to sentinel-based state.
            return None
        if r.returncode != 0:
            return None
        code = r.stdout.strip()
        if not code:
            return None
        if code == "PD":
            return PENDING
        return RUNNING
