import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from fluka.run.manifest import (
    Job,
    load_manifest,
    manifest_path_for,
    parse_job_id,
    record_job,
)


def _job(**kw):
    base = dict(
        combo="c1",
        run_idx=1,
        run_name="run_0001",
        run_dir="/out/c1/run_0001",
        backend="ts",
        job_id="7",
        input_file="simulation_0001.inp",
        submitted_at="2026-07-09T10:00:00",
        extra={},
    )
    base.update(kw)
    return Job(**base)


def test_manifest_path_for():
    assert manifest_path_for("/out") == Path("/out/.fluka_manifest.json")


def test_record_and_load_roundtrip(tmp_path):
    mp = manifest_path_for(tmp_path)
    record_job(mp, _job())
    jobs = load_manifest(mp)
    assert len(jobs) == 1
    assert jobs[0].job_id == "7" and jobs[0].combo == "c1"


def test_record_appends(tmp_path):
    mp = manifest_path_for(tmp_path)
    record_job(mp, _job(run_idx=1, run_name="run_0001", job_id="7"))
    record_job(mp, _job(run_idx=2, run_name="run_0002", job_id="8"))
    jobs = load_manifest(mp)
    assert [j.job_id for j in jobs] == ["7", "8"]


def test_concurrent_recorders_keep_every_job(tmp_path):
    manifest = manifest_path_for(tmp_path)
    job_ids = [str(i) for i in range(20)]

    def submit(job_id):
        record_job(manifest, _job(job_id=job_id))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(submit, job_ids))

    assert sorted(job.job_id for job in load_manifest(manifest)) == sorted(job_ids)


def test_load_missing_returns_empty(tmp_path):
    assert load_manifest(manifest_path_for(tmp_path)) == []


@pytest.mark.parametrize("stored", [[], {"jobs": None}, {"jobs": [{}]}])
def test_load_rejects_malformed_structure(tmp_path, stored):
    mp = manifest_path_for(tmp_path)
    mp.write_text(json.dumps(stored))

    with pytest.raises(ValueError, match="Invalid manifest format"):
        load_manifest(mp)


def test_manifest_is_valid_json(tmp_path):
    mp = manifest_path_for(tmp_path)
    record_job(mp, _job())
    data = json.loads(Path(mp).read_text())
    assert "jobs" in data and isinstance(data["jobs"], list)


@pytest.mark.parametrize(
    "backend,stdout,expected",
    [
        ("slurm", "Submitted batch job 12345", "12345"),
        ("lsf", "Job <678> is submitted to queue <normal>.", "678"),
        ("condor", "1 job(s) submitted to cluster 90.", "90"),
        ("ts", "42", "42"),
    ],
)
def test_parse_job_id(backend, stdout, expected):
    assert parse_job_id(backend, stdout) == expected


def test_parse_job_id_dry_run_passthrough():
    # dry-run outputs have no numeric id; return the raw string trimmed
    out = "[dry run] ts rfluka -M 1 x.inp"
    assert parse_job_id("ts", out) == out.strip()


def test_failed_replace_leaves_original_manifest_intact(tmp_path, monkeypatch):
    manifest = manifest_path_for(tmp_path)
    record_job(manifest, _job())
    original = manifest.read_bytes()
    before = set(tmp_path.iterdir())

    def unavailable(self, target):
        assert manifest.read_bytes() == original
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", unavailable)
    with pytest.raises(OSError, match="disk full"):
        record_job(manifest, _job(job_id="8"))
    assert manifest.read_bytes() == original
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize(
    "bad", [{"extra": None}, {"run_idx": True}, {"backend": []}, {"run_dir": 3}, {"run_dir": ""}]
)
def test_bad_entry_cannot_overwrite_manifest(tmp_path, bad):
    manifest = manifest_path_for(tmp_path)
    original = json.dumps({"jobs": [vars(_job()) | bad]})
    manifest.write_text(original)
    with pytest.raises(ValueError, match="Invalid manifest"):
        record_job(manifest, _job())
    assert manifest.read_text() == original
