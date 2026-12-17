import io
import struct

import pytest

from fluka.isotope_inventory.resnuclei import (
    Resnuclei,
    fortran_read,
    fortran_skip,
    unpack_array,
)


def make_block(payload: bytes) -> bytes:
    size = len(payload)
    header = struct.pack("=i", size)
    return header + payload + header


def test_fortran_read_returns_payload():
    payload = b"hello world!"
    f = io.BytesIO(make_block(payload))
    assert fortran_read(f) == payload


def test_fortran_read_eof_returns_none():
    f = io.BytesIO(b"")
    assert fortran_read(f) is None


@pytest.mark.parametrize("operation", [fortran_read, fortran_skip])
@pytest.mark.parametrize("marker", [b"\x04\x00", struct.pack("=i", -1)])
def test_invalid_fortran_record_markers_raise_io_errors(operation, marker):
    with pytest.raises(OSError, match="Fortran"):
        operation(io.BytesIO(marker))


def test_fortran_skip_skips_first_reads_second():
    block1 = make_block(b"first_block_")
    block2 = make_block(b"second_block")
    f = io.BytesIO(block1 + block2)
    size = fortran_skip(f)
    assert size == 12
    assert fortran_read(f) == b"second_block"


def test_unpack_array():
    data = struct.pack("=3f", 1.0, 2.0, 3.0)
    result = unpack_array(data)
    assert len(result) == 3
    assert result[0] == pytest.approx(1.0)
    assert result[1] == pytest.approx(2.0)
    assert result[2] == pytest.approx(3.0)


def test_missing_evolution_decay_time_raises(tmp_path):
    base = struct.pack("=80s32sfi", b"title", b"time", 1.0, -1)
    evolution = struct.pack("=i", 0)
    detector = struct.pack("=i10siif3i", 1, b"detector", 0, 0, 1.0, 1, 1, 0)
    path = tmp_path / "truncated.rnc"
    path.write_bytes(make_block(base) + make_block(evolution) + make_block(detector))

    with pytest.raises(OSError, match="decay time"):
        Resnuclei(str(path))


def test_yield_per_primary_is_never_reported_as_activity(tmp_path):
    from fluka.isotope_inventory.reader import read_resnuclei_file

    base = struct.pack("=80s32sfi", b"title", b"time", 1.0, 100)
    detector = struct.pack("=i10siif3i", 1, b"detector", 3, 3, 1.0, 1, 1, 0)
    path = tmp_path / "yield.rnc"
    path.write_bytes(make_block(base) + make_block(detector) + make_block(struct.pack("=f", 0.1)))

    with pytest.raises(ValueError, match="yield.rnc.*DCYSCORE"):
        read_resnuclei_file(path, [(1, 3)], {})


def test_truncated_statistics_are_not_treated_as_zero_uncertainty(tmp_path):
    from fluka.isotope_inventory.reader import read_resnuclei_file

    blocks = [
        struct.pack("=80s32sfi", b"title", b"time", 1.0, -100),
        struct.pack("=i", 0),
        struct.pack("=i10siif3i", 1, b"detector", 3, 3, 1.0, 1, 1, 0),
        struct.pack("=f", 0.0),
        struct.pack("=f", 100.0),
        struct.pack("=10si", b"STATISTICS", 1),
    ]
    path = tmp_path / "truncated.rnc"
    path.write_bytes(b"".join(make_block(block) for block in blocks))
    with pytest.raises(OSError, match="statistics"):
        read_resnuclei_file(path, [(1, 3)], {})


def test_first_detector_activity_uses_its_own_cooling_time(tmp_path):
    from fluka.isotope_inventory.reader import read_resnuclei_file

    base = struct.pack("=80s32sfi", b"title", b"time", 1.0, -1)
    blocks = [base, struct.pack("=i", 0)]
    for index, (cooling_time, activity) in enumerate([(60.0, 100.0), (3600.0, 10.0)], 1):
        blocks.extend(
            [
                struct.pack("=i10siif3i", index, b"detector", 0, 0, 1.0, 1, 1, 0),
                struct.pack("=f", cooling_time),
                struct.pack("=f", activity),
            ]
        )
    path = tmp_path / "evolution.rnc"
    path.write_bytes(b"".join(make_block(block) for block in blocks))

    row = read_resnuclei_file(path, [(1, 3)], {})
    assert row["H-3 (Bq)"] == 100.0
    assert row["_tdecay_s"] == 60.0
