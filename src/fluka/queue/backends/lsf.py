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

_DEFAULT_QUEUE = "normal"
_MAX_TIME = "4-00:00:00"

_MAX_TIME_SECONDS = parse_time_to_seconds(_MAX_TIME)

_SCRIPT_TEMPLATE = Template("""\
#!/bin/bash

JOB_DIR=$job_dir

cd "$$JOB_DIR"

echo
echo Launching FLUKA run...
$fluka_command
rc=$$?
echo "FLUKA_STATUS rc=$$rc" > "$$JOB_DIR/.fluka_status"
exit "$$rc"
""")


class LSFBackend(QueueBackend):
    supported_resource_keys = frozenset({"queue", "mem", "ntasks", "time"})

    def add_args(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "-q",
            "--queue",
            type=str,
            default=_DEFAULT_QUEUE,
            help=f"Coda LSF su cui inviare i job (default: {_DEFAULT_QUEUE})",
        )
        parser.add_argument(
            "-m",
            "--mem",
            type=str,
            default="1500",
            help="Limite di memoria richiesta in MB (usato in rusage e select, default: 1500)",
        )
        parser.add_argument(
            "-t",
            "--ntasks",
            type=int,
            default=1,
            help="Numero di slot LSF richiesti per job (-n), default: 1",
        )
        parser.add_argument(
            "-T",
            "--time",
            type=str,
            default="1-00:00:00",
            help="Limite di tempo nel formato D-HH:MM:SS, max 4-00:00:00 (default: 1-00:00:00)",
        )

    def validate(self, args: "SubmissionConfig") -> None:
        validate_safe_text("lsf", "queue", args.queue)
        validate_positive_memory("lsf", "mem", args.mem)
        validate_positive_int("lsf", "ntasks", args.ntasks)
        if not isinstance(args.time, str):
            raise ValueError(f"lsf: invalid time={args.time!r}; expected D-HH:MM:SS")
        try:
            seconds = parse_time_to_seconds(args.time)
        except ValueError as error:
            raise ValueError(f"lsf: invalid time={args.time!r}; expected D-HH:MM:SS") from error
        if seconds <= 0 or seconds > _MAX_TIME_SECONDS:
            raise ValueError(
                f"lsf: invalid time={args.time!r}; expected positive and <= {_MAX_TIME}"
            )

    def generate_script(self, job_info: JobInfo, job_dir: str, args: "SubmissionConfig") -> str:
        fluka_parts = [str(Path(job_info.fluka_path) / "rfluka"), "-M", "1"]
        if job_info.use_dpm:
            fluka_parts.append("-d")
        elif job_info.custom_exe is not None:
            fluka_parts.extend(["-e", job_info.custom_exe])

        input_path = Path(job_info.input_file)
        if not input_path.is_absolute():
            input_path = Path(job_dir) / input_path
        fluka_parts.append(str(input_path))

        content = _SCRIPT_TEMPLATE.substitute(
            fluka_command=shlex.join(fluka_parts),
            job_dir=shlex.quote(job_dir),
        )
        script_path = os.path.join(job_dir, f"job_{job_info.iteration:04d}.sh")
        with open(script_path, "w") as f:
            f.write(content)
        os.chmod(script_path, 0o755)
        return script_path

    def submit(self, script_path: str | None, job_info: JobInfo, args: "SubmissionConfig") -> str:
        if script_path is None:
            raise RuntimeError("LSFBackend requires a script file (script_path cannot be None)")
        script = Path(script_path)
        job_dir = script.parent if script.is_absolute() else Path.cwd() / script.parent
        command = [
            "bsub",
            "-J",
            job_info.input_file,
            "-n",
            str(args.ntasks),
            "-R",
            f"select[mem>{args.mem}]rusage[mem={args.mem}]",
            "-W",
            str(args.time),
            "-o",
            str(job_dir / "%J.out"),
            "-e",
            str(job_dir / "%J.err"),
            "-q",
            str(args.queue),
        ]
        if args.dry_run:
            return f"[dry run] {shlex.join(command)} < {shlex.quote(script_path)}"
        with open(script_path) as script_file:
            result = subprocess.run(command, stdin=script_file, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip())
        return result.stdout.strip()

    def table_rows(
        self, args: "SubmissionConfig", fluka_path: str, fluka_folder: str
    ) -> list[list[str]]:
        C = COLORS
        return [
            ["-q", f"{C['M']}Queue{C['RE']}", f"{C['M']}{args.queue}{C['RE']}"],
            ["-m", f"{C['C']}Memoria (MB){C['RE']}", f"{C['C']}{args.mem}{C['RE']}"],
            ["-t", f"{C['C']}N. task{C['RE']}", f"{C['C']}{args.ntasks}{C['RE']}"],
            ["-T", f"{C['C']}Time limit{C['RE']}", f"{C['C']}{args.time}{C['RE']}"],
            [" ", f"{C['B']}FLUKA bin{C['RE']}", f"{C['B']}{fluka_path}{C['RE']}"],
            [" ", f"{C['B']}FLUKA folder{C['RE']}", f"{C['B']}{fluka_folder}{C['RE']}"],
        ]

    def manifest_extra(
        self, job_info: JobInfo, job_dir: str | Path, args: "SubmissionConfig"
    ) -> dict[str, object]:
        return {"job_dir": str(job_dir)}

    def set_priority_queue(self, args: "SubmissionConfig", queue_name: str) -> None:
        args.queue = queue_name

    def _sentinel_path(self, job):
        from pathlib import Path

        return Path(job.run_dir) / ".fluka_status"

    def _queue_state(self, job):
        from fluka.run.status import PENDING, RUNNING

        try:
            r = subprocess.run(
                ["bjobs", "-noheader", "-o", "stat", job.job_id], capture_output=True, text=True
            )
        except (FileNotFoundError, OSError):
            # bjobs not installed on this host; fall back to sentinel-based state.
            return None
        if r.returncode != 0:
            return None
        stat = r.stdout.strip().upper()
        if stat.startswith("PEND"):
            return PENDING
        if stat.startswith("RUN"):
            return RUNNING
        return None
