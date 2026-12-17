from __future__ import annotations

import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import AnalysisConfig
from .excel import write_activity_workbook
from .reader import AnalysisRow, read_resnuclei_file


def resolve_rnc(directory: Path, unit: int, executable: str) -> Path | None:
    """Return the .rnc file for `unit`, post-processing raw files if needed."""
    pat = re.compile(rf"(?<!\d){unit}(?!\d)")
    existing = sorted(p for p in directory.glob("*.rnc") if pat.search(p.name) and p.is_file())
    if existing:
        if len(existing) > 1:
            names = ", ".join(p.name for p in existing)
            print(f"[warn] unit {unit}: multiple .rnc match ({names}); using {existing[0].name}")
        return existing[0]

    raw = sorted(p for p in directory.glob(f"*.{unit}") if p.is_file())
    if not raw:
        return None

    out_path = directory / f"merged_{unit}.rnc"
    log_path = directory / f"{Path(executable).name}_{unit}.log"
    if Path(executable).name != executable:
        executable = str((directory / executable).absolute())
    # usrsuw writes scratch files (including fort.11) in its working directory.
    # Keep them separate from raw units and publish only completed merges.
    with TemporaryDirectory(dir=directory) as tmp:
        work = Path(tmp)
        result = subprocess.run(
            [executable],
            input="\n".join(f"../{p.name}" for p in raw) + f"\n\n{out_path.name}\n",
            text=True,
            capture_output=True,
            cwd=work,
        )
        log_path.write_text(result.stdout + result.stderr)
        if result.returncode != 0:
            raise RuntimeError(
                f"{executable} failed for unit {unit} (exit {result.returncode}); see {log_path}"
            )
        merged = work / out_path.name
        if not merged.is_file() or not merged.stat().st_size:
            raise RuntimeError(
                f"{executable} did not produce {out_path.name} for unit {unit}; see {log_path}"
            )
        for listing in work.glob(f"{out_path.stem}_*.lis"):
            listing.replace(directory / listing.name)
        merged.replace(out_path)
    return out_path


def run_analysis(config: AnalysisConfig) -> None:
    directory = config.directory
    rows: list[AnalysisRow] = []
    for unit in config.units:
        path = resolve_rnc(directory, unit, config.executable)
        if path is None:
            print(f"[warn] unit {unit}: no .rnc and no raw files, skipping")
            continue
        row = read_resnuclei_file(path, config.isotopes, {})
        if row is None:
            print(f"[warn] unit {unit}: {path.name} has no detector data, skipping")
            continue
        rows.append(row)

    if not rows:
        print("[analyze] no data found for any unit; nothing written")
        return

    output_path = directory / config.output
    write_activity_workbook(rows, config.isotopes, config.volume, output_path)
    print(f"[analyze] written {output_path}")
