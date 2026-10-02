import pytest

from fluka.queue.core.utils import parse_time_to_seconds


def test_parse_time_to_seconds_accepts_strict_format():
    assert parse_time_to_seconds("1-02:03:04") == 93784


@pytest.mark.parametrize(
    "value",
    ["1:00:00", "1-2:00:00", "0-24:00:00", "0-00:60:00", "0-00:00:60"],
)
def test_parse_time_to_seconds_rejects_malformed_or_out_of_range(value):
    with pytest.raises(ValueError, match="D-HH:MM:SS"):
        parse_time_to_seconds(value)
