import os
import shlex
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from fluka.queue.backends.base import JobInfo
from fluka.queue.backends.htcondor import HTCondorBackend
from fluka.queue.core.config import SubmissionConfig

BACKEND = HTCondorBackend()


def make_args(**kwargs):
    defaults = dict(
        backend="condor",
        input="sim.inp",
        njobs=1,
        queue="vanilla",
        mem="1500",
        ncpu=1,
        disk=100000,
        time=86400,
        dry_run=False,
        custom_exe=None,
        transfer_files="yes",
        stdout="job_$(Cluster)_$(Process).out",
        stderr="job_$(Cluster)_$(Process).err",
        log="job_$(Cluster)_$(Process).log",
    )
    defaults.update(kwargs)
    return SubmissionConfig(**defaults)


def test_validate_accepts_valid_time():
    BACKEND.validate(make_args(time=86400))


def test_manifest_extra_uses_effective_condor_patterns(tmp_path):
    info = JobInfo("sim_0001.inp", 1, "/fluka", None)
    config = make_args(
        stdout="logs/custom.out",
        stderr="logs/custom.err",
        log="logs/custom.log",
    )

    assert BACKEND.manifest_extra(info, tmp_path, config) == {
        "output": "logs/custom.out",
        "error": "logs/custom.err",
        "log": "logs/custom.log",
    }


@pytest.mark.parametrize("transfer_files", ["yes", "NO", "If_Needed"])
def test_validate_accepts_supported_transfer_modes(transfer_files):
    BACKEND.validate(make_args(transfer_files=transfer_files))


def test_validate_rejects_time_over_max():
    with pytest.raises(ValueError, match=r"htcondor.*time.*345600"):
        BACKEND.validate(make_args(time=345601))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mem", "1G"),
        ("mem", "0"),
        ("ncpu", 0),
        ("ncpu", True),
        ("disk", 0),
        ("disk", True),
        ("time", 0),
        ("time", True),
        ("queue", ""),
        ("queue", "vanilla\nmalicious"),
        ("transfer_files", "always"),
        ("stdout", ""),
        ("stderr", "job.err\nlog = stolen"),
        ("log", "job.log\x00suffix"),
    ],
)
def test_validate_rejects_invalid_resource(field, value):
    with pytest.raises(ValueError, match=rf"htcondor.*{field}"):
        BACKEND.validate(make_args(**{field: value}))


def test_generate_script_creates_sh_file(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    script = BACKEND.generate_script(job_info, str(tmp_path), make_args())
    assert os.path.isfile(script)
    assert script.endswith("job_0001.sh")


def test_generate_script_quotes_shell_arguments_and_has_valid_syntax(tmp_path):
    custom_exe = "/custom exe/'quoted;$"
    job_info = JobInfo("sim file;$.inp", 1, "/fluka bin/$root", custom_exe)

    script = BACKEND.generate_script(job_info, str(tmp_path), make_args())
    content = open(script).read()

    command_line = next(line for line in content.splitlines() if "rfluka" in line)
    assert shlex.split(command_line) == [
        "/fluka bin/$root/rfluka",
        "-M",
        "1",
        "-e",
        custom_exe,
        "sim file;$.inp",
    ]
    result = subprocess.run(["bash", "-n", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_generate_script_writes_status_sentinel(tmp_path):
    """Completed Condor jobs need .fluka_status for fluka-status fallback."""
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    content = open(BACKEND.generate_script(job_info, str(tmp_path), make_args())).read()
    assert "rc=$?" in content
    assert "FLUKA_STATUS rc=$rc" in content
    assert "> .fluka_status" in content
    assert 'exit "$rc"' in content


def test_submit_dry_run_returns_description():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    result = BACKEND.submit("/tmp/job.sh", job_info, make_args(dry_run=True))
    assert "dry run" in result.lower()
    assert "condor" in result.lower()


def test_submit_calls_schedd(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    script = str(tmp_path / "job_0001.sh")
    open(script, "w").close()

    mock_submit_result = MagicMock()
    mock_submit_result.cluster.return_value = 42
    mock_schedd = MagicMock()
    mock_schedd.submit.return_value = mock_submit_result

    with patch("fluka.queue.backends.htcondor.htcondor") as mock_htcondor:
        mock_htcondor.Schedd.return_value = mock_schedd
        mock_htcondor.Submit = dict
        result = BACKEND.submit(script, job_info, make_args(dry_run=False))

    assert "42" in result
    mock_schedd.submit.assert_called_once()


def test_submit_uses_job_dir_for_inputs_and_transferred_outputs(tmp_path):
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    script = tmp_path / "job_0001.sh"
    script.write_text("#!/bin/sh\n")
    mock_result = MagicMock()
    mock_result.cluster.return_value = 42

    with patch("fluka.queue.backends.htcondor.htcondor") as mock_htcondor:
        mock_htcondor.Submit.side_effect = lambda description: description
        mock_htcondor.Schedd.return_value.submit.return_value = mock_result
        BACKEND.submit(
            str(script),
            job_info,
            make_args(stdout="relative/job_$(Cluster).out"),
        )

    description = mock_htcondor.Submit.call_args.args[0]
    assert description["initialdir"] == str(tmp_path)
    assert description["transfer_input_files"] == "sim_0001.inp"
    assert description["output"] == "relative/job_$(Cluster).out"


def test_submit_raises_if_htcondor_not_installed():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with patch("fluka.queue.backends.htcondor.htcondor", None):
        with pytest.raises(RuntimeError, match="htcondor"):
            BACKEND.submit("/tmp/job.sh", job_info, make_args(dry_run=False))


def test_submit_raises_if_script_path_is_none():
    job_info = JobInfo("sim_0001.inp", 1, "/usr/local/fluka/bin", None)
    with pytest.raises(RuntimeError, match="script_path"):
        BACKEND.submit(None, job_info, make_args(dry_run=True))


def test_table_rows_returns_list():
    rows = BACKEND.table_rows(make_args(), "/bin", "/fluka")
    assert isinstance(rows, list)
    assert len(rows) > 0
