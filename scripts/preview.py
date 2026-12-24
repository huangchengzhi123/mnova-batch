"""Inspect processed Bruker 1r spectra in the original ppm frame. No Mnova dependency."""

from __future__ import annotations

import math
import random
import statistics
import struct
from dataclasses import dataclass
from pathlib import Path

from discovery import BatchError, Dataset, parameters

MAX_POINTS = 2_097_152
MAX_LABELS = 2000


@dataclass
class Trace:
    left: float
    step: float
    mhz: float
    values: list[float]
    notes: list[str]

    def ppm(self, i: int) -> float:
        return self.left - self.step * i

    def envelope(self, peaks: list[int], columns: int = 1400) -> list[list[float]]:
        """Keep the samples around the strongest peaks as well as bin extrema."""
        n = len(self.values)
        keep = {0, n - 1}
        if n <= 16384:
            keep.update(range(n))
        else:
            size = math.ceil(n / columns)
            for start in range(0, n, size):
                chunk = range(start, min(start + size, n))
                keep.add(min(chunk, key=self.values.__getitem__))
                keep.add(max(chunk, key=self.values.__getitem__))
            for i in sorted(peaks, key=lambda k: abs(self.values[k]), reverse=True)[:120]:
                keep.update(range(max(0, i - 32), min(n, i + 33)))
        return [[round(self.ppm(i), 10), float(f"{self.values[i]:.10g}")] for i in sorted(keep)]


def read_trace(item: Dataset) -> Trace:
    if item.problem:
        raise BatchError(item.problem)
    if item.kind != "bruker-1r":
        raise BatchError("Independent preview requires Bruker 1r and procs.")
    p = parameters(item.parts["1/pdata/1/procs"])
    try:
        n = int(p["SI"])
        left, mhz, sw = map(float, (p["OFFSET"], p["SF"], p["SW_P"]))
        order = {0: "<", 1: ">"}[int(p["BYTORDP"])]
        fmt = {0: "i", 2: "d"}[int(p["DTYPP"])]
        exponent = int(p.get("NC_PROC", "0"))
        start, stored = int(p.get("STSR", "0")), int(p.get("STSI", "0"))
    except (ValueError, KeyError) as e:
        raise BatchError(
            f"Missing or unsupported Bruker procs field ({e}). Check SI/SF/SW_p/OFFSET, BYTORDP and DTYPP."
        ) from e
    if start or stored not in (0, n):
        raise BatchError("Strip-transformed spectrum. Use Mnova to verify its ppm axis.")
    if not (
        4 <= n <= MAX_POINTS
        and abs(exponent) <= 128
        and 0 < mhz < 1e6
        and 0 < sw < 1e10
        and abs(left) < 1e8
        and math.isfinite(sw / mhz)
    ):
        raise BatchError("Invalid spectrum size, scaling or ppm parameters.")
    src = item.parts[item.entry]
    expected = n * struct.calcsize(fmt)
    if src.size != expected:
        raise BatchError(f"1r size {src.size} does not match {n} points ({expected} bytes).")
    buf = src.small(MAX_POINTS * 8)
    vals = [math.ldexp(float(pair[0]), exponent) for pair in struct.iter_unpack(order + fmt, buf)]
    if not all(math.isfinite(v) for v in vals):
        raise BatchError("Spectrum contains non-finite values.")
    notes = [] if "NC_PROC" in p else ["NC_proc missing. Intensity scale assumed 1."]
    if not item.nucleus:
        notes.append("Nucleus missing. Verify acquisition metadata.")
    if not item.solvent:
        notes.append("Solvent not specified.")
    if max(vals) == min(vals):
        raise BatchError("Flat trace. Inspect the acquisition and processing parameters.")
    return Trace(left, sw / (mhz * n), mhz, vals, notes)


def detect(trace: Trace, threshold: float = 8.0) -> dict:
    """A screening heuristic. No assignments, peak areas or forced references."""
    y = trace.values
    center = statistics.median(y)
    # Median |first difference| -> Gaussian sigma for independent noise.
    sigma = statistics.median(abs(y[i] - y[i - 1]) for i in range(1, len(y))) / 0.9538725524
    extent = max(abs(max(y) - center), abs(min(y) - center))
    cutoff = max(threshold * sigma, extent * 0.005)
    # Require a rise AND a fall. A height test alone calls small ripples on
    # the shoulders of strong lines separate peaks. Both passes are linear.
    prominence = max(0.65 * threshold * sigma, 0.0015 * extent)
    candidates = []
    for sign in (1, -1):
        valley = summit = sign * (y[0] - center)
        index = 0
        rising = False
        for i, v in enumerate(y):
            v = sign * (v - center)
            if not rising:
                valley = min(valley, v)
                if v - valley >= prominence:
                    summit, index, rising = v, i, True
            elif v > summit:
                summit, index = v, i
            elif summit - v >= prominence:
                if summit >= cutoff:
                    candidates.append(index)
                valley, rising = v, False
    notes = list(trace.notes)
    if len(candidates) > MAX_LABELS:
        notes.append(f"Peak list truncated to the {MAX_LABELS} strongest extrema.")
        candidates = sorted(candidates, key=lambda i: abs(y[i] - center), reverse=True)[:MAX_LABELS]
    peaks = [{"ppm": round(trace.ppm(i), 8), "intensity": y[i]} for i in sorted(candidates)]
    if not peaks:
        notes.append("No local extrema above threshold.")
    if min(y) - center < -0.15 * extent:
        notes.append("Strong negative signal. Check editing, phase and baseline.")
    if sigma == 0:
        notes.append("Difference noise estimate is zero. Using the relative cutoff.")
    return {
        "n": len(y),
        "mhz": trace.mhz,
        "left": trace.left,
        "step": trace.step,
        "right": trace.ppm(len(y) - 1),
        "noise": sigma,
        "cutoff": cutoff,
        "warnings": notes,
        "peaks": peaks,
        "trace": trace.envelope(candidates),
    }


def write_jcamp(path: Path, t: Trace, nucleus: str) -> None:
    """Emit uncompressed JCAMP-DX for interchange without personal metadata."""
    if not nucleus:
        raise BatchError("Need the nucleus to export JCAMP-DX.")
    factor = max(abs(min(t.values)), abs(max(t.values))) / 100_000_000
    y = [round(v / factor) for v in t.values]
    lines = [
        "##TITLE=Processed Bruker trace (Mnova Batch preview)",
        "##JCAMP-DX=5.00",
        "##DATA TYPE=NMR SPECTRUM",
        "##ORIGIN=Mnova Batch",
        "##OWNER=Anonymous",
        "##XUNITS=PPM",
        "##YUNITS=ARBITRARY UNITS",
        f"##.OBSERVE FREQUENCY={t.mhz:.12g}",
        f"##.OBSERVE NUCLEUS=^{nucleus}",
        "##XFACTOR=1",
        f"##YFACTOR={factor:.15g}",
        f"##FIRSTX={t.left:.15g}",
        f"##LASTX={t.ppm(len(y) - 1):.15g}",
        f"##FIRSTY={t.values[0]:.15g}",
        f"##DELTAX={-t.step:.15g}",
        f"##NPOINTS={len(y)}",
        "##XYDATA=(X++(Y..Y))",
    ]
    with path.open("x", encoding="ascii", newline="\n") as out:
        out.write("\n".join(lines) + "\n")
        for i in range(0, len(y), 5):
            out.write(f"{t.ppm(i):.13g} " + " ".join(map(str, y[i : i + 5])) + "\n")
        out.write("##END=\n")


def synthetic(root: Path) -> None:
    """Generate two deterministic processed spectra in opposite byte orders."""
    root.mkdir(parents=True, exist_ok=False)
    rng = random.Random(410)
    settings = [
        (
            "A - proton",
            "1H",
            400.0,
            10.0,
            12.0,
            8192,
            "<i",
            [
                (7.0, 1.0, 0.004),
                (3.25, 0.9, 0.005),
                (1.01758, 0.5, 0.003),
                (1.0, 1.0, 0.003),
                (0.98242, 0.5, 0.003),
            ],
        ),
        (
            "B - carbon",
            "13C",
            100.0,
            220.0,
            240.0,
            8192,
            ">d",
            [(175.0, 0.6, 0.09), (130.0, 1.0, 0.07), (62.5, 0.9, 0.075), (25.0, 0.65, 0.07)],
        ),
    ]
    for label, nuc, sf, left, width, n, fmt, peaks in settings:
        exp = root / label / "1"
        proc = exp / "pdata" / "1"
        proc.mkdir(parents=True)
        (exp / "acqus").write_text(
            f"##TITLE= Synthetic example only\n##$NUC1= <{nuc}>\n##$SFO1= {sf}\n"
            "##$SOLVENT= <unspecified>\n##$PULPROG= <synthetic>\n##END=\n",
            encoding="ascii",
        )
        (proc / "procs").write_text(
            f"##TITLE= Synthetic 1D\n##$SI= {n}\n##$SF= {sf}\n##$SW_p= {sf * width}\n"
            f"##$OFFSET= {left}\n##$AXNUC= <{nuc}>\n##$BYTORDP= {int(fmt[0] == '>')}\n"
            f"##$DTYPP= {2 if fmt[1] == 'd' else 0}\n##$NC_proc= 0\n##$STSR= 0\n##$STSI= {n}\n"
            f"##$XDIM= {n}\n##END=\n",
            encoding="ascii",
        )
        with (proc / "1r").open("xb") as out:
            for i in range(n):
                x = left - width * i / n
                y = sum(h / (1 + ((x - p) / w) ** 2) for p, h, w in peaks)
                out.write(struct.pack(fmt, round(1e6 * (y + rng.gauss(0.0, 0.00045)))))
