"""Check complete local 1r spectra against nmrglue. Never downloads or uploads data."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import warnings
from pathlib import Path

import nmrglue as ng
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from discovery import discover
from preview import read_trace, write_jcamp


def compare(root: Path) -> dict:
    inventory = discover(root, mode="processed", preview=True)
    if not inventory.items or inventory.issues:
        raise ValueError("Use a local folder of complete, uncompressed 1r and procs files.")
    results = []
    for item in inventory.items:
        src = item.parts[item.entry]
        if src.member:
            raise ValueError("Extract archives to a trusted folder for this comparison.")
        trace = read_trace(item)
        params, values = ng.bruker.read_pdata(str(src.path.parent), read_acqus=False)
        # Only the processing files are needed for the ppm scale.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=".*referencing.*")
            axis = ng.fileiobase.uc_from_udic(ng.bruker.guess_udic(params, values)).ppm_scale()
        actual = np.asarray(trace.values)
        np.testing.assert_array_equal(values, actual)
        x = np.asarray([trace.ppm(i) for i in range(len(values))])
        np.testing.assert_allclose(axis, x, rtol=0, atol=1e-10)
        with tempfile.TemporaryDirectory() as folder:
            jdx = Path(folder) / "trace.jdx"
            write_jcamp(jdx, trace, item.nucleus)
            _, y = ng.jcampdx.read(str(jdx))
            if np.shape(y) != actual.shape:
                raise ValueError("Unexpected JCAMP-DX point count.")
            rel = float(np.max(np.abs(actual - y)) / np.max(np.abs(actual)))
            if rel > 5.01e-9 or np.argmax(y) != np.argmax(actual):
                raise ValueError("JCAMP-DX error or changed maximum position.")
        results.append(
            {
                "source": item.label,
                "points": len(values),
                "max_abs_ppm_error": float(np.max(np.abs(x - axis))),
                "jcamp_max_error_over_max_abs_intensity": rel,
            }
        )
    return {
        "nmrglue": ng.__version__,
        "spectra": len(results),
        "points": sum(r["points"] for r in results),
        "max_abs_ppm_error": max(r["max_abs_ppm_error"] for r in results),
        "results": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(compare(parser.parse_args().folder), indent=2))
