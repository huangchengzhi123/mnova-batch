"""Batch orchestration shared by command-line and MCP callers."""

from __future__ import annotations

import csv
import json
import math
import secrets
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from checks import SCHEMA, inspect_run, load_json, manifest, require
from discovery import (
    BatchError,
    Dataset,
    Source,
    archive_session,
    digest_file,
    discover,
    is_link,
    normal_nucleus,
)
from preview import detect, read_trace, synthetic, write_jcamp
from runner import SCRIPT_DIR, doctor, launch, render_bridge

VERSION = "0.1.0"
RECIPES = ("preserve", "routine-1d", "peaks-1d", "template")
DATA_ERRORS = (
    OSError,
    ValueError,
    OverflowError,
    RuntimeError,
    zipfile.BadZipFile,
    NotImplementedError,
)


def write_json(path: Path, data: dict, *, replace: bool = False) -> None:
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if replace:
        temp = path.with_name("." + path.name + "-" + secrets.token_hex(8))
        with temp.open("x", encoding="utf-8", newline="\n") as f:
            f.write(raw)
        temp.replace(path)
    else:
        with path.open("x", encoding="utf-8", newline="\n") as f:
            f.write(raw)


def prepare_root(out: Path, source: Path) -> Path:
    target = out.resolve()
    require(
        not out.exists() and not out.is_symlink(), "Output already exists. Choose a new run folder."
    )
    require(not target.is_relative_to(source.resolve()), "Output must be outside the input tree.")
    require(
        not target.is_relative_to(SCRIPT_DIR.parent), "Keep batches outside the skill directory."
    )
    return target


def _settings(
    action: str, recipe: str, template: Path | None, expect: str, integrate: bool, threshold: float
) -> dict:
    if action == "preview":
        require(math.isfinite(threshold) and 3 <= threshold <= 100, "Threshold must be 3 to 100.")
        require(
            not template and not integrate and recipe == "preserve",
            "Preview reads existing 1r data.",
        )
        return {"recipe": "1r screening", "threshold": threshold, "expect": normal_nucleus(expect)}
    require(recipe in RECIPES, "Unknown recipe.")
    require(
        (recipe == "template") == (template is not None),
        "Use --recipe template and --template FILE.mnp together.",
    )
    require(
        not integrate or recipe in ("routine-1d", "peaks-1d"), "--integrate requires a 1D recipe."
    )
    if template:
        require(
            template.is_file()
            and not is_link(template)
            and template.suffix.lower() == ".mnp"
            and 0 < template.stat().st_size <= 16 * 1024 * 1024,
            "Choose a regular, nonempty .mnp file up to 16 MiB.",
        )
    return {
        "recipe": recipe,
        "integrate": integrate,
        "expect": normal_nucleus(expect),
        "template_sha256": digest_file(template) if template else "",
        "adapter_sha256": digest_file(SCRIPT_DIR / "engine.qs"),
    }


def _eligible(previous: Path | None, settings: dict) -> tuple[str, dict]:
    if previous is None:
        return "", {}
    old = manifest(previous)
    require(
        old["kind"] == "native" and old["settings"] == settings,
        "Retry needs an earlier native run with the same recipe, flags and adapter.",
    )
    verified = inspect_run(previous)
    checks = previous / "checksums.json"
    sealed = load_json(checks, 64 * 1024**2)["jobs"] if checks.exists() else {}
    good = {
        row["id"]
        for row in verified["items"]
        if row["status"] == "verified" and row["id"] in sealed
    }
    return old["run"], {job["id"]: job["hashes"] for job in old["jobs"] if job["id"] in good}


def _preflight(item: Dataset, options: dict) -> None:
    if item.problem:
        raise BatchError(item.problem)
    if options["expect"] and item.nucleus and item.nucleus != options["expect"]:
        raise BatchError("Nucleus differs from the requested selection.")
    if options["recipe"] == "1r screening" and options["expect"] and not item.nucleus:
        raise BatchError("Cannot confirm requested nucleus.")
    if options["recipe"] == "peaks-1d":
        require(item.kind not in ("bruker-ser", "bruker-2rr"), "peaks-1d requires one 1D spectrum.")
    if options["recipe"] == "routine-1d":
        require(
            item.kind in ("bruker-fid", "varian"), "routine-1d needs a raw Bruker or Varian FID."
        )
        require(item.nucleus in ("", "1H", "13C"), "Unsupported nucleus for routine-1d.")
        require(
            not any(
                t in item.pulse.lower()
                for t in ("dept", "jmod", "apt", "hmbc", "hsqc", "cosy", "noesy", "roesy")
            ),
            "Use a dedicated recipe for edited or multidimensional data.",
        )


def _make_preview(case: Path, item: Dataset, token: str, options: dict) -> None:
    trace = read_trace(item)
    data = detect(trace, options["threshold"])
    data.update(run=token, id=item.id)
    write_json(case / "preview.json", data)
    with (case / "peaks.csv").open("x", encoding="utf-8", newline="") as f:
        table = csv.writer(f)
        table.writerow(["ppm", "intensity"])
        for peak in data["peaks"]:
            table.writerow([peak["ppm"], peak["intensity"]])
    if item.nucleus:
        write_jcamp(case / "trace.jdx", trace, item.nucleus)


def publish_local(folder: Path, summary: dict, *, refresh: bool = False) -> dict:
    from reports import write_reports

    sealed = {
        i["id"]: i["sha256"]
        for i in summary["items"]
        if i.get("sha256") and i["status"] in ("verified", "preview")
    }
    checks = folder / "checksums.json"
    if sealed and not checks.exists():
        write_json(checks, {"run": summary["run"], "jobs": sealed})
    elif refresh and sealed:
        # Extend a partial run without replacing the baseline of a previous export.
        original = load_json(checks, 64 * 1024**2)
        if sealed.keys() - original["jobs"].keys():
            original["jobs"] = {**sealed, **original["jobs"]}
            write_json(checks, original, replace=True)
    write_reports(folder, summary, refresh=refresh)
    for r in summary["items"]:
        r.pop("plot", None)
        r.pop("labels", None)
    write_json(folder / "summary.json", summary, replace=refresh)
    return summary


@archive_session()
def execute(
    action: str,
    source: Path,
    out: Path,
    *,
    mode: str = "auto",
    include: str = "*",
    recipe: str = "preserve",
    template: Path | None = None,
    expect: str = "",
    integrate: bool = False,
    threshold: float = 8.0,
    binary: Path | None = None,
    timeout: int = 600,
    retry_from: Path | None = None,
) -> dict:
    require(action in {"plan", "run", "preview"}, "Unknown action.")
    require(not expect or normal_nucleus(expect), "Invalid expected nucleus.")
    require(1 <= timeout <= 86400, "Timeout must be 1 to 86400 seconds.")
    preview = action == "preview"
    require(not (preview and retry_from), "Retry is for native runs.")
    out = prepare_root(out, source)
    settings = _settings(action, recipe, template, expect, integrate, threshold)
    previous, existing = _eligible(retry_from, settings)
    inventory = discover(source, mode, include, preview=preview)
    if not inventory.items:
        msg = "No selected datasets. " + (
            "Preview needs Bruker 1r + procs." if preview else "Check file type and filters."
        )
        if inventory.issues:
            msg += " " + inventory.issues[0]["error"]
        raise BatchError(msg)
    token = secrets.token_hex(16)
    b = {
        "schema": SCHEMA,
        "version": VERSION,
        "run": token,
        "kind": "preview" if preview else "native",
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": settings,
        "jobs": [],
        "issues": inventory.issues,
        "skipped": inventory.skipped,
    }
    out.mkdir(parents=True, exist_ok=False)
    (out / "jobs").mkdir()
    if template:
        copied = Source(template, template.stat().st_size).fingerprint(out / "processing.mnp")
        require(copied == settings["template_sha256"], "The template changed during staging.")
    seen = {}
    for item in inventory.items:
        row = item.row()
        row.update(entry=item.entry, hashes={})
        b["jobs"].append(row)
        case = out / "jobs" / item.id
        try:
            _preflight(item, settings)
            if existing.get(item.id) and item.stage() == existing[item.id]:
                row["reuse"] = previous
                row["hashes"] = existing[item.id]
                continue
            case.mkdir()
            if preview:
                row["hashes"] = item.stage()
                _make_preview(case, item, token, settings)
            else:
                row["hashes"] = item.stage(case / "input")
            content = tuple(sorted(row["hashes"].items()))
            if content in seen:
                row["duplicate_of"] = seen[content]
            else:
                seen[content] = item.id
        except DATA_ERRORS as exc:
            row["error"] = str(exc)[:420]
    if not preview:
        bridge = render_bridge(out, b)
        b["bridge_sha256"] = digest_file(bridge)
    write_json(out / "batch.json", b)
    pending = "planned"
    launch_info = None
    if action == "run" and any(not j["error"] and not j.get("reuse") for j in b["jobs"]):
        install = doctor(binary)
        if not install["ready"]:
            pending = "blocked"
            launch_info = {"status": "blocked", "error": install["error"]}
        else:
            pending = "pending"
            try:
                launch_info = launch(Path(install["binary"]), bridge, timeout)
            except OSError as exc:
                launch_info = {"status": "blocked", "error": str(exc)}
                pending = "blocked"
        write_json(out / "launch.json", launch_info)
    summary = inspect_run(out, pending=pending, plots=True)
    if action == "plan":
        summary["prepared"] = not summary["issues"] and not summary["counts"].get("failed")
    if launch_info:
        summary["launch"] = launch_info
        if launch_info.get("returncode", 0) != 0 or launch_info["status"] != "exited":
            summary["ok"] = False
            summary["issues"].append(
                {
                    "source": "Launcher",
                    "error": launch_info.get(
                        "error", f"Mnova exit code {launch_info.get('returncode')}"
                    ),
                }
            )
    return publish_local(out, summary)


def verify(folder: Path, refresh: bool = False) -> dict:
    summary = inspect_run(folder, plots=refresh)
    if refresh:
        publish_local(folder, summary, refresh=True)
    return summary


def demo(out: Path) -> dict:
    require(not out.resolve().is_relative_to(SCRIPT_DIR.parent), "Keep the demo outside the skill.")
    require(not out.exists() and not out.is_symlink(), "Choose a new demo directory.")
    synthetic(out / "data")
    results = execute("preview", out / "data", out / "preview")
    require(results["ok"], "Synthetic preview failed.")
    execute("plan", out / "data", out / "plan")
    return results


def smoke(out: Path, binary: Path | None, timeout: int = 120) -> dict:
    """Local acceptance test. Only native receipts and real reopens can pass."""
    require(
        not out.resolve().is_relative_to(SCRIPT_DIR.parent), "Keep test files outside the skill."
    )
    require(not out.exists() and not out.is_symlink(), "Choose a new test directory.")
    require(1 <= timeout <= 86400, "Invalid timeout.")
    synthetic(out / "generated")
    offline = execute("preview", out / "generated", out / "preview")
    require(offline["ok"], "The synthetic preview did not pass.")
    exchange = out / "jcamp"
    exchange.mkdir()
    for sample in offline["items"]:
        shutil.copyfile(
            out / "preview" / "jobs" / sample["id"] / "trace.jdx",
            exchange / (sample["nucleus"] + ".jdx"),
        )
    result = execute("run", exchange, out / "native", binary=binary, timeout=timeout)
    expected = {"1H.jdx": "1H", "13C.jdx": "13C"}
    accepted = {}
    for r in result["items"]:
        s = r.get("spectra", [])
        accepted[r["source"]] = bool(
            r["status"] == "verified"
            and len(s) == 1
            and s[0]["nuclei"] == [expected.get(r["source"])]
            and s[0]["points"] == [8192]
            and s[0]["traces"] == 1
        )
    result["acceptance"] = accepted
    result["ok"] = bool(result["ok"] and set(accepted) == set(expected) and all(accepted.values()))
    write_json(
        out / "acceptance.json",
        {
            "passed": result["ok"],
            "checked": accepted,
            "run": result["run"],
            "scope": "Synthetic JCAMP-DX import and native export/reopen",
        },
    )
    return result
