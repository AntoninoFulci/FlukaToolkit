from __future__ import annotations

import math
from pathlib import Path

from .physics import format_decay_time, half_life, isotope_symbol, molar_mass
from .resnuclei import Resnuclei

_AVOGADRO = 6.02214076e23

AnalysisValue = str | float
AnalysisRow = dict[str, AnalysisValue]


def read_resnuclei_file(
    path: Path,
    requested_isotopes: list[tuple[int, int]],
    params: dict[str, object],
) -> AnalysisRow | None:
    if not path.exists():
        return None

    resn = Resnuclei(str(path))
    if not resn.detector:
        return None
    if not resn.evol:
        raise ValueError(
            f"{path}: RESNUCLEi reports yield per primary, not activity in Bq. "
            "Assign a decay time to this detector with DCYSCORE."
        )
    det = resn.detector[0]
    data = resn.read_data(0)
    if data is None:
        raise OSError(f"{path}: missing detector data block")
    if len(data) != det.zhigh * det.mhigh * 4:
        raise OSError(f"{path}: invalid detector data block size")
    stat = resn.read_stat(0)
    stat_data = stat[5] if stat is not None else None
    if stat_data is not None and len(stat_data) != len(data):
        raise OSError(f"{path}: invalid statistics block size")
    activities = memoryview(data).cast("f")
    errors = memoryview(stat_data).cast("f") if stat_data is not None else None

    tdecay_s = float(resn.tdecay)

    row: AnalysisRow = {
        "_tdecay_s": tdecay_s,
        "CoolingTime": format_decay_time(tdecay_s),
        "Parameters": " ".join(f"{k}={v}" for k, v in params.items()),
    }
    for z, a in requested_isotopes:
        sym = isotope_symbol(z, a)
        # Fortran stores Z fastest. The first N-Z bin is nmzmin + 1.
        m = a - 2 * z - det.nmzmin - 1
        bq = pct_err = ug = 0.0
        if 1 <= z <= det.zhigh and 0 <= m < det.mhigh:
            pos = z - 1 + m * det.zhigh
            bq = activities[pos] * det.volume
            if bq:
                pct_err = errors[pos] * 100 if errors is not None else 0.0
                hl = half_life(z, a)
                mm = molar_mass(z, a)
                if hl > 0 and mm > 0:
                    ug = (bq * mm * hl) / (_AVOGADRO * math.log(2)) * 1e6
        row[f"{sym} (Bq)"] = bq
        row[f"{sym} (% Error)"] = pct_err
        row[f"{sym} (µg)"] = ug
    return row
