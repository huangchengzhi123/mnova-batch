"""Find a local Mnova installation and invoke a freshly generated QtScript."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from discovery import BatchError, is_link

SCRIPT_DIR = Path(__file__).resolve().parent
WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"


def windows_candidates():
    import winreg

    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(
                    hive,
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                    0,
                    winreg.KEY_READ | view,
                ) as root:
                    for i in range(winreg.QueryInfoKey(root)[0]):
                        try:
                            with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                                label = winreg.QueryValueEx(key, "DisplayName")[0]
                                if label.lower().startswith("mestrenova"):
                                    yield (
                                        Path(winreg.QueryValueEx(key, "InstallLocation")[0])
                                        / "MestReNova.exe"
                                    )
                        except OSError:
                            continue
            except OSError:
                continue
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        if env in os.environ:
            yield from Path(os.environ[env]).glob("Mestrelab*/MestReNova*/MestReNova.exe")


def candidates():
    if WIN:
        yield from windows_candidates()
    if MAC:
        for app in Path("/Applications").glob("M*Nova*.app"):
            for name in ("MestReNova", "Mnova"):
                yield app / "Contents" / "MacOS" / name
    if not WIN:
        for name in ("mestrenova", "MestReNova", "mnova"):
            binary = shutil.which(name)
            if binary:
                yield Path(binary)


def _windows_inspect(path: Path) -> dict:
    # The path is data in the child environment, not PowerShell source.
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    code = r"""
$ErrorActionPreference='Stop'
$s=Get-AuthenticodeSignature -LiteralPath $env:MNOVA_CHECK_FILE
$v=(Get-Item -LiteralPath $env:MNOVA_CHECK_FILE).VersionInfo.ProductVersion
[pscustomobject]@{
  signature=$s.Status.ToString()
  publisher_ok=[bool]($s.SignerCertificate.Subject -match '(?i)(^|,\s*)CN=MESTRELAB RESEARCH S\.?L\.?(,|$)')
  version=[string]$v
  running=[bool](Get-Process -Name 'MestReNova','Mnova' -ErrorAction SilentlyContinue)
} | ConvertTo-Json -Compress
"""
    # A PowerShell 7 parent can pass modules incompatible with Windows PowerShell.
    environment = os.environ.copy()
    environment["PSModulePath"] = str(shell.parent / "Modules")
    environment["MNOVA_CHECK_FILE"] = str(path)
    result = subprocess.run(
        [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", code],
        capture_output=True,
        env=environment,
        timeout=35,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=True,
    )
    return json.loads(result.stdout.decode("utf-8-sig"))


def inspect_installation(path: Path) -> dict:
    data = {"binary": str(path), "ready": False, "license": "not tested"}
    if not path.is_absolute() or not path.is_file() or is_link(path) and WIN:
        return dict(data, error="Provide an absolute path to the Mnova executable.")
    if WIN and path.name.lower() not in ("mestrenova.exe", "mnova.exe"):
        return dict(data, error="Select the MestReNova or Mnova executable.")
    try:
        if WIN:
            data.update(_windows_inspect(path))
            if data["signature"] != "Valid" or not data["publisher_ok"]:
                return dict(
                    data,
                    error="Expected a valid Mestrelab signature. Use a verified vendor installation.",
                )
        elif MAC:
            proc = subprocess.run(
                ["/usr/bin/codesign", "-dv", "--verbose=2", str(path)],
                capture_output=True,
                check=False,
                timeout=15,
            )
            if proc.returncode or b"mestrelab" not in proc.stderr.lower():
                return dict(data, error="Could not identify a signed Mestrelab binary.")
            subprocess.run(
                ["/usr/bin/codesign", "--verify", "--strict", str(path)],
                capture_output=True,
                check=True,
                timeout=30,
            )
            data["signature"] = "codesign verified"
        else:
            data["signature"] = "not checked on this platform"
        if not WIN:
            if not os.access(path, os.X_OK):
                return dict(data, error="The specified executable cannot be run.")
            if shutil.which("pgrep"):
                data["running"] = (
                    subprocess.run(
                        ["pgrep", "-ix", "mestrenova|mnova"],
                        capture_output=True,
                        timeout=6,
                        check=False,
                    ).returncode
                    == 0
                )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return dict(data, error=f"Installation check failed ({type(exc).__name__}).")
    if data.get("running"):
        return dict(
            data,
            error="An Mnova session is open. Use plan or finish that session before unattended processing.",
        )
    return dict(data, ready=True)


def doctor(binary: Path | None = None) -> dict:
    if binary is None and os.environ.get("MNOVA_EXE"):
        binary = Path(os.environ["MNOVA_EXE"])
    options = (
        [binary]
        if binary
        else list(dict.fromkeys(p for p in candidates() if p.is_absolute() and p.is_file()))
    )
    details = [inspect_installation(p) for p in options]
    ready = [d for d in details if d["ready"]]
    result = {
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "installations": details,
        "ready": len(ready) == 1,
        "nmr_license": "requires a successful import/export",
        "preview_available": True,
    }
    if len(ready) == 1:
        result["binary"] = ready[0]["binary"]
    elif len(ready) > 1:
        result["error"] = "Choose one installation with --mnova."
    elif not details:
        result["error"] = "Mnova not found. Set MNOVA_EXE or pass --mnova with the full path."
    else:
        result["error"] = details[0]["error"]
    return result


def render_bridge(folder: Path, batch: dict) -> Path:
    jobs = []
    for row in batch["jobs"]:
        if row["error"] or row.get("reuse"):
            continue
        case = folder / "jobs" / row["id"]
        jobs.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "file": (case / "input" / row["entry"]).as_posix(),
                "dir": case.as_posix(),
                "expected": batch["settings"]["expect"],
            }
        )
    config = {
        "dir": folder.as_posix(),
        "run": batch["run"],
        "jobs": jobs,
        "recipe": batch["settings"]["recipe"],
        "integrate": batch["settings"]["integrate"],
        "templateFile": (folder / "processing.mnp").as_posix()
        if batch["settings"]["template_sha256"]
        else "",
    }
    # The generated script is ASCII even on systems with non-Latin usernames.
    body = (SCRIPT_DIR / "engine.qs").read_text(encoding="utf-8")
    literal = json.dumps(config, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    target = folder / "bridge.qs"
    with target.open("x", encoding="ascii", newline="\n") as f:
        f.write(
            body + "\nfunction mnovaBatch() {\n    return mnovaBatchExecute(" + literal + ");\n}\n"
        )
    return target


def launch(binary: Path, bridge: Path, timeout: int) -> dict:
    if not 1 <= timeout <= 86400:
        raise BatchError("Timeout must be 1 to 86400 seconds.")
    startup = None
    flags = 0
    if WIN:
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        flags = subprocess.CREATE_NO_WINDOW
    args = [str(binary), str(bridge), "-sf", "mnovaBatch", "-w"]
    with open(os.devnull, "wb") as null:
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=null,
            stderr=null,
            cwd=binary.parent,
            creationflags=flags,
            startupinfo=startup,
            shell=False,
        )
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        # Never terminate a GUI application that may contain user documents.
        return {
            "status": "timeout",
            "pid": proc.pid,
            "error": "Time limit reached. Check for a license or import dialog. Verify this run before retrying.",
        }
    return {"status": "exited", "returncode": code}
