"""Discover NMR experiments without writing to the input tree.

Only a small set of known sidecars can be staged. Archive member names are
identifiers, never destination paths. The same policy is used by the CLI and MCP.
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import os
import re
import stat
import unicodedata
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO

GIB = 1024**3
MAX_FILES = 50_000
MAX_MEMBER = 2 * GIB
MAX_ARCHIVE = 4 * GIB
MAX_BATCH = 12 * GIB
MAX_METADATA = 4 * 1024**2
SINGLES = {
    ".mnova": "mnova",
    ".jdx": "jcamp",
    ".dx": "jcamp",
    ".jcm": "jcamp",
    ".jcamp": "jcamp",
    ".jdf": "jeol",
}
MAIN = {"fid", "ser", "1r", "2rr"}
ACQ = {
    "acqu",
    "acqus",
    "acqu2",
    "acqu2s",
    "acqu3",
    "acqu3s",
    "pulseprogram",
    "vdlist",
    "vclist",
    "difflist",
    "gradlist",
    "fq1list",
    "nuslist",
    "audita.txt",
}
PROC = {"proc", "procs", "proc2", "proc2s", "proc3", "proc3s", "title"}
VARIAN = {"procpar", "text"}
CONTEXT = ACQ | PROC | VARIAN | {"1i", "2ii", "2ri", "2ir"}
CHOICES = ("auto", "raw", "processed", "all")
RESERVED = re.compile(r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.IGNORECASE)


class BatchError(ValueError):
    """A problem that can be fixed by changing input or settings."""


_archives: ContextVar[dict | None] = ContextVar("mnova_open_zips", default=None)


@contextmanager
def archive_session():
    """Reuse parsed ZIP directories within one command, never across clients."""
    if _archives.get() is not None:
        yield
        return
    active = {}
    token = _archives.set(active)
    try:
        yield
    finally:
        _archives.reset(token)
        for handle in active.values():
            handle.close()


@contextmanager
def open_archive(path: Path):
    cache = _archives.get()
    if cache is None:
        with zipfile.ZipFile(path) as z:
            yield z
        return
    if path not in cache:
        if len(cache) >= 8:
            cache.pop(next(iter(cache))).close()
        cache[path] = zipfile.ZipFile(path)
    yield cache[path]


def is_link(path: Path) -> bool:
    # Junctions are not reported as symbolic links on older Windows Pythons.
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def safe_member(name: str) -> PurePosixPath:
    name = name.replace("\\", "/").removesuffix("/")
    if not name or any(
        p in ("", ".", "..")
        or p.endswith((" ", "."))
        or RESERVED.fullmatch(p)
        or any(ord(c) < 32 or c in ':<>|*?"' for c in p)
        for p in name.split("/")
    ):
        raise BatchError("Unsafe ZIP member name. Export a clean archive.")
    return PurePosixPath(name)


def digest_file(path: Path) -> str:
    with path.open("rb") as file:
        return digest_stream(file)


def digest_stream(file: BinaryIO, target: BinaryIO | None = None, limit: int = MAX_MEMBER) -> str:
    h = hashlib.sha256()
    total = 0
    while data := file.read(1024 * 1024):
        total += len(data)
        if total > limit:
            raise BatchError("File exceeded the allowed size while reading.")
        h.update(data)
        if target is not None:
            target.write(data)
    return h.hexdigest()


@dataclass(frozen=True)
class Source:
    path: Path
    size: int
    member: str = ""

    @contextmanager
    def stream(self) -> Iterator[BinaryIO]:
        if is_link(self.path) or not self.path.is_file():
            raise BatchError("Input disappeared or became a link. Rescan it.")
        if self.member:
            with open_archive(self.path) as z, z.open(self.member) as file:
                yield file
        else:
            with self.path.open("rb") as file:
                yield file

    def small(self, limit: int = MAX_METADATA) -> bytes:
        if self.size > limit:
            raise BatchError("Parameter or data file exceeds the read limit.")
        buf = io.BytesIO()
        with self.stream() as file:
            digest_stream(file, buf, limit)
        if len(buf.getbuffer()) != self.size:
            raise BatchError("File changed size. Rescan the source.")
        return buf.getvalue()

    def fingerprint(self, target: Path | None = None) -> str:
        with self.stream() as file:
            if target is None:
                return digest_stream(file, limit=self.size)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                result = digest_stream(file, out, self.size)
                if out.tell() != self.size:
                    raise BatchError("File changed during staging. Use a new output folder.")
                return result


def parameters(src: Source | None) -> dict[str, str]:
    if src is None:
        return {}
    result = {}
    for raw in src.small().decode("latin-1").splitlines():
        if raw.startswith("##$") and "=" in raw:
            key, val = raw[3:].split("=", 1)
            result[key.strip().upper()] = val.split("$$")[0].strip().strip("<>")
    return result


def normal_nucleus(label: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9]", "", label).upper()
    m = re.fullmatch(r"([A-Z]+)(\d+)", clean)
    if m:
        clean = m[2] + m[1]
    return clean[:16]


@dataclass
class Dataset:
    label: str
    kind: str
    group: str
    entry: str
    parts: dict[str, Source]
    rank: int = 0
    nucleus: str = ""
    solvent: str = ""
    pulse: str = ""
    problem: str = ""

    @property
    def id(self) -> str:
        return "s-" + hashlib.sha256(self.label.encode("utf-8")).hexdigest()[:16]

    def row(self) -> dict:
        return {
            "id": self.id,
            "source": self.label,
            "kind": self.kind,
            "nucleus": self.nucleus,
            "solvent": self.solvent,
            "pulse": self.pulse,
            "bytes": sum(p.size for p in self.parts.values()),
            "error": self.problem,
        }

    def stage(self, folder: Path | None = None) -> dict[str, str]:
        if self.problem:
            raise BatchError(self.problem)
        return {
            rel: src.fingerprint(None if folder is None else folder / rel)
            for rel, src in sorted(self.parts.items())
        }


@dataclass
class Inventory:
    items: list[Dataset] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)

    def report(self) -> dict:
        return {
            "selected": len(self.items),
            "datasets": [s.row() for s in self.items],
            "skipped": self.skipped,
            "issues": self.issues,
        }


def _interesting(p: PurePosixPath) -> bool:
    return p.name.lower() in MAIN | CONTEXT or p.suffix.lower() in SINGLES


def _archive(path: Path) -> dict[PurePosixPath, Source]:
    sources = {}
    with open_archive(path) as z:
        if len(z.infolist()) > MAX_FILES or sum(m.file_size for m in z.infolist()) > MAX_ARCHIVE:
            raise BatchError("ZIP exceeds member count or expanded size limit.")
        seen = set()
        for member in z.infolist():
            p = safe_member(member.filename)
            key = unicodedata.normalize("NFC", p.as_posix()).casefold()
            if key in seen:
                raise BatchError("Duplicate ZIP member path.")
            seen.add(key)
            if member.file_size > MAX_MEMBER or stat.S_ISLNK(member.external_attr >> 16):
                raise BatchError("ZIP contains a link or an oversized member.")
            if member.flag_bits & 1:
                raise BatchError("Encrypted ZIPs must be unpacked by their owner.")
            if member.is_dir() or "__MACOSX" in p.parts or p.name.startswith("._"):
                continue
            if p.suffix.lower() == ".zip":
                raise BatchError("Nested ZIPs require separate input folders.")
            if _interesting(p):
                sources[p] = Source(path, member.file_size, member.filename)
    return sources


def _local(root: Path, report: Inventory) -> tuple[dict, list[Path]]:
    files = {}
    archives = []
    count = 0

    def problem(err: OSError):
        report.issues.append({"source": Path(err.filename or "").name, "error": str(err.strerror)})

    for folder, subdirs, names in os.walk(root, topdown=True, onerror=problem, followlinks=False):
        base = Path(folder)
        if "batch.json" in names and ("jobs" in subdirs or "bridge.qs" in names):
            report.skipped.append(
                {"source": base.relative_to(root).as_posix(), "reason": "prior run"}
            )
            subdirs.clear()
            continue
        subdirs[:] = sorted(
            d
            for d in subdirs
            if d not in {".git", ".venv", "__MACOSX", "node_modules"} and not is_link(base / d)
        )
        for name in sorted(names):
            p = base / name
            rel = PurePosixPath(p.relative_to(root).as_posix())
            if not _interesting(rel) and p.suffix.lower() != ".zip":
                continue
            if is_link(p) or not p.is_file():
                report.skipped.append({"source": rel.as_posix(), "reason": "link or non-file"})
                continue
            if p.suffix.lower() == ".zip":
                archives.append(p)
            else:
                files[rel] = Source(p, p.stat().st_size)
            count += 1
            if count > MAX_FILES:
                raise BatchError("Too many files. Select a smaller input folder.")
    return files, archives


def _datasets(files: dict[PurePosixPath, Source], prefix: str) -> Iterator[Dataset]:
    siblings: dict[PurePosixPath, dict[str, Source]] = {}
    for path, src in files.items():
        entries = siblings.setdefault(path.parent, {})
        name = path.name.lower()
        if name in entries:
            raise BatchError("Conflicting filenames differing only by letter case.")
        entries[name] = src
    for path, src in sorted(files.items(), key=lambda kv: str(kv[0])):
        name, ext = path.name.lower(), path.suffix.lower()
        label = prefix + path.as_posix()
        folder = path.parent
        entries = siblings[folder]
        if ext in SINGLES:
            entry = "spectrum" + ext
            yield Dataset(label, SINGLES[ext], label, entry, {entry: src})
            continue
        if name not in MAIN:
            continue
        processed = name in {"1r", "2rr"}
        varian = name == "fid" and "procpar" in entries and "acqus" not in entries
        exp = (
            folder.parent.parent if processed and folder.parent.name.lower() == "pdata" else folder
        )
        companions = siblings.get(exp, {})
        group = prefix + exp.as_posix() + "/[experiment]"
        if varian:
            parts = {"sample.fid/" + k: v for k, v in entries.items() if k in VARIAN | {"fid"}}
            yield Dataset(label, "varian", group, "sample.fid/fid", parts)
            continue
        if processed:
            where = "1/pdata/1/"
            allowed = PROC | ({"1r", "1i"} if name == "1r" else {"2rr", "2ii", "2ri", "2ir"})
            parts = {where + k: v for k, v in entries.items() if k in allowed}
            parts.update({"1/" + k: v for k, v in companions.items() if k in ACQ})
        else:
            where = "1/"
            parts = {where + k: v for k, v in entries.items() if k in ACQ | {name}}
        item = Dataset(
            label, "bruker-" + name, group, where + name, parts, 1 if name == "fid" else 2
        )
        if processed:
            item.rank = 10 + (
                int(folder.name) if re.fullmatch(r"\d{1,6}", folder.name) else 1_000_000
            )
        required = (
            (["procs", "proc2s"] if name == "2rr" else ["procs"])
            if processed
            else (["acqus", "acqu2s"] if name == "ser" else ["acqus"])
        )
        missing = sorted(set(required) - entries.keys())
        if missing:
            item.problem = "Missing " + ", ".join(missing)
        try:
            acq = parameters(companions.get("acqus"))
            proc = parameters(entries.get("procs")) if processed else {}
            item.nucleus = normal_nucleus(proc.get("AXNUC") or acq.get("NUC1", ""))
            item.solvent = acq.get("SOLVENT", "")[:80]
            item.pulse = acq.get("PULPROG", "")[:80]
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            item.problem = str(exc)
        yield item


@archive_session()
def discover(
    source: Path, mode: str = "auto", include: str = "*", *, preview: bool = False
) -> Inventory:
    if mode not in CHOICES:
        raise BatchError("Unknown source mode.")
    if not source.exists() or is_link(source):
        raise BatchError("Input must be an existing regular file or directory, not a link.")
    source = source.resolve()
    report = Inventory()
    archive = source.is_file() and source.suffix.lower() == ".zip"
    single = source.is_file() and not archive
    if archive:
        files, archives = {}, [source]
    elif single:
        # Only inspect known companions of this file, never unrelated samples.
        files, archives = {}, []
        for p in source.parent.iterdir():
            if (
                (p == source or (source.name.lower() in MAIN and p.name.lower() in CONTEXT))
                and p.is_file()
                and not is_link(p)
            ):
                files[PurePosixPath(p.name)] = Source(p, p.stat().st_size)
    else:
        files, archives = _local(source, report)
    root = source.parent if source.is_file() else source
    found = list(_datasets(files, ""))
    total_files = len(files)
    for arc in sorted(archives):
        name = arc.relative_to(root).as_posix()
        try:
            content = _archive(arc)
            total_files += len(content)
            batch = list(_datasets(content, name + "!/"))
            if not batch:
                report.skipped.append({"source": name, "reason": "no supported NMR members"})
            found.extend(batch)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
            report.issues.append({"source": name, "error": str(exc)})
        if total_files > MAX_FILES:
            raise BatchError("Too many NMR files in the batch.")
    selected: set[str] = set()
    for item in found:
        if not item.problem and (
            item.parts[item.entry].size <= 0
            or any(p.size > MAX_MEMBER for p in item.parts.values())
        ):
            item.problem = "Empty dataset or oversized file."
    for item in sorted(found, key=lambda v: (bool(v.problem), v.rank, v.label)):
        if single and item.label != source.name:
            continue
        reason = ""
        if not fnmatch.fnmatchcase(item.label, include):
            reason = "excluded by glob"
        elif preview and item.kind != "bruker-1r":
            reason = "preview needs Bruker 1r + procs"
        elif mode == "raw" and item.kind not in {"bruker-fid", "bruker-ser", "varian"}:
            reason = "raw only"
        elif mode == "processed" and item.kind not in {"bruker-1r", "bruker-2rr"}:
            reason = "processed Bruker only"
        elif mode == "auto" and item.group in selected:
            reason = "another representation selected"
        if reason:
            report.skipped.append({"source": item.label, "reason": reason})
        else:
            report.items.append(item)
            selected.add(item.group)
    report.items.sort(key=lambda v: v.label)
    if len({s.id for s in report.items}) != len(report.items):
        raise BatchError("Overlapping dataset identifiers. Split this batch.")
    if sum(d.row()["bytes"] for d in report.items) > MAX_BATCH:
        raise BatchError("Batch exceeds the staged size limit. Split the batch.")
    return report
