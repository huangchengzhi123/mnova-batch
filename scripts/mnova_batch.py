#!/usr/bin/env python3
"""Local command line for Mnova Batch. All successful commands print JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from batch import RECIPES, VERSION, demo, execute, smoke, verify
from discovery import CHOICES, discover
from runner import doctor


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Plan, process and check NMR spectra locally in MestReNova."
    )
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(required=True, dest="command")

    def binary(a):
        a.add_argument(
            "--mnova",
            type=Path,
            metavar="EXE",
            help="Absolute path to MestReNova. Defaults to MNOVA_EXE or detection.",
        )

    def out(a):
        a.add_argument(
            "--out",
            type=Path,
            required=True,
            help="New folder outside the input and skill directories.",
        )

    binary(sub.add_parser("doctor", help="Inspect the installation without launching Mnova."))
    acceptance = sub.add_parser(
        "smoke", help="Test licensed Mnova on synthetic 1H and 13C JCAMP-DX."
    )
    out(acceptance)
    binary(acceptance)
    acceptance.add_argument("--timeout", type=int, default=120)
    out(
        sub.add_parser(
            "demo", help="Generate two synthetic 1r spectra, offline results and a native plan."
        )
    )
    check = sub.add_parser("verify", help="Check native receipts, files or preview outputs.")
    check.add_argument("folder", type=Path)
    check.add_argument(
        "--refresh",
        action="store_true",
        help="Regenerate summary and HTML for a trusted run you own.",
    )
    check.add_argument("--details", action="store_true")
    for name, help_text in [
        ("scan", "List datasets and skipped files without writing."),
        ("preview", "Screen Bruker 1r locally without launching Mnova."),
        ("plan", "Stage inputs and write a reviewable Mnova script."),
        ("run", "Stage a new batch, launch Mnova and check each export."),
    ]:
        a = sub.add_parser(name, help=help_text)
        a.add_argument("source", type=Path, help="Experiment, data tree, file or ZIP.")
        a.add_argument(
            "--source-mode",
            dest="mode",
            choices=("auto", "processed", "all") if name == "preview" else CHOICES,
            default="auto",
            help="auto selects one representation per Bruker experiment.",
        )
        a.add_argument(
            "--include",
            default="*",
            help="Case-sensitive glob for relative dataset names, using /.",
        )
        if name == "scan":
            continue
        out(a)
        a.add_argument("--details", action="store_true", help="Print all result rows.")
        a.add_argument(
            "--expect",
            default="",
            metavar="NUCLEUS",
            help="Reject unexpected observed nuclei, e.g. 1H.",
        )
        if name == "preview":
            a.add_argument(
                "--threshold",
                type=float,
                default=8.0,
                help="Noise multiplier for local peak screening (3 to 100).",
            )
            continue
        a.add_argument(
            "--recipe",
            choices=RECIPES,
            default="preserve",
            help="Default keeps Mnova's import processing.",
        )
        a.add_argument(
            "--template", type=Path, help="Trusted Mnova .mnp file for --recipe template."
        )
        a.add_argument(
            "--integrate",
            action="store_true",
            help="Enable automatic 1H integration with routine-1d or peaks-1d.",
        )
        a.add_argument(
            "--retry-from", type=Path, help="Skip verified, unchanged samples from a native run."
        )
        if name == "run":
            binary(a)
            a.add_argument(
                "--timeout",
                type=int,
                default=600,
                help="Wait for this many seconds without force-quitting.",
            )
    return p


def digest(result: dict, folder: Path, details: bool = False) -> dict:
    out = {k: v for k, v in result.items() if k not in {"items", "skipped", "issues"}}
    out["out"] = str(folder.resolve())
    out["skipped_count"] = len(result["skipped"])
    out["issue_count"] = len(result["issues"])
    out["issues"] = result["issues"] if details else result["issues"][:10]
    out["review_count"] = sum(bool(i["warnings"]) for i in result["items"])
    if details:
        out.update(items=result["items"], skipped=result["skipped"])
    else:
        out["failures"] = [
            {"source": i["source"], "error": i["error"]} for i in result["items"] if i["error"]
        ][:10]
    return out


def respond(options: dict) -> tuple[dict, int]:
    command = options.pop("command")
    details = options.pop("details", False)
    if command == "doctor":
        info = doctor(options["mnova"])
        return info, 0 if info["ready"] else 3
    if command == "scan":
        report = discover(**options).report()
        return report, 0 if report["selected"] and not report["issues"] and not any(
            d["error"] for d in report["datasets"]
        ) else 1
    if command == "verify":
        folder = options["folder"]
        summary = verify(folder, refresh=options["refresh"])
    elif command == "demo":
        folder = options["out"] / "preview"
        summary = demo(options["out"])
    elif command == "smoke":
        folder = options["out"] / "native"
        summary = smoke(options["out"], options["mnova"], options["timeout"])
    else:
        folder = options["out"]
        if "mnova" in options:
            options["binary"] = options.pop("mnova")
        summary = execute(command, **options)
    answer = digest(summary, folder, details)
    if command == "demo":
        answer["native_plan"] = str((folder.parent / "plan" / "bridge.qs").resolve())
    if command == "plan":
        answer["prepared"] = not summary["issues"] and not summary["counts"].get("failed")
        return answer, 0 if answer["prepared"] else 1
    if "blocked" in summary["counts"]:
        return answer, 3
    return answer, 0 if answer["ok"] else 1


def main(args: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    values = vars(parser().parse_args(args))
    try:
        result, code = respond(values)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return code
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        IndexError,
        OverflowError,
        RuntimeError,
    ) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
