"""Create local reports without network resources or executable input values."""

from __future__ import annotations

import csv
import json
import secrets
from pathlib import Path

from checks import AREA_HEADER, PEAK_HEADER, regular, require
from discovery import digest_file

HEADINGS = (
    "source",
    "id",
    "kind",
    "nucleus",
    "solvent",
    "pulse",
    "status",
    "peak_count",
    "integral_count",
    "version",
    "duplicate_of",
    "operations",
    "warnings",
    "error",
)


def csv_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = " | ".join(map(str, value))
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r", "\n")):
        return "'" + text
    return text


def render(summary: dict) -> str:
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    data = json.dumps(summary, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return template.replace(
        "/*BATCH_JSON*/",
        data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026"),
    )


def merge_tables(folder: Path, summary: dict, suffix: str) -> None:
    preview = summary["kind"] == "preview"
    targets = {"peaks.csv": ["ppm", "intensity"] if preview else PEAK_HEADER}
    if not preview:
        targets["integrals.csv"] = AREA_HEADER
    written = []
    for filename, header in targets.items():
        name = "all-" + filename
        output = folder / (name + suffix)
        total = 0
        with output.open("x", encoding="utf-8-sig", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(["source", "id", "status", "nucleus", "solvent", *header])
            for item in summary["items"]:
                if filename not in item["files"]:
                    continue
                src = regular(folder / "jobs" / item["id"] / filename)
                require(
                    digest_file(src) == item["sha256"][filename],
                    "Table changed during aggregation.",
                )
                with src.open(encoding="utf-8-sig", newline="") as f:
                    rows = csv.reader(f)
                    require(next(rows, None) == header, "Unexpected aggregate table header.")
                    for row in rows:
                        nuc, solvent = item["nucleus"], item["solvent"]
                        if not preview:
                            spectrum = item["spectra"][int(row[0]) - 1]
                            nuc = "/".join(spectrum["nuclei"])
                            solvent = spectrum["solvent"] or solvent
                        fields = [item["source"], item["id"], item["status"], nuc, solvent]
                        writer.writerow([*(csv_value(v) for v in fields), *row])
                        total += 1
        if suffix:
            output.replace(folder / name)
        if total:
            written.append(name)
    summary["tables"] = written


def write_reports(folder: Path, summary: dict, *, refresh: bool = False):
    suffix = "-" + secrets.token_hex(8) if refresh else ""
    merge_tables(folder, summary, suffix)
    table = folder / ("summary.csv" + suffix)
    page = folder / ("report.html" + suffix)
    with table.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(HEADINGS)
        for r in summary["items"]:
            row = dict(r)
            if row.get("spectra") and not row["nucleus"]:
                row["nucleus"] = "/".join(row["spectra"][0]["nuclei"])
            writer.writerow([csv_value(row.get(k)) for k in HEADINGS])
    with page.open("x", encoding="utf-8", newline="\n") as out:
        out.write(render(summary))
    if refresh:
        table.replace(folder / "summary.csv")
        page.replace(folder / "report.html")
