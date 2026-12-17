import pytest

from fluka.queue.backends.base import (
    JobInfo,
    QueueBackend,
    read_sentinel,
    validate_positive_int,
    validate_positive_memory,
    validate_safe_text,
)
from fluka.queue.backends.registry import BACKEND_TYPES, new_backends
from fluka.queue.core.config import SubmissionConfig


class ConcreteBackend(QueueBackend):
    def add_args(self, parser):
        pass

    def validate(self, args):
        pass

    def generate_script(self, job_info, job_dir, args):
        return "/tmp/job.sh"

    def submit(self, script_path, job_info, args):
        return "submitted"

    def table_rows(self, args, fluka_path, fluka_folder):
        return []

    def set_priority_queue(self, args, queue_name):
        pass


class ResourceBackend(ConcreteBackend):
    supported_resource_keys = frozenset({"mem", "time"})


def test_jobinfo_fields():
    ji = JobInfo(input_file="sim_0001.inp", iteration=1, fluka_path="/usr/bin", custom_exe=None)
    assert ji == JobInfo(
        input_file="sim_0001.inp", iteration=1, fluka_path="/usr/bin", custom_exe=None
    )


@pytest.mark.parametrize("data", [b"FLUKA_STATUS rc=0oops", b"FLUKA_STATUS rc=", b"\xff"])
def test_unreadable_or_malformed_status_is_not_success(tmp_path, data):
    path = tmp_path / ".fluka_status"
    path.write_bytes(data)
    assert read_sentinel(path) is None


def test_cannot_instantiate_abstract_backend():
    with pytest.raises(TypeError):
        QueueBackend()


def test_concrete_backend_instantiates():
    b = ConcreteBackend()
    config = SubmissionConfig(backend="ts", input="f.inp", njobs=1)
    assert b.submit(None, JobInfo("f", 1, "/p", None), config) == "submitted"


def test_manifest_extra_defaults_to_empty_mapping(tmp_path):
    backend = ConcreteBackend()
    config = SubmissionConfig(backend="ts", input="sim.inp", njobs=1)
    info = JobInfo("sim_0001.inp", 1, "/fluka", None)

    assert backend.manifest_extra(info, tmp_path, config) == {}


def test_registry_exposes_all_supported_backends():
    assert set(BACKEND_TYPES) == {"ts", "slurm", "lsf", "condor"}
    instances = new_backends()
    assert set(instances) == set(BACKEND_TYPES)
    assert all(
        isinstance(instances[name], backend_type) for name, backend_type in BACKEND_TYPES.items()
    )


def test_validate_resource_keys_accepts_supported_and_defaults():
    ResourceBackend().validate_resource_keys("demo", {"mem"})
    ResourceBackend().validate_resource_keys("demo", set())


def test_validate_resource_keys_rejects_known_unsupported_key():
    with pytest.raises(ValueError, match=r"demo.*unsupported.*nodes"):
        ResourceBackend().validate_resource_keys("demo", {"nodes"})


@pytest.mark.parametrize("value", [True, 0, -1, "1"])
def test_validate_positive_int_rejects_non_positive_or_non_int(value):
    with pytest.raises(ValueError, match=r"slurm.*nodes"):
        validate_positive_int("slurm", "nodes", value)


@pytest.mark.parametrize("value", ["", "0", "-1", "1G", True])
def test_validate_positive_memory_rejects_non_decimal_mb(value):
    with pytest.raises(ValueError, match=r"lsf.*mem"):
        validate_positive_memory("lsf", "mem", value)


@pytest.mark.parametrize("value", ["", "prod\n#error", "prod\x00x", "prod\tq"])
def test_validate_safe_text_rejects_empty_or_control_text(value):
    with pytest.raises(ValueError, match=r"slurm.*queue"):
        validate_safe_text("slurm", "queue", value)
