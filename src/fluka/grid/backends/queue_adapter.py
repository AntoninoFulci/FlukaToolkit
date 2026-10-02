from __future__ import annotations

import getpass
from pathlib import Path

# FlukaQueueSub (installed via submodule, editable)
from fluka.queue.backends.base import JobInfo, QueueBackend
from fluka.queue.backends.registry import BACKEND_TYPES
from fluka.queue.core.config import SubmissionConfig

_DEFAULT_QUEUE = {"slurm": "production", "lsf": "normal", "condor": "vanilla"}


def _build_submission_config(backend_name: str, config, dry_run: bool) -> SubmissionConfig:
    if backend_name not in BACKEND_TYPES:
        raise ValueError(f"Unknown backend: {backend_name!r}")
    ex = config.execution
    queue = ex.queue or _DEFAULT_QUEUE.get(backend_name)
    configured: frozenset[str] = getattr(ex, "configured_resources", frozenset())
    if backend_name == "condor":
        if "condor_max_runtime" in configured:
            time = ex.condor_max_runtime
        elif "time" in configured:
            time = ex.time
        else:
            time = 86400
    else:
        time = ex.time
    return SubmissionConfig(
        backend=backend_name,
        input=str(getattr(config.fluka, "input", "")),
        njobs=1,
        custom_exe=config.fluka.custom_executable,
        use_dpm=bool(getattr(config.fluka, "use_dpm", False)),
        dry_run=dry_run,
        queue=queue,
        mem=ex.mem,
        ntasks=ex.ntasks,
        nodes=ex.nodes,
        time=time,
        gres=ex.gres,
        farm_out=ex.farm_out,
        ncpu=ex.ncpu,
        disk=ex.disk,
        transfer_files=getattr(ex, "transfer_files", "yes"),
        stdout=getattr(ex, "stdout", "job_$(Cluster)_$(Process).out"),
        stderr=getattr(ex, "stderr", "job_$(Cluster)_$(Process).err"),
        log=getattr(ex, "log", "job_$(Cluster)_$(Process).log"),
    )


def _validated_backend_config(
    backend_name: str, config, dry_run: bool
) -> tuple[QueueBackend, SubmissionConfig]:
    if backend_name not in BACKEND_TYPES:
        raise ValueError(f"Unknown backend: {backend_name!r}")
    backend = BACKEND_TYPES[backend_name]()
    backend.validate_resource_keys(
        backend_name,
        getattr(config.execution, "configured_resources", frozenset()),
    )
    submission = _build_submission_config(backend_name, config, dry_run)
    backend.validate(submission)
    return backend, submission


def validate_execution_config(config, *, dry_run: bool = False) -> None:
    """Validate selected grid backend without filesystem or scheduler side effects."""
    _validated_backend_config(config.execution.backend, config, dry_run)


def manifest_extra(backend_name: str, config, run_dir, input_file) -> dict:
    """Build the per-backend `extra` payload stored in the run manifest."""
    if backend_name == "slurm":
        return {
            "farm_out": config.execution.farm_out,
            "user": getpass.getuser(),
            "job_name": input_file,
        }
    if backend_name == "lsf":
        return {"job_dir": str(run_dir)}
    if backend_name == "condor":
        submission = _build_submission_config(backend_name, config, dry_run=False)
        return {
            "output": submission.stdout,
            "error": submission.stderr,
            "log": submission.log,
        }
    return {}


def submit_run(
    backend_name: str,
    config,
    run_dir: Path,
    inp_filename: str,
    iteration: int,
    fluka_bin: str,
    dry_run: bool,
) -> str:
    """Submit one run via a FlukaQueueSub backend. Returns the job-id string."""
    backend, submission = _validated_backend_config(backend_name, config, dry_run)

    if backend_name == "ts":
        # TSBackend emits a command-local `cd` for absolute input paths.
        job_info = JobInfo(
            input_file=str((Path(run_dir) / inp_filename).resolve()),
            iteration=iteration,
            fluka_path=fluka_bin,
            custom_exe=config.fluka.custom_executable,
            use_dpm=config.fluka.use_dpm,
        )
        return backend.submit(None, job_info, submission)

    job_info = JobInfo(
        input_file=inp_filename,
        iteration=iteration,
        fluka_path=fluka_bin,
        custom_exe=config.fluka.custom_executable,
        use_dpm=config.fluka.use_dpm,
    )
    script_path = backend.generate_script(job_info, str(Path(run_dir).resolve()), submission)
    return backend.submit(script_path, job_info, submission)
