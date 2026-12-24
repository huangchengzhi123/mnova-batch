#!/usr/bin/env python3
"""Copy just the skill's runtime files into a client or project. No downloads."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "mnova-batch"
CLIENTS = {
    "agents": ".agents",
    "codex": ".codex",
    "claude": ".claude",
    "cursor": ".cursor",
    "gemini": ".gemini",
    "copilot": ".copilot",
}
FILES = (
    "SKILL.md",
    "LICENSE",
    "agents/openai.yaml",
    "references/workflows.md",
    "scripts/mnova_batch.py",
    "scripts/discovery.py",
    "scripts/runner.py",
    "scripts/preview.py",
    "scripts/checks.py",
    "scripts/reports.py",
    "scripts/report.html",
    "scripts/batch.py",
    "scripts/engine.qs",
    "scripts/mcp_server.py",
    "scripts/requirements-mcp.txt",
)


def location(client: str, project: Path | None = None) -> Path:
    if project:
        if not project.is_dir():
            raise ValueError("Select an existing project folder.")
        key = {"codex": ".agents", "copilot": ".github"}.get(client, CLIENTS[client])
        return project.resolve() / key / "skills"
    if client == "codex" and os.environ.get("CODEX_HOME"):
        return Path(os.environ["CODEX_HOME"]).expanduser().resolve() / "skills"
    return Path.home() / CLIENTS[client] / "skills"


def sums(root: Path) -> dict:
    fingerprints = {}
    for rel in FILES:
        src = root / rel
        if not src.is_file() or src.is_symlink() or not src.resolve().is_relative_to(root):
            raise ValueError("Missing or linked package file: " + rel)
        fingerprints[rel] = hashlib.sha256(src.read_bytes()).hexdigest()
    return fingerprints


def install(directory: Path, dry_run: bool = False) -> dict:
    target = directory.expanduser().resolve() / NAME
    expected = sums(ROOT)
    if target.is_symlink():
        raise ValueError("Refusing a linked skill directory.")
    if target.exists():
        if sums(target) != expected:
            raise ValueError(
                "An existing installation differs. Keep it or choose --to with a new parent."
            )
        status = "already installed"
    elif dry_run:
        status = "would install"
    else:
        target.mkdir(parents=True, exist_ok=False)
        for rel in FILES:
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with (ROOT / rel).open("rb") as f, dest.open("xb") as out:
                shutil.copyfileobj(f, out)
        if sums(target) != expected:
            raise ValueError("Verification failed. Keep the original package for comparison.")
        status = "installed"
    return {"status": status, "files": len(expected), "directory": str(target)}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    client = p.add_mutually_exclusive_group(required=True)
    client.add_argument("--client", choices=tuple(CLIENTS))
    client.add_argument("--to", type=Path, help="Custom parent skills directory.")
    p.add_argument(
        "--project", type=Path, help="Install for this local project instead of the current user."
    )
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    if a.project and a.to:
        p.error("--project works with --client only")
    try:
        print(json.dumps(install(a.to or location(a.client, a.project), a.dry_run), indent=2))
        return 0
    except (OSError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
