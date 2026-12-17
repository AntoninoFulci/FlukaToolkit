import shlex
import shutil
import subprocess
from argparse import ArgumentParser
from pathlib import Path
from typing import TYPE_CHECKING

from fluka.queue.backends.base import JobInfo, QueueBackend, validate_positive_int
from fluka.queue.core.display import COLORS

if TYPE_CHECKING:
    from fluka.queue.core.config import SubmissionConfig


def task_spooler_command() -> str:
    """Prefer Debian's tsp when installed, since ts there can be a timestamp filter."""
    return "tsp" if shutil.which("tsp") else "ts"


def _run_ts(cmd: list[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"{cmd[0]} exited with {result.returncode}")
    return result.stdout.strip() or result.stderr.strip()


def set_ts_slots(max_parallel: int) -> None:
    validate_positive_int("ts", "max_parallel", max_parallel)
    _run_ts([task_spooler_command(), "-S", str(max_parallel)])


class TSBackend(QueueBackend):
    supported_resource_keys = frozenset()

    def add_args(self, parser: ArgumentParser) -> None:
        pass

    def validate(self, args: "SubmissionConfig") -> None:
        pass

    def generate_script(self, job_info: JobInfo, job_dir: str, args: "SubmissionConfig") -> None:
        return None

    def submit(self, script_path: str | None, job_info: JobInfo, args: "SubmissionConfig") -> str:
        input_path = Path(job_info.input_file)
        fluka_parts = job_info.command_args(
            input_path.name if input_path.is_absolute() else job_info.input_file
        )
        fluka_cmd = shlex.join(fluka_parts)
        if input_path.is_absolute():
            fluka_cmd = f"cd {shlex.quote(str(input_path.parent))} || exit 1; {fluka_cmd}"
        wrapped = (
            f"{fluka_cmd}; rc=$?; "
            'echo "FLUKA_STATUS rc=$rc" > ./.fluka_status || exit 1; exit "$rc"'
        )
        cmd_list = [task_spooler_command(), "bash", "-c", wrapped]

        if args.dry_run:
            return f"[dry run] {' '.join(cmd_list)}"
        return _run_ts(cmd_list)

    def _sentinel_path(self, job):
        return Path(job.run_dir) / ".fluka_status"

    def _queue_state(self, job):
        from fluka.run.status import PENDING, RUNNING

        try:
            state = _run_ts([task_spooler_command(), "-s", job.job_id]).lower()
        except (OSError, RuntimeError):
            return None
        if state in ("queued", "allocating"):
            return PENDING
        if state == "running":
            return RUNNING
        return None

    def table_rows(
        self, args: "SubmissionConfig", fluka_path: str, fluka_folder: str
    ) -> list[list[str]]:
        C = COLORS
        return [
            [" ", f"{C['B']}FLUKA bin{C['RE']}", f"{C['B']}{fluka_path}{C['RE']}"],
            [" ", f"{C['B']}FLUKA folder{C['RE']}", f"{C['B']}{fluka_folder}{C['RE']}"],
        ]

    def set_priority_queue(self, args: "SubmissionConfig", queue_name: str) -> None:
        # Task Spooler non ha concetto di coda/partizione; l'override viene ignorato.
        import logging as _logging

        _logging.warning("TSBackend: benchmark_priority_queue ignorato (nessun concetto di coda).")
