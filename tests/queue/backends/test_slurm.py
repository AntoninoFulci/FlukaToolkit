import getpass
import os
import shlex
import subprocess
from unittest.mock import patch

import pytest

from fluka.queue.backends.base import JobInfo
from fluka.queue.backends.slurm import SlurmBackend
from fluka.queue.core.config import SubmissionConfig

BACKEND = SlurmBackend()


def make_args(**kwargs):
    defaults = dict(
        backend="slurm",
        input="sim.inp",
        njobs=1,
        queue="production",
        mem="1500",
        ntasks=1,
        nodes=1,
        time="1-00:00:00",
        gres="disk:1G",
        dry_run=False,
        custom_exe=None,
        farm_out="/farm_out",
    )
    defaults.update(kwargs)
    return SubmissionConfig(**defaults)


def test_validate_accepts_valid_time():
    BACKEND.validate(make_args(time="2-00:00:00"))


def test_manifest_extra_describes_slurm_sentinel(tmp_path):
    info = JobInfo("nested/sim_0001.inp", 1, "/fluka", None)

    assert BACKEND.manifest_extra(info, tmp_path, make_args(farm_out="/shared/farm")) == {
        "farm_out": "/shared/farm",
        "user": getpass.getuser(),
        "job_name": "sim_0001.inp",
    }


def test_validate_accepts_maximum_time():
    BACKEND.validate(make_args(time="4-00:00:00"))


def test_validate_rejects_time_over_max():
    with pytest.raises(ValueError, match=r"slurm.*time"):
        BACKEND.validate(make_args(time="4-00:00:01"))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mem", "1G"),
        ("mem", "0"),
        ("ntasks", 0),
        ("nodes", True),
        ("time", "0-24:00:00"),
        ("queue", "prod\n#error"),
        ("gres", "gpu:1\x00extra"),
        ("farm_out", ""),
    ],
)
def test_validate_rejects_invalid_resource(field, value):
    with pytest.raises(ValueError, match=rf"slurm.*{field}"):
        BACKEND.validate(make_args(**{field: value}))


def test_generate_script_creates_sh_file(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    script = BACKEND.generate_script(job_info, str(tmp_path), make_args())
    assert os.path.isfile(script)
    assert script.endswith("job_0001.sh")


def test_generate_script_quotes_shell_arguments_and_has_valid_syntax(tmp_path):
    job_dir = tmp_path / "job dir ' $semi;"
    job_dir.mkdir()
    custom_exe = "/custom exe/'quoted;$"
    job_info = JobInfo("sim file;$.inp", 1, "/fluka bin/$root", custom_exe)

    script = BACKEND.generate_script(job_info, str(job_dir), make_args())
    content = open(script).read()

    assert "#SBATCH" not in content
    command_line = next(line for line in content.splitlines() if "rfluka" in line)
    assert shlex.split(command_line) == [
        "/fluka bin/$root/rfluka",
        "-M",
        "1",
        "-e",
        custom_exe,
        str(job_dir / "sim file;$.inp"),
    ]
    result = subprocess.run(["bash", "-n", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_generate_script_propagates_fluka_exit_status(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    content = open(BACKEND.generate_script(job_info, str(tmp_path), make_args())).read()
    assert "rc=$?" in content
    assert "FLUKA_STATUS rc=$rc" in content
    assert 'exit "$rc"' in content


def test_submit_dry_run(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    result = BACKEND.submit(
        "/tmp/job_0001.sh", job_info, make_args(dry_run=True, queue="mypartition")
    )
    assert "dry run" in result.lower()
    assert "sbatch" in result
    assert "mypartition" in result


def test_submit_calls_sbatch():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with patch("subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0
        mock_run.return_value.stdout = "Submitted batch job 99"
        result = BACKEND.submit("/tmp/job.sh", job_info, make_args(dry_run=False, queue="prod"))
    assert "99" in result
    called_cmd = mock_run.call_args[0][0]
    assert called_cmd[-2:] == ["--partition=prod", "/tmp/job.sh"]


def test_submit_passes_all_scheduler_metadata_as_argv():
    job_info = JobInfo("sim 0001.inp", 1, "/opt/fluka/bin", None)
    args = make_args(
        queue="prod queue",
        mem="3000",
        ntasks=4,
        nodes=2,
        time="2-00:00:00",
        gres="gpu:1",
        farm_out="/farm out",
    )
    with patch("subprocess.run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = "Submitted batch job 99"
        BACKEND.submit("/tmp/job file.sh", job_info, args)
    assert run.call_args.args[0] == [
        "sbatch",
        "--job-name=sim 0001.inp",
        "--nodes=2",
        "--mem=3000",
        "--ntasks=4",
        "--time=2-00:00:00",
        "--gres=gpu:1",
        "--output=/farm out/%u/%x-%j-%N.out",
        "--error=/farm out/%u/%x-%j-%N.err",
        "--partition=prod queue",
        "/tmp/job file.sh",
    ]


def test_submit_raises_on_failure():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with patch("subprocess.run") as mock_run:
        mock_run.return_value.returncode = 1
        mock_run.return_value.stderr = "Partition not found"
        with pytest.raises(RuntimeError, match="Partition not found"):
            BACKEND.submit("/tmp/job.sh", job_info, make_args(dry_run=False))


def test_submit_raises_if_script_path_is_none():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with pytest.raises(RuntimeError, match="script_path"):
        BACKEND.submit(None, job_info, make_args(dry_run=False))
