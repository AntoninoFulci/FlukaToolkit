from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile


@dataclass
class Job:
    combo: str
    run_idx: int
    run_name: str
    run_dir: str
    backend: str
    job_id: str
    input_file: str
    submitted_at: str
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if isinstance(self.run_dir, Path):
            self.run_dir = str(self.run_dir)
        if type(self.run_idx) is not int or self.run_idx < 1:
            raise ValueError("run_idx must be a positive integer")
        if not isinstance(self.extra, dict):
            raise ValueError("extra must be an object")
        for key in (
            "combo",
            "run_name",
            "run_dir",
            "backend",
            "job_id",
            "input_file",
            "submitted_at",
        ):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"{key} must be a non-empty string")


def manifest_path_for(output_dir: str | Path) -> Path:
    return Path(output_dir) / ".fluka_manifest.json"


def load_manifest(manifest_path: str | Path) -> list[Job]:
    p = Path(manifest_path)
    try:
        data = json.loads(p.read_text())
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid manifest format in {p}: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError(f"Invalid manifest format in {p}: expected a jobs list")
    jobs = []
    for entry in data["jobs"]:
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid manifest format in {p}: expected a job object")
        try:
            jobs.append(Job(**entry))
        except (TypeError, ValueError) as error:
            raise ValueError(f"Invalid manifest format in {p}: {error}") from error
    return jobs


def record_job(manifest_path: str | Path, job: Job) -> None:
    import fcntl

    p = Path(manifest_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # Lock a stable sibling: replacing the manifest changes its inode, so
    # a lock on the manifest itself would let writers lose each other's jobs.
    with p.with_name(p.name + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        jobs = load_manifest(p)
        jobs.append(job)
        _write_manifest(p, jobs)


def _write_manifest(p: Path, jobs: list[Job]) -> None:
    # Publish a complete snapshot. A concurrent status reader must never see
    # a truncated manifest, even when the filesystem runs out of space.
    payload = json.dumps({"jobs": [vars(j) for j in jobs]}, separators=(",", ":"))
    stream = NamedTemporaryFile(mode="w", dir=p.parent, prefix=p.name, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(payload)
        temp.replace(p)
    finally:
        temp.unlink(missing_ok=True)


_ID_PATTERNS = {
    "slurm": re.compile(r"Submitted batch job (\d+)"),
    "lsf": re.compile(r"Job <(\d+)>"),
    "condor": re.compile(r"cluster (\d+)"),
    "ts": re.compile(r"^(\d+)$"),
}


def parse_job_id(backend: str, submit_stdout: str) -> str:
    s = (submit_stdout or "").strip()
    pat = _ID_PATTERNS.get(backend)
    if pat:
        m = pat.search(s)
        if m:
            return m.group(1)
    return s
