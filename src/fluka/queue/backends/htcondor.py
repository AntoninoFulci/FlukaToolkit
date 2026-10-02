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

if TYPE_CHECKING:
    from fluka.queue.core.config import SubmissionConfig

try:
    import htcondor
except ImportError:
    htcondor = None  # type: ignore

_MAX_TIME = 345600  # 4 giorni in secondi

_SCRIPT_TEMPLATE = Template("""\
#!/bin/env bash

. /cvmfs/sft.cern.ch/lcg/views/setupViews.sh LCG_97python3 x86_64-centos7-gcc9-opt

$fluka_command
rc=$$?
echo "FLUKA_STATUS rc=$$rc" > .fluka_status
exit "$$rc"
""")


class HTCondorBackend(QueueBackend):
    supported_resource_keys = frozenset(
        {
            "queue",
            "mem",
            "ncpu",
            "disk",
            "time",
            "condor_max_runtime",
            "transfer_files",
            "stdout",
            "stderr",
            "log",
        }
    )

    def add_args(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "-q",
            "--queue",
            type=str,
            default="vanilla",
            help="Universe HTCondor (default: vanilla)",
        )
        parser.add_argument(
            "-m",
            "--mem",
            type=str,
            default="1500",
            help="Memoria richiesta in MB (request_memory, default: 1500)",
        )
        parser.add_argument(
            "-t",
            "--ncpu",
            type=int,
            default=1,
            help="Numero di CPU richieste (request_cpus, default: 1)",
        )
        parser.add_argument(
            "-o",
            "--disk",
            type=int,
            default=100000,
            help="Spazio disco richiesto in kB (request_disk, default: 100000)",
        )
        parser.add_argument(
            "-T",
            "--time",
            type=int,
            default=86400,
            help="Tempo massimo di esecuzione in secondi (+MaxRuntime), "
            "max 345600 (4 giorni), default: 86400 (1 giorno)",
        )
        parser.add_argument(
            "--transfer-files",
            dest="transfer_files",
            type=str,
            default="yes",
            help="Trasferisce i file di input al nodo worker "
            "(should_transfer_files: yes/no, default: yes)",
        )
        parser.add_argument(
            "--output",
            dest="stdout",
            type=str,
            default="job_$(Cluster)_$(Process).out",
            help="Pattern per il file di stdout del job (default: job_$(Cluster)_$(Process).out)",
        )
        parser.add_argument(
            "--error",
            dest="stderr",
            type=str,
            default="job_$(Cluster)_$(Process).err",
            help="Pattern per il file di stderr del job (default: job_$(Cluster)_$(Process).err)",
        )
        parser.add_argument(
            "--log",
            type=str,
            default="job_$(Cluster)_$(Process).log",
            help="Pattern per il file di log HTCondor (default: job_$(Cluster)_$(Process).log)",
        )

    def validate(self, args: "SubmissionConfig") -> None:
        validate_safe_text("htcondor", "queue", args.queue)
        validate_positive_memory("htcondor", "mem", args.mem)
        validate_positive_int("htcondor", "ncpu", args.ncpu)
        validate_positive_int("htcondor", "disk", args.disk)
        validate_positive_int("htcondor", "time", args.time)
        assert isinstance(args.time, int)
        if args.time > _MAX_TIME:
            raise ValueError(
                f"htcondor: invalid time={args.time!r}; expected <= {_MAX_TIME} seconds"
            )
        validate_safe_text("htcondor", "transfer_files", args.transfer_files)
        if args.transfer_files.casefold() not in {"yes", "no", "if_needed"}:
            raise ValueError(
                "htcondor: invalid "
                f"transfer_files={args.transfer_files!r}; expected yes, no, or if_needed"
            )
        validate_safe_text("htcondor", "stdout", args.stdout)
        validate_safe_text("htcondor", "stderr", args.stderr)
        validate_safe_text("htcondor", "log", args.log)

    def generate_script(self, job_info: JobInfo, job_dir: str, args: "SubmissionConfig") -> str:
        fluka_parts = [str(Path(job_info.fluka_path) / "rfluka"), "-M", "1"]
        if job_info.use_dpm:
            fluka_parts.append("-d")
        elif job_info.custom_exe is not None:
            fluka_parts.extend(["-e", job_info.custom_exe])
        fluka_parts.append(job_info.input_file)

        content = _SCRIPT_TEMPLATE.substitute(
            fluka_command=shlex.join(fluka_parts),
        )
        script_path = os.path.join(job_dir, f"job_{job_info.iteration:04d}.sh")
        with open(script_path, "w") as f:
            f.write(content)
        os.chmod(script_path, 0o755)
        return script_path

    def submit(self, script_path: str | None, job_info: JobInfo, args: "SubmissionConfig") -> str:
        if script_path is None:
            raise RuntimeError(
                "HTCondorBackend requires a script file (script_path cannot be None)"
            )
        job_dir = str(Path(script_path).resolve().parent)
        submit_desc = {
            "universe": args.queue,
            "executable": script_path,
            "initialdir": job_dir,
            "transfer_input_files": job_info.input_file,
            "should_transfer_files": args.transfer_files,
            "when_to_transfer_output": "ON_EXIT",
            "output": args.stdout,
            "error": args.stderr,
            "log": args.log,
            "request_memory": args.mem,
            "request_cpus": str(args.ncpu),
            "request_disk": str(args.disk),
            "+MaxRuntime": str(args.time),
        }
        if args.dry_run:
            return f"[dry run] condor_submit {submit_desc}"
        if htcondor is None:
            raise RuntimeError(
                "Il pacchetto htcondor non e' installato. Installarlo con: pip install htcondor"
            )

        schedd = htcondor.Schedd()
        result = schedd.submit(htcondor.Submit(submit_desc))
        return f"cluster {result.cluster()}"

    def table_rows(
        self, args: "SubmissionConfig", fluka_path: str, fluka_folder: str
    ) -> list[list[str]]:
        C = COLORS
        return [
            ["-q", f"{C['M']}Universe{C['RE']}", f"{C['M']}{args.queue}{C['RE']}"],
            ["-m", f"{C['C']}Memoria (MB){C['RE']}", f"{C['C']}{args.mem}{C['RE']}"],
            ["-t", f"{C['C']}CPU{C['RE']}", f"{C['C']}{args.ncpu}{C['RE']}"],
            ["-o", f"{C['C']}Disco (kB){C['RE']}", f"{C['C']}{args.disk}{C['RE']}"],
            ["-T", f"{C['C']}Time limit (s){C['RE']}", f"{C['C']}{args.time}{C['RE']}"],
            [" ", f"{C['B']}FLUKA bin{C['RE']}", f"{C['B']}{fluka_path}{C['RE']}"],
            [" ", f"{C['B']}FLUKA folder{C['RE']}", f"{C['B']}{fluka_folder}{C['RE']}"],
            [
                "--transfer-files",
                f"{C['Y']}Transfer files{C['RE']}",
                f"{C['Y']}{args.transfer_files}{C['RE']}",
            ],
            ["--output", f"{C['Y']}Output file{C['RE']}", f"{C['Y']}{args.stdout}{C['RE']}"],
            ["--error", f"{C['Y']}Error file{C['RE']}", f"{C['Y']}{args.stderr}{C['RE']}"],
            ["--log", f"{C['Y']}Log file{C['RE']}", f"{C['Y']}{args.log}{C['RE']}"],
        ]

    def manifest_extra(
        self, job_info: JobInfo, job_dir: str | Path, args: "SubmissionConfig"
    ) -> dict[str, object]:
        return {
            "output": args.stdout,
            "error": args.stderr,
            "log": args.log,
        }

    def set_priority_queue(self, args: "SubmissionConfig", queue_name: str) -> None:
        # HTCondor usa 'universe', non una partizione/coda nominata; l'override viene ignorato.
        import logging as _logging

        _logging.warning(
            "HTCondorBackend: benchmark_priority_queue ignorato (universe != coda nominata)."
        )

    def _sentinel_path(self, job):
        return Path(job.run_dir) / ".fluka_status"

    def _queue_state(self, job):
        from fluka.run.status import PENDING, RUNNING

        try:
            r = subprocess.run(
                ["condor_q", job.job_id, "-af", "JobStatus"], capture_output=True, text=True
            )
        except (FileNotFoundError, OSError):
            # condor_q not installed on this host; fall back to sentinel-based state.
            return None
        if r.returncode != 0:
            return None
        code = r.stdout.strip().split("\n")[0].strip()
        # condor_q -af JobStatus: 1=Idle,2=Running,5=Held; our -af path may also
        # print R/I via -run; accept both numeric and letter forms.
        if code in ("2", "R"):
            return RUNNING
        if code in ("1", "I"):
            return PENDING
        return None
