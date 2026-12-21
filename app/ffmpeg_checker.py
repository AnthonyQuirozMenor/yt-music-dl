"""FFmpeg detection utilities and Windows installation instructions."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.config import WINGET_FFMPEG_CMD


@dataclass(frozen=True)
class FFmpegStatus:
    """Result of checking whether FFmpeg is installed and reachable."""

    available: bool
    ffmpeg_path: str | None = None
    ffmpeg_dir: str | None = None
    version_line: str | None = None


def _candidate_windows_ffmpeg_paths() -> list[Path]:
    """Return common FFmpeg binary paths on Windows (e.g. WinGet, Chocolatey, Scoop)."""
    if os.name != "nt":
        return []

    candidates: list[Path] = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        winget_packages = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if winget_packages.exists():
            for match in winget_packages.glob("*FFmpeg*/*/bin/ffmpeg.exe"):
                candidates.append(match)
            for match in winget_packages.glob("*FFmpeg*/bin/ffmpeg.exe"):
                candidates.append(match)
        winget_links = Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
        candidates.append(winget_links)

    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        candidates.append(Path(user_profile) / "scoop" / "shims" / "ffmpeg.exe")

    candidates.extend(
        [
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/ProgramData/chocolatey/bin/ffmpeg.exe"),
        ]
    )
    return candidates


def _read_ffmpeg_version(ffmpeg_executable: str) -> str | None:
    """Read the first line of `ffmpeg -version`, suppressing console flashes on Windows."""
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            [ffmpeg_executable, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            creationflags=creationflags,
        )
        if completed.returncode == 0 and completed.stdout:
            return completed.stdout.splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def check_ffmpeg() -> FFmpegStatus:
    """Detect FFmpeg in PATH or common Windows install locations."""
    ffmpeg_path = shutil.which("ffmpeg")

    if not ffmpeg_path:
        for candidate in _candidate_windows_ffmpeg_paths():
            if candidate.is_file():
                ffmpeg_path = str(candidate)
                break

    if not ffmpeg_path:
        return FFmpegStatus(available=False)

    ffmpeg_dir = str(Path(ffmpeg_path).resolve().parent)
    version_line = _read_ffmpeg_version(ffmpeg_path)
    return FFmpegStatus(
        available=True,
        ffmpeg_path=ffmpeg_path,
        ffmpeg_dir=ffmpeg_dir,
        version_line=version_line,
    )


def get_ffmpeg_install_instructions() -> str:
    """Return clear Spanish instructions for installing FFmpeg on Windows."""
    return (
        "No se encontró FFmpeg en el sistema.\n"
        "FFmpeg es indispensable para convertir el audio descargado a formato MP3.\n\n"
        "Instalación rápida en Windows:\n"
        "1. Abre PowerShell o Símbolo del sistema (CMD).\n"
        f"2. Ejecuta el siguiente comando:\n\n"
        f"   {WINGET_FFMPEG_CMD}\n\n"
        "3. Cuando finalice la instalación, reinicia esta aplicación "
        "(o pulsa 'Verificar de nuevo')."
    )
