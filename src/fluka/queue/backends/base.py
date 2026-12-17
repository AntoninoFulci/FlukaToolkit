import re as _re
from abc import ABC, abstractmethod
from argparse import ArgumentParser
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path as _Path
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from fluka.queue.core.config import SubmissionConfig

_SENTINEL_RE = _re.compile(r"FLUKA_STATUS rc=(-?\d+)")

SCHEDULER_RESOURCE_KEYS = frozenset(
    {
        "queue",
        "mem",
        "ntasks",
        "nodes",
        "time",
        "gres",
        "farm_out",
        "ncpu",
        "disk",
        "condor_max_runtime",
        "transfer_files",
        "stdout",
        "stderr",
        "log",
    }
)


def _resource_error(backend: str, field: str, value: object, expected: str) -> ValueError:
    return ValueError(f"{backend}: invalid {field}={value!r}; expected {expected}")


def validate_positive_int(backend: str, field: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _resource_error(backend, field, value, "a positive integer")


def validate_positive_memory(backend: str, field: str, value: object) -> None:
    if isinstance(value, bool):
        raise _resource_error(backend, field, value, "positive decimal MB")
    text = str(value)
    if not text.isdecimal() or int(text) <= 0:
        raise _resource_error(backend, field, value, "positive decimal MB")


def validate_safe_text(backend: str, field: str, value: object) -> None:
    if (
        not isinstance(value, str)
        or not value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise _resource_error(backend, field, value, "non-empty text without control characters")


def read_sentinel(path) -> tuple[bool, int] | None:
    """Parse a 'FLUKA_STATUS rc=N' sentinel file. Return (True, rc) or None."""
    if path is None:
        return None
    try:
        m = _SENTINEL_RE.fullmatch(_Path(path).read_text().strip())
        return (True, int(m.group(1))) if m else None
    except (OSError, ValueError):
        # A missing, unreadable or incomplete marker cannot establish success.
        return None


@dataclass
class JobInfo:
    input_file: str
    iteration: int
    fluka_path: str
    custom_exe: str | None
    use_dpm: bool = False

    def command_args(self, input_file: str) -> list[str]:
        """Build FLUKA argv; each backend owns its input-path resolution."""
        command = [str(_Path(self.fluka_path) / "rfluka"), "-M", "1"]
        if self.use_dpm:
            command.append("-d")
        elif self.custom_exe is not None:
            command.extend(["-e", self.custom_exe])
        command.append(input_file)
        return command


class QueueBackend(ABC):
    supported_resource_keys: ClassVar[frozenset[str]] = frozenset()

    def validate_resource_keys(self, backend_name: str, configured_keys: Collection[str]) -> None:
        unsupported = sorted(set(configured_keys) - self.supported_resource_keys)
        if unsupported:
            joined = ", ".join(unsupported)
            raise ValueError(f"{backend_name}: unsupported resource key(s): {joined}")

    def manifest_extra(
        self,
        job_info: JobInfo,
        job_dir: str | _Path,
        args: "SubmissionConfig",
    ) -> dict[str, object]:
        return {}

    def job_state(self, job, args=None) -> tuple[str, str]:
        from fluka.run.status import DONE, FAIL, PENDING, RUNNING, UNKNOWN  # noqa: F401

        qs = self._queue_state(job)
        if qs is not None:
            return qs, "in queue"
        sent = read_sentinel(self._sentinel_path(job))
        if sent is None:
            return UNKNOWN, "not in queue, no sentinel"
        _, rc = sent
        return (DONE, f"rc={rc}") if rc == 0 else (FAIL, f"rc={rc}")

    def _queue_state(self, job):
        return None

    def _sentinel_path(self, job):
        return None

    @abstractmethod
    def add_args(self, parser: ArgumentParser) -> None:
        """Aggiunge gli argomenti specifici del backend al subparser."""

    @abstractmethod
    def validate(self, args: "SubmissionConfig") -> None:
        """Valida gli argomenti. Lancia ValueError se non validi."""

    @abstractmethod
    def generate_script(
        self, job_info: JobInfo, job_dir: str, args: "SubmissionConfig"
    ) -> str | None:
        """Genera lo script di job. Restituisce il path o None (es. Task Spooler)."""

    @abstractmethod
    def submit(self, script_path: str | None, job_info: JobInfo, args: "SubmissionConfig") -> str:
        """Invia il job. Restituisce una stringa descrittiva (job ID, ecc.)."""

    @abstractmethod
    def table_rows(
        self, args: "SubmissionConfig", fluka_path: str, fluka_folder: str
    ) -> list[list[str]]:
        """Restituisce le righe specifiche del backend per la tabella di riepilogo."""

    @abstractmethod
    def set_priority_queue(self, args: "SubmissionConfig", queue_name: str) -> None:
        """Sovrascrive il campo queue/partition in args per la modalita' benchmark rapida."""
