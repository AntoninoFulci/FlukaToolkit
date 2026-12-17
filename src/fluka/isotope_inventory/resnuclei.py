from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import BinaryIO, TypeAlias

StatisticBlocks: TypeAlias = tuple[
    bytes | None,
    bytes | None,
    bytes | None,
    bytes | None,
    bytes | None,
    bytes | None,
    bytes | None,
]


def _record_size(f: BinaryIO) -> int | None:
    marker = f.read(4)
    if not marker:
        return None
    if len(marker) != 4:
        raise OSError("Truncated Fortran record marker")
    (size,) = struct.unpack("=i", marker)
    if size < 0:
        raise OSError("Negative Fortran record size")
    return size


def fortran_read(f: BinaryIO) -> bytes | None:
    size = _record_size(f)
    if size is None:
        return None
    data = f.read(size)
    if _record_size(f) != size:
        raise OSError("Reading Fortran block")
    return data


def fortran_skip(f: BinaryIO) -> int:
    size = _record_size(f)
    if size is None:
        return 0
    f.seek(size, 1)
    if _record_size(f) != size:
        raise OSError("Skipping Fortran block")
    return size


def unpack_array(data: bytes) -> tuple[float, ...]:
    return struct.unpack(f"={len(data) // 4}f", data)


@dataclass
class Detector:
    num: int
    name: str
    volume: float = 0.0
    mhigh: int = 0
    zhigh: int = 0
    nmzmin: int = 0
    tdecay: float = 0.0


class Resnuclei:
    def __init__(self, filename: str) -> None:
        self.filename = filename
        self.title = ""
        self.time = ""
        self.weight = 0.0
        self.ncase = 0
        self.nbatch = 0
        self.detector: list[Detector] = []
        self.statpos = -1
        self.nisomers = 0
        self.evol = False
        self.tdecay: float = 0.0
        self._f: BinaryIO | None = None
        self._read_header()

    def _open(self) -> None:
        self._f = open(self.filename, "rb")

    def _close(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f = None

    @property
    def _file(self) -> BinaryIO:
        if self._f is None:
            raise RuntimeError("RESNUCLEi file is not open")
        return self._f

    def _read_base_header(self) -> None:
        data = fortran_read(self._file)
        if data is None:
            raise OSError("Invalid file")
        size = len(data)
        over1b = 0
        if size == 116:
            (title, time, self.weight) = struct.unpack("=80s32sf", data)
            self.ncase = 1
            self.nbatch = 1
        elif size == 120:
            (title, time, self.weight, self.ncase) = struct.unpack("=80s32sfi", data)
            self.nbatch = 1
        elif size == 124:
            (title, time, self.weight, self.ncase, self.nbatch) = struct.unpack("=80s32sfii", data)
        elif size == 128:
            (title, time, self.weight, self.ncase, over1b, self.nbatch) = struct.unpack(
                "=80s32sfiii", data
            )
        else:
            raise OSError(f"Invalid USRxxx header size={size}")
        if over1b > 0:
            self.ncase = self.ncase + over1b * 1_000_000_000
        self.title = title.strip().decode(errors="replace")
        self.time = time.strip().decode(errors="replace")

    def _read_header(self) -> None:
        self._open()
        try:
            self._read_base_header()
            if self.ncase <= 0:
                self.evol = True
                self.ncase = -self.ncase
                data = fortran_read(self._file)
                if data is None:
                    raise OSError("Unexpected EOF reading evolution header")
                nir = (len(data) - 4) // 8
                struct.unpack(f"=i{2 * nir}f", data)
            else:
                self.evol = False

            for _ in range(1000):
                data = fortran_read(self._file)
                if data is None:
                    break
                size = len(data)
                if size == 14:
                    if data[:8] == b"ISOMERS:":
                        self.nisomers = struct.unpack("=10xi", data)[0]
                        fortran_read(self._file)
                        data = fortran_read(self._file)
                        if data is None:
                            raise OSError("Unexpected EOF reading ISOMERS header")
                        size = len(data)
                    if data[:10] == b"STATISTICS":
                        self.statpos = self._file.tell()
                        break
                elif size != 38:
                    raise OSError(f"Invalid RESNUCLEi header size={size}")

                header = struct.unpack("=i10siif3i", data)
                det = Detector(
                    num=header[0],
                    name=header[1].strip().decode(errors="replace"),
                    volume=header[4],
                    mhigh=header[5],
                    zhigh=header[6],
                    nmzmin=header[7],
                )
                self.detector.append(det)

                if self.evol:
                    data = fortran_read(self._file)
                    if data is None:
                        raise OSError("Unexpected EOF reading decay time")
                    det.tdecay = struct.unpack("=f", data)[0]
                # The analysis API reads detector zero; keep its legacy time alias.
                if len(self.detector) == 1:
                    self.tdecay = det.tdecay

                size = det.zhigh * det.mhigh * 4
                if size != fortran_skip(self._file):
                    raise OSError("Invalid RESNUCLEi file")
        except struct.error as error:
            raise OSError(f"{self.filename}: invalid RESNUCLEi header") from error
        finally:
            self._close()

    def read_data(self, n: int) -> bytes | None:
        self._open()
        try:
            fortran_skip(self._file)
            if self.evol:
                fortran_skip(self._file)
            for _ in range(n):
                fortran_skip(self._file)
                if self.evol:
                    fortran_skip(self._file)
                fortran_skip(self._file)
                if self.nisomers:
                    fortran_skip(self._file)
                    fortran_skip(self._file)
            fortran_skip(self._file)
            if self.evol:
                fortran_skip(self._file)
            data = fortran_read(self._file)
            return data
        finally:
            self._close()

    def read_stat(self, n: int) -> StatisticBlocks | None:
        if self.statpos < 0:
            return None
        self._open()
        try:
            self._file.seek(self.statpos)
            nskip = 7 * n if self.nisomers else 6 * n
            for _ in range(nskip):
                fortran_skip(self._file)
            total = fortran_read(self._file)
            A = fortran_read(self._file)
            errA = fortran_read(self._file)
            Z = fortran_read(self._file)
            errZ = fortran_read(self._file)
            data = fortran_read(self._file)
            if data is None:
                raise OSError(f"{self.filename}: truncated RESNUCLEi statistics")
            iso = fortran_read(self._file) if self.nisomers else None
            return (total, A, errA, Z, errZ, data, iso)
        finally:
            self._close()
