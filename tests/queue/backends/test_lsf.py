import os
import shlex
import subprocess
from unittest.mock import mock_open, patch

import pytest

from fluka.queue.backends.base import JobInfo
from fluka.queue.backends.lsf import LSFBackend
from fluka.queue.core.config import SubmissionConfig

BACKEND = LSFBackend()


def make_args(**kwargs):
    defaults = dict(
        backend="lsf",
        input="sim.inp",
        njobs=1,
        queue="normal",
        mem="1500",
        ntasks=1,
        time="1-00:00:00",
        dry_run=False,
        custom_exe=None,
    )
    defaults.update(kwargs)
    return SubmissionConfig(**defaults)


def test_validate_accepts_valid_time():
    BACKEND.validate(make_args(time="1-00:00:00"))


def test_manifest_extra_records_lsf_job_directory(tmp_path):
    info = JobInfo("sim_0001.inp", 1, "/fluka", None)

    assert BACKEND.manifest_extra(info, tmp_path, make_args()) == {"job_dir": str(tmp_path)}


def test_validate_accepts_maximum_time():
    BACKEND.validate(make_args(time="4-00:00:00"))


def test_validate_rejects_time_over_max():
    with pytest.raises(ValueError, match=r"lsf.*time.*4-00:00:00"):
        BACKEND.validate(make_args(time="4-00:00:01"))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mem", "1G"),
        ("mem", "0"),
        ("ntasks", 0),
        ("ntasks", True),
        ("time", "0-00:00:00"),
        ("time", "0-24:00:00"),
        ("time", "0-00:60:00"),
        ("queue", "normal\n#BSUB -q evil"),
    ],
)
def test_validate_rejects_invalid_resource(field, value):
    with pytest.raises(ValueError, match=rf"lsf.*{field}"):
        BACKEND.validate(make_args(**{field: value}))


def test_generate_script_creates_sh_file(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    script = BACKEND.generate_script(job_info, str(tmp_path), make_args())
    assert script.endswith("job_0001.sh")
    assert os.path.isfile(script)


def test_generate_script_quotes_shell_arguments_and_has_valid_syntax(tmp_path):
    job_dir = tmp_path / "job dir ' $semi;"
    job_dir.mkdir()
    custom_exe = "/custom exe/'quoted;$"
    job_info = JobInfo("sim file;$.inp", 1, "/fluka bin/$root", custom_exe)

    script = BACKEND.generate_script(job_info, str(job_dir), make_args())
    content = open(script).read()

    assert "#BSUB" not in content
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


def test_generate_script_includes_custom_exe(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", "/path/to/myexe")
    content = open(BACKEND.generate_script(job_info, str(tmp_path), make_args())).read()
    assert "-e /path/to/myexe" in content


def test_generate_script_propagates_fluka_exit_status(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    content = open(BACKEND.generate_script(job_info, str(tmp_path), make_args())).read()
    assert "rc=$?" in content
    assert "FLUKA_STATUS rc=$rc" in content
    assert 'exit "$rc"' in content


def test_script_does_not_run_elsewhere_if_job_directory_disappears(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    fake = tmp_path / "rfluka"
    fake.write_text("#!/bin/bash\ntouch ran\n")
    fake.chmod(0o755)
    script = BACKEND.generate_script(
        JobInfo("sim.inp", 1, str(tmp_path), None), str(job), make_args()
    )
    job.rename(tmp_path / "moved")
    result = subprocess.run(["bash", tmp_path / "moved" / os.path.basename(script)], cwd=tmp_path)
    assert result.returncode != 0
    assert not (tmp_path / "ran").exists()
    assert not (tmp_path / ".fluka_status").exists()


def test_submit_dry_run_returns_string():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    result = BACKEND.submit("/tmp/job_0001.sh", job_info, make_args(dry_run=True))
    assert "dry run" in result.lower()
    assert "bsub" in result


def test_submit_calls_bsub():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with patch("builtins.open", mock_open(read_data="")):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = "Job <12345> is submitted"
            result = BACKEND.submit("/tmp/job_0001.sh", job_info, make_args(dry_run=False))
    assert "12345" in result
    assert mock_run.call_args[0][0][0] == "bsub"


def test_submit_passes_all_scheduler_metadata_as_argv():
    job_info = JobInfo("sim 0001.inp", 1, "/opt/fluka/bin", None)
    args = make_args(queue="my queue", mem="2000", ntasks=2, time="2-00:00:00")
    opened = mock_open(read_data="#!/bin/bash\n")
    with patch("builtins.open", opened):
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "Job <12345> is submitted"
            BACKEND.submit("/tmp/job dir/job.sh", job_info, args)

    assert run.call_args.args[0] == [
        "bsub",
        "-J",
        "sim 0001.inp",
        "-n",
        "2",
        "-R",
        "select[mem>2000]rusage[mem=2000]",
        "-W",
        "2-00:00:00",
        "-o",
        "/tmp/job dir/%J.out",
        "-e",
        "/tmp/job dir/%J.err",
        "-q",
        "my queue",
    ]
    assert run.call_args.kwargs == {
        "stdin": opened.return_value.__enter__.return_value,
        "capture_output": True,
        "text": True,
    }


def test_submit_raises_on_failure():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with patch("builtins.open", mock_open(read_data="")):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 1
            mock_run.return_value.stderr = "Queue not found"
            with pytest.raises(RuntimeError, match="Queue not found"):
                BACKEND.submit("/tmp/job_0001.sh", job_info, make_args(dry_run=False))


def test_submit_raises_if_script_path_is_none():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with pytest.raises(RuntimeError, match="script_path"):
        BACKEND.submit(None, job_info, make_args(dry_run=False))


def test_table_rows_returns_list():
    rows = BACKEND.table_rows(make_args(), "/bin", "/fluka")
    assert isinstance(rows, list)
    assert len(rows) > 0
