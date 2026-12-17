import random
import re
import subprocess
from pathlib import Path


class FlukaNotFoundError(RuntimeError):
    """Raised when the FLUKA installation cannot be resolved."""


_CARD = re.compile(r"^(FREE|FIXED|RANDOMIZ|START)(?=[\s,]|$)")
_SEPARATOR = re.compile(r"([ \t]*,[ \t]*|[ \t]+)")


def _is_free(body: str, card: str, free: bool) -> bool:
    # Compact cards also occur in templates without an explicit FREE directive.
    return free or body[:10].strip() != card or "," in body[:20]


def parse_randomiz(inp_path: Path) -> int | None:
    """Return RANDOMIZ WHAT(2) without including comments or adjacent fields."""
    free = False
    try:
        with Path(inp_path).open() as stream:
            for line in stream:
                match = _CARD.match(line)
                if not match:
                    continue
                card = match[1]
                if card in {"FREE", "FIXED"}:
                    free = card == "FREE"
                elif card == "RANDOMIZ":
                    body = line.partition("!")[0].rstrip()
                    if _is_free(body, card, free):
                        fields = _SEPARATOR.split(body, maxsplit=3)
                        if len(fields) < 5:
                            return None
                        value = fields[4]
                    else:
                        value = body[20:30]
                    return int(float(value.upper().replace("D", "E")))
    except (OSError, ValueError, OverflowError):
        return None
    return None


def _patch_free(body: str, values: tuple[str, ...]) -> str:
    fields = _SEPARATOR.split(body, maxsplit=len(values) + 1)
    for i, value in enumerate(values, start=1):
        if len(fields) <= 2 * i:
            fields.extend((" ", value))
        else:
            fields[2 * i] = value
    return "".join(fields)


def patch_cards(text: str, seed: int, primaries: int | None, *, source: Path | None = None) -> str:
    """Patch cards in either format. Supplying a source path requires a complete template."""
    lines = text.splitlines(keepends=True)
    found = set()
    free = False
    for i, line in enumerate(lines):
        match = _CARD.match(line)
        if not match:
            continue
        card = match[1]
        found.add(card)
        if card in {"FREE", "FIXED"}:
            free = card == "FREE"
            continue
        if card == "START" and primaries is None:
            continue
        body = line.partition("!")[0].rstrip()
        suffix = line[len(body) :]
        if _is_free(body, card, free):
            values = ("1.", str(seed)) if card == "RANDOMIZ" else (f"{primaries}.",)
            patched = _patch_free(body, values)
        elif card == "RANDOMIZ":
            patched = f"RANDOMIZ          1.{seed:>10d}{body[30:]}"
        else:
            value = f"{primaries}."
            if len(value) > 10:
                raise ValueError("START primaries must fit in a 10-character FLUKA field")
            if len(value) < 10 and body[10:20].endswith(".0"):
                value += "0"
            patched = f"{'START':<10}{value:>10}{body[20:]}"
        lines[i] = patched + suffix

    if source is not None:
        if "RANDOMIZ" not in found:
            raise ValueError(f"No RANDOMIZ card found in {source!r}")
        if primaries is not None and "START" not in found:
            raise ValueError(f"No START card found in {source!r}")
    return "".join(lines)


def allocate_seed(used: set[int]) -> int:
    """Draw a seed in [1, 9e7] not already in `used`; record and return it."""
    while True:
        seed = random.randint(1, int(9e7))
        if seed not in used:
            used.add(seed)
            return seed


def scan_existing_seeds(output_dir: Path) -> set[int]:
    """Return seeds already used by job_*/ inputs under output_dir."""
    return set(_seed_map(Path(output_dir)))


def _seed_map(output_dir: Path) -> dict[int, list[Path]]:
    """Map each RANDOMIZ seed to the job_*/ inputs using it, under output_dir."""
    root = Path(output_dir)
    seeds: dict[int, list[Path]] = {}
    if not root.is_dir():
        return seeds
    for job_dir in sorted(root.glob("job_*")):
        if not job_dir.is_dir():
            continue
        for inp in sorted(job_dir.glob("*.inp")):
            seed = parse_randomiz(inp)
            if seed is not None:
                seeds.setdefault(seed, []).append(inp)
    return seeds


def find_duplicate_seeds(output_dir: Path) -> dict[int, list[Path]]:
    """Return only the seeds shared by more than one job_*/ input."""
    return {s: files for s, files in _seed_map(output_dir).items() if len(files) > 1}


def detect_fluka_path() -> tuple[str, str]:
    try:
        bin_path = subprocess.check_output(["fluka-config", "--bin"]).decode().strip()
        folder_path = subprocess.check_output(["fluka-config", "--path"]).decode().strip()
        return bin_path, folder_path
    except (subprocess.CalledProcessError, OSError) as error:
        raise FlukaNotFoundError(
            "FLUKA non trovato. Assicurati che fluka-config sia nel PATH."
        ) from error


def generate_input(
    base_name: str, iteration: int, work_dir: str, nprim: int | None = None, seed: int | None = None
) -> str:
    if seed is None:
        seed = random.randint(1, int(9e7))
    src = Path(work_dir) / f"{base_name}.inp"
    patched = patch_cards(src.read_text(), seed, nprim, source=src)
    filename = f"{base_name}_{iteration:04d}.inp"
    src.write_text(patched)
    src.rename(src.with_name(filename))
    return filename
