"""Read-only checks for a run folder. Never execute instructions from a manifest."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from pathlib import Path

from discovery import BatchError, digest_file, is_link

SCHEMA = "mnova-batch/1"
HEXDIGEST = re.compile(r"[a-f0-9]{64}")
JOB_ID = re.compile(r"s-[0-9a-f]{16}")
TOKEN = re.compile(r"[a-f0-9]{32}")
PEAK_HEADER = ["item", "trace", "f1_ppm", "f2_ppm", "intensity"]
AREA_HEADER = ["item", "trace", "min_ppm", "max_ppm", "raw_integral"]
ARTIFACTS = ("spectrum.mnova", "spectrum.pdf", "peaks.csv", "integrals.csv", "result.json")
PASSES = {"verified", "preview", "previously_verified"}
BAD = (OSError, ValueError, TypeError, KeyError, OverflowError, IndexError, csv.Error)


def require(value: object, message: str) -> None:
    if not value:
        raise BatchError(message)


def regular(path: Path) -> Path:
    require(path.is_file() and not is_link(path), f"Missing or linked file: {path.name}")
    return path


def load_json(path: Path, limit: int = 8 * 1024 * 1024) -> dict:
    require(regular(path).stat().st_size <= limit, "JSON size limit exceeded.")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    require(type(data) is dict, "Expected a JSON object.")
    return data


def safe_input(case: Path, key: str) -> Path:
    root = case / "input"
    require(
        isinstance(key, str)
        and re.fullmatch(r"[a-z0-9.]+(?:/[a-z0-9.]+){0,3}", key)
        and all(not p.startswith(".") and not p.endswith(".") for p in key.split("/")),
        "Invalid staged file path.",
    )
    require(root.is_dir() and not is_link(root), "Missing input staging directory.")
    for part in key.split("/"):
        root = root / part
        require(not is_link(root), "Link in staged data.")
    return regular(root)


def manifest(folder: Path) -> dict:
    require(folder.is_dir() and not is_link(folder), "No regular batch directory.")
    b = load_json(folder / "batch.json", 64 * 1024 * 1024)
    require(b["schema"] == SCHEMA and TOKEN.fullmatch(b["run"]), "Unrecognized batch format.")
    require(
        b["kind"] in {"native", "preview"} and isinstance(b["settings"], dict),
        "Invalid batch type.",
    )
    require(isinstance(b["jobs"], list) and b["jobs"], "Batch contains no jobs.")
    require(
        (folder / "jobs").is_dir() and not is_link(folder / "jobs"),
        "Missing or linked jobs directory.",
    )
    seen = set()
    for j in b["jobs"]:
        require(
            JOB_ID.fullmatch(j["id"]) and j["id"] not in seen,
            "Invalid or duplicate job identifier.",
        )
        seen.add(j["id"])
        require(
            isinstance(j["source"], str) and isinstance(j.get("error"), str),
            "Invalid source record.",
        )
        require(isinstance(j["hashes"], dict), "Missing file hashes.")
    return b


def _table(path: Path, header: list[str], count: int, spectra: list[dict]) -> list[list[float]]:
    require(type(count) is int and count >= 0, "Invalid table count.")
    require(regular(path).stat().st_size <= 128 * 1024**2, "Oversized CSV.")
    strongest = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        data = csv.reader(f, strict=True)
        require(next(data, None) == header, "Wrong header in " + path.name)
        n = 0
        for row in data:
            n += 1
            require(len(row) == len(header), "Unexpected CSV width.")
            i, t = int(row[0]), int(row[1])
            require(
                1 <= i <= len(spectra) and 1 <= t <= spectra[i - 1]["traces"],
                "CSV spectrum index out of range.",
            )
            dims = spectra[i - 1]["dimensions"]
            if header == PEAK_HEADER:
                require(dims in (1, 2) and (row[3] == "") == (dims == 1), "Inconsistent peak axes.")
            else:
                require(dims == 1 and float(row[2]) <= float(row[3]), "Invalid integral region.")
            require(
                all(
                    math.isfinite(float(v))
                    for k, v in enumerate(row[2:])
                    if not (header == PEAK_HEADER and dims == 1 and k == 1)
                ),
                "Non-finite CSV value.",
            )
            if i == 1 and t == 1 and dims == 1 and header == PEAK_HEADER and len(strongest) < 2000:
                strongest.append([float(row[2]), float(row[4])])
        require(n == count, f"{path.name} contains {n} rows. Expected {count}.")
    return strongest


def check_staging(case: Path, j: dict) -> None:
    require(j["hashes"] and j["entry"] in j["hashes"], "Missing input fingerprints.")
    for key, h in j["hashes"].items():
        require(
            HEXDIGEST.fullmatch(h) and digest_file(safe_input(case, key)) == h,
            "Staged input changed.",
        )


def _native(case: Path, b: dict, j: dict) -> dict:
    check_staging(case, j)
    r = load_json(case / "result.json")
    require(
        r.get("run") == b["run"] and r.get("id") == j["id"],
        "Result belongs to another sample or run.",
    )
    require(r["status"] == "ok", str(r.get("error", "Mnova reported an error."))[:360])
    require(r["reopened"] is True and r["version"], "No native reopen receipt.")
    spectra = r["spectra"]
    require(isinstance(spectra, list) and spectra, "No spectrum in native result.")
    for s in spectra:
        require(
            s["dimensions"] == len(s["nuclei"]) == len(s["points"]) > 0
            and all(type(v) is int and v > 0 for v in [*s["points"], s["traces"]]),
            "Invalid dimensions or empty data.",
        )
        if b["settings"]["expect"]:
            require(s["nuclei"][-1] == b["settings"]["expect"], "Unexpected nucleus.")
    require(regular(case / "spectrum.mnova").stat().st_size > 64, "Empty Mnova document.")
    with regular(case / "spectrum.pdf").open("rb") as pdf:
        require(pdf.read(5) == b"%PDF-", "Not a PDF export.")
        end = pdf.seek(0, 2)
        pdf.seek(max(0, end - 1024))
        require(end > 100 and b"%%EOF" in pdf.read(), "Incomplete PDF export.")
    sticks = _table(case / "peaks.csv", PEAK_HEADER, r["peak_count"], spectra)
    _table(case / "integrals.csv", AREA_HEADER, r["integral_count"], spectra)
    require(
        isinstance(r["warnings"], list) and isinstance(r["operations"], list), "Invalid receipt."
    )
    warnings = list(map(str, r["warnings"]))
    if j["nucleus"] and spectra[0]["nuclei"][-1] != j["nucleus"]:
        warnings.append("Imported nucleus differs from the source metadata. Review the export.")
    if any(not s["solvent"] for s in spectra):
        warnings.append("Check solvent metadata.")
    return {
        "status": "verified",
        "peak_count": r["peak_count"],
        "integral_count": r["integral_count"],
        "spectra": spectra,
        "version": str(r["version"]),
        "warnings": warnings,
        "operations": r["operations"],
        "files": list(ARTIFACTS),
        "plot": sticks,
        "plot_kind": "sticks",
    }


def _preview(case: Path, b: dict, j: dict) -> dict:
    d = load_json(case / "preview.json")
    require(
        d["run"] == b["run"] and d["id"] == j["id"], "Preview belongs to another sample or run."
    )
    n = len(d["peaks"])
    require(
        d["n"] > 0 and d["step"] > 0 and d["left"] > d["right"] and len(d["trace"]) >= 2,
        "Preview data are incomplete.",
    )
    files = ["preview.json", "peaks.csv"]
    with regular(case / "peaks.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        require(next(rows, None) == ["ppm", "intensity"], "Missing preview table header.")
        for p in d["peaks"]:
            require(
                next(rows, None) == [str(p["ppm"]), str(p["intensity"])], "Peak table mismatch."
            )
        require(next(rows, None) is None, "Extra rows in preview table.")
    if j["nucleus"]:
        require(
            regular(case / "trace.jdx").stat().st_size > 100, "Missing JCAMP-DX interchange file."
        )
        files.append("trace.jdx")
    return {
        "status": "preview",
        "peak_count": n,
        "integral_count": None,
        "files": files,
        "warnings": d["warnings"],
        "plot": d["trace"],
        "plot_kind": "line",
        "labels": [[p["ppm"], p["intensity"]] for p in d["peaks"][:2000]],
        "axis": {k: d[k] for k in ["n", "left", "right", "step", "mhz", "noise", "cutoff"]},
    }


def inspect_run(folder: Path, *, pending: str = "pending", plots: bool = False) -> dict:
    b = manifest(folder)
    rows = []
    issues = list(b.get("issues", []))
    sealed = {}
    if (folder / "checksums.json").exists():
        seals = load_json(folder / "checksums.json", 64 * 1024**2)
        require(seals["run"] == b["run"], "Checksums belong to another run.")
        sealed = seals["jobs"]
    if b["kind"] == "native":
        for file, digest in [
            ("bridge.qs", b["bridge_sha256"]),
            ("processing.mnp", b["settings"]["template_sha256"]),
        ]:
            if digest and digest_file(regular(folder / file)) != digest:
                raise BatchError(f"Changed {file}. Regenerate from the original input.")
    runnable = sum(1 for j in b["jobs"] if not j["error"] and not j.get("reuse"))
    began = (folder / "started.json").exists()
    done = (folder / "done.json").exists()
    session = {}
    if b["kind"] == "native" and (began or done):
        try:
            start = load_json(folder / "started.json")
            require(start["run"] == b["run"], "Wrong start receipt.")
            session = {"version": start["version"], "nmr_api": start["nmr_api"]}
            finish = load_json(folder / "done.json")
            require(
                finish["run"] == b["run"]
                and finish["receipts"] == runnable
                and finish["version"] == start["version"],
                "Batch receipt count or version mismatch.",
            )
            require(start["nmr_api"] is True and finish["nmr_api"] is True, "NMR API unavailable.")
            session["complete"] = True
        except BAD as exc:
            issues.append({"source": "Mnova", "error": str(exc)})
    # Share the inline plot budget across the whole batch. Keep at least a
    # small overview for every sample, even when more than 100 are present.
    budget = max(250, 500_000 // len(b["jobs"]))
    for j in b["jobs"]:
        case = folder / "jobs" / j["id"]
        row = {k: j[k] for k in ("id", "source", "kind", "nucleus", "solvent", "pulse", "error")}
        row.update({"status": "failed", "warnings": [], "files": []})
        try:
            if j["error"]:
                pass
            elif j.get("reuse"):
                require(TOKEN.fullmatch(j["reuse"]), "Bad previous-run identifier.")
                row.update(status="previously_verified", previous_run=j["reuse"])
            else:
                require(case.is_dir() and not is_link(case), "Missing or linked sample folder.")
                if b["kind"] == "preview":
                    row.update(_preview(case, b, j))
                elif not (case / "result.json").exists() and not (began or done):
                    check_staging(case, j)
                    require(j["id"] not in sealed, "Missing a previously verified result.")
                    row["status"] = pending
                else:
                    data = _native(case, b, j)
                    require(
                        began
                        and data["version"] == session.get("version")
                        and session.get("nmr_api") is True,
                        "Missing corresponding NMR start receipt.",
                    )
                    row.update(data)
                if row["files"]:
                    hashes = {f: digest_file(regular(case / f)) for f in row["files"]}
                    require(
                        j["id"] not in sealed or sealed[j["id"]] == hashes,
                        "Export changed after verification.",
                    )
                    row["sha256"] = hashes
        except BAD as exc:
            row.update(status="failed", error=str(exc)[:420], files=[])
        if j.get("duplicate_of"):
            row["duplicate_of"] = j["duplicate_of"]
            row["warnings"].append(
                "Identical input and companion files to "
                + str(j["duplicate_of"])
                + ". Both sources retained."
            )
        size = len(row.get("plot", []))
        if not plots or row["status"] == "failed":
            row.pop("plot", None)
            row.pop("labels", None)
        elif size > budget and row.get("plot_kind") == "line":
            points = row["plot"]
            width = math.ceil(2 * size / budget)
            keep = {0, size - 1}
            for i in range(0, size, width):
                indices = range(i, min(size, i + width))
                keep.add(max(indices, key=lambda k: points[k][1]))
                keep.add(min(indices, key=lambda k: points[k][1]))
            row["plot"] = [points[i] for i in sorted(keep)]
            row["labels"] = sorted(row["labels"], key=lambda p: abs(p[1]), reverse=True)[
                : min(budget, 240)
            ]
        rows.append(row)
    if b["kind"] == "native" and runnable and not began and pending not in ("planned", "blocked"):
        issues.append(
            {
                "source": "Mnova",
                "error": "No start receipt. Check launch, license and script access.",
            }
        )
    counts = dict(Counter(r["status"] for r in rows))
    return {
        "schema": SCHEMA,
        "run": b["run"],
        "kind": b["kind"],
        "settings": b["settings"],
        "selected": len(rows),
        "counts": counts,
        "items": rows,
        "session": session,
        "issues": issues,
        "skipped": b["skipped"],
        "ok": not issues and all(k in PASSES for k in counts),
    }
