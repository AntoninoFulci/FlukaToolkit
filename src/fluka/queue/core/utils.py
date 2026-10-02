import re

_TIME_RE = re.compile(r"^(\d+)-(\d{2}):(\d{2}):(\d{2})$")


def parse_time_to_seconds(time_str: str) -> int:
    """Parse D-HH:MM:SS time string to seconds."""
    match = _TIME_RE.fullmatch(time_str)
    if match is None:
        raise ValueError("time must use D-HH:MM:SS with valid ranges")
    days, hours, minutes, seconds = (int(value) for value in match.groups())
    if hours > 23 or minutes > 59 or seconds > 59:
        raise ValueError("time must use D-HH:MM:SS with valid ranges")
    return days * 86400 + hours * 3600 + minutes * 60 + seconds
