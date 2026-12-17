import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from fluka.queue.backends.base import JobInfo, QueueBackend
from fluka.queue.backends.registry import new_backends
from fluka.queue.backends.ts import set_ts_slots
from fluka.queue.core import filesystem, fluka
from fluka.queue.core.config import SubmissionConfig
from fluka.run.manifest import Job, manifest_path_for, parse_job_id, record_job


@dataclass(frozen=True, slots=True)
class PreparedJob:
    iteration: int
    job_dir: Path
    job_info: JobInfo


@dataclass(frozen=True, slots=True)
class SubmissionFailure:
    iteration: int
    error: RuntimeError | OSError


@dataclass(frozen=True, slots=True)
class SubmissionSummary:
    results: tuple[tuple[int, str], ...]
    failures: tuple[SubmissionFailure, ...] = ()


class SubmissionBatchError(RuntimeError):
    def __init__(self, summary: SubmissionSummary):
        self.summary = summary
        self.failures = summary.failures
        super().__init__(f"{len(self.failures)} job submission(s) failed")


class ManifestRecordError(RuntimeError):
    pass


def _record_success(
    config: SubmissionConfig,
    job: PreparedJob,
    backend: QueueBackend,
    result: str,
) -> None:
    try:
        extra = backend.manifest_extra(job.job_info, job.job_dir, config)
        manifest_job = Job(
            combo=Path(config.input).stem,
            run_idx=job.iteration,
            run_name=job.job_dir.name,
            run_dir=str(job.job_dir),
            backend=config.backend,
            job_id=parse_job_id(config.backend, result),
            input_file=Path(job.job_info.input_file).name,
            submitted_at=datetime.now(timezone.utc).isoformat(),
            extra=extra,
        )
        record_job(manifest_path_for(job.job_dir.parent), manifest_job)
    except (OSError, ValueError) as error:
        raise ManifestRecordError(
            f"job {job.iteration}: submitted but manifest recording failed: {error}"
        ) from error


def prepare_jobs(config: SubmissionConfig, fluka_path: str) -> list[PreparedJob]:
    if config.custom_exe is not None and not os.path.isfile(config.custom_exe):
        raise FileNotFoundError(f"Custom exe non trovato: {config.custom_exe}")
    source = Path(config.input)
    fluka.patch_cards(source.read_text(), 1, config.nprim, source=source)
    base_name = source.stem
    output_dir = Path(filesystem.setup_output_dir(base_name, config.output_dir))
    logging.info("Output directory: %s", output_dir.absolute())
    # setup_output_dir exclusively creates a new directory, including on collision.
    used_seeds: set[int] = set()
    prepared: list[PreparedJob] = []

    for iteration in range(1, config.njobs + 1):
        job_dir = Path(filesystem.setup_job_dir(str(output_dir), iteration, config.input))
        seed = fluka.allocate_seed(used_seeds)
        new_input = fluka.generate_input(
            base_name,
            iteration,
            str(job_dir),
            nprim=config.nprim,
            seed=seed,
        )
        input_file = str((job_dir / new_input).resolve()) if config.backend == "ts" else new_input
        job_info = JobInfo(
            input_file,
            iteration,
            fluka_path,
            config.custom_exe,
            use_dpm=config.use_dpm,
        )
        prepared.append(PreparedJob(iteration, job_dir, job_info))

    duplicates = fluka.find_duplicate_seeds(output_dir)
    if duplicates:
        details = "; ".join(
            f"{seed}: {', '.join(path.parent.name for path in files)}"
            for seed, files in sorted(duplicates.items())
        )
        raise RuntimeError(f"Seed RANDOMIZ duplicati rilevati: {details}")

    return prepared


def submit_prepared(
    config: SubmissionConfig,
    prepared: list[PreparedJob],
    backend: QueueBackend,
) -> SubmissionSummary:
    results: list[tuple[int, str]] = []
    failures: list[SubmissionFailure] = []

    for job in prepared:
        try:
            script_path = backend.generate_script(job.job_info, str(job.job_dir), config)
            result = backend.submit(script_path, job.job_info, config)
        except (OSError, RuntimeError) as error:
            failures.append(SubmissionFailure(job.iteration, error))
        else:
            results.append((job.iteration, result))
            if not config.dry_run:
                try:
                    _record_success(config, job, backend, result)
                except ManifestRecordError as error:
                    failures.append(SubmissionFailure(job.iteration, error))

    summary = SubmissionSummary(tuple(results), tuple(failures))
    if failures:
        raise SubmissionBatchError(summary)
    return summary


def submit_jobs(
    config: SubmissionConfig,
    fluka_path: str,
    backends: dict[str, QueueBackend] | None = None,
) -> SubmissionSummary:
    available = new_backends() if backends is None else backends
    try:
        backend = available[config.backend]
    except KeyError as error:
        raise ValueError(f"Backend sconosciuto: {config.backend!r}") from error
    backend.validate(config)
    prepared = prepare_jobs(config, fluka_path)
    if config.backend == "ts" and config.max_parallel is not None and not config.dry_run:
        set_ts_slots(config.max_parallel)
    return submit_prepared(config, prepared, backend)
