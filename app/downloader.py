"""Multithreaded YouTube playlist/video MP3 download engine powered by yt-dlp."""

from __future__ import annotations

import glob
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yt_dlp
from yt_dlp.utils import sanitize_filename


UNAVAILABLE_TITLES = {
    "[private video]",
    "[deleted video]",
    "[unavailable video]",
    "private video",
    "deleted video",
}


class DownloadCancelledError(Exception):
    """Raised inside yt-dlp hooks to abort an in-progress download cleanly."""


@dataclass(frozen=True)
class TrackItem:
    """Represents a single playable track extracted from a playlist or video URL."""

    index: int
    video_id: str
    title: str
    url: str


@dataclass
class DownloadStats:
    """Tracks aggregate progress and outcome counters for a download batch."""

    total: int = 0
    completed: int = 0
    downloaded: int = 0
    skipped_existing: int = 0
    skipped_unavailable: int = 0
    failed: int = 0
    cancelled: bool = False

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.completed)

    @property
    def progress_fraction(self) -> float:
        if self.total <= 0:
            return 0.0
        return min(1.0, self.completed / self.total)


class _SilentYDLLogger:
    """Custom yt-dlp logger that routes errors without printing to stdout/stderr."""

    def __init__(self, on_error: Callable[[str], None] | None = None) -> None:
        self._on_error = on_error
        self.last_error: str | None = None

    def debug(self, msg: str) -> None:  # noqa: ARG002
        return

    def info(self, msg: str) -> None:  # noqa: ARG002
        return

    def warning(self, msg: str) -> None:  # noqa: ARG002
        return

    def error(self, msg: str) -> None:
        cleaned = msg.replace("ERROR:", "").strip()
        self.last_error = cleaned
        if self._on_error and cleaned:
            self._on_error(cleaned)


def _normalize_key(path: Path) -> str:
    """Return a normalized lookup key for deduplicating destination paths."""
    resolved = str(path.resolve())
    return resolved.lower() if os.name == "nt" else resolved


def build_expected_mp3_path(output_dir: Path, title: str) -> Path:
    """Compute the sanitized MP3 path matching yt-dlp's `%(title)s.%(ext)s` template."""
    safe_title = sanitize_filename(title, restricted=False)
    return output_dir / f"{safe_title}.mp3"


def _resolve_entry_url(entry: dict[str, Any]) -> str | None:
    """Extract a canonical watch URL from a flat playlist entry."""
    webpage_url = entry.get("webpage_url")
    if isinstance(webpage_url, str) and webpage_url.startswith(("http://", "https://")):
        return webpage_url

    raw_url = entry.get("url")
    if isinstance(raw_url, str) and raw_url.startswith(("http://", "https://")):
        return raw_url

    video_id = entry.get("id") or (raw_url if isinstance(raw_url, str) else None)
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def _is_entry_unavailable(entry: dict[str, Any] | None) -> bool:
    """Return True if a playlist entry is private, deleted, or otherwise unavailable."""
    if not entry or not isinstance(entry, dict):
        return True

    title = str(entry.get("title") or "").strip().lower()
    if title in UNAVAILABLE_TITLES:
        return True

    availability = str(entry.get("availability") or "").strip().lower()
    if availability in {"private", "needs_auth", "subscriber_only"}:
        return True

    return False


class PlaylistDownloader:
    """Coordinates playlist metadata extraction and concurrent MP3 downloads."""

    def __init__(
        self,
        *,
        url: str,
        output_dir: Path,
        quality_kbps: str = "192",
        max_workers: int = 3,
        ffmpeg_dir: str | None = None,
        cookiefile: str | None = None,
        on_log: Callable[[str], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_progress: Callable[[DownloadStats], None] | None = None,
        on_finished: Callable[[DownloadStats], None] | None = None,
    ) -> None:
        self.url = url.strip()
        self.output_dir = output_dir
        self.quality_kbps = quality_kbps
        self.max_workers = max(1, min(4, int(max_workers)))
        self.ffmpeg_dir = ffmpeg_dir
        self.cookiefile = cookiefile

        self._on_log = on_log
        self._on_status = on_status
        self._on_progress = on_progress
        self._on_finished = on_finished

        self._cancel_event = threading.Event()
        self._lock = threading.Lock()
        self._claimed_targets: set[str] = set()
        self._stats = DownloadStats()

    def cancel(self) -> None:
        """Signal all active and queued workers to stop as soon as possible."""
        self._cancel_event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _emit_log(self, message: str) -> None:
        if self._on_log:
            self._on_log(message)

    def _emit_status(self, message: str) -> None:
        if self._on_status:
            self._on_status(message)

    def _emit_progress(self) -> None:
        if self._on_progress:
            with self._lock:
                snapshot = DownloadStats(
                    total=self._stats.total,
                    completed=self._stats.completed,
                    downloaded=self._stats.downloaded,
                    skipped_existing=self._stats.skipped_existing,
                    skipped_unavailable=self._stats.skipped_unavailable,
                    failed=self._stats.failed,
                    cancelled=self._stats.cancelled,
                )
            self._on_progress(snapshot)

    def _emit_finished(self) -> None:
        if self._on_finished:
            with self._lock:
                snapshot = DownloadStats(
                    total=self._stats.total,
                    completed=self._stats.completed,
                    downloaded=self._stats.downloaded,
                    skipped_existing=self._stats.skipped_existing,
                    skipped_unavailable=self._stats.skipped_unavailable,
                    failed=self._stats.failed,
                    cancelled=self._stats.cancelled,
                )
            self._on_finished(snapshot)

    def _extract_tracks(self) -> tuple[str, list[TrackItem], int]:
        """Resolve a playlist or single video URL into playable TrackItems."""
        logger = _SilentYDLLogger()
        ydl_opts: dict[str, Any] = {
            "extract_flat": "in_playlist",
            "ignoreerrors": True,
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "socket_timeout": 30,
            "logger": logger,
        }
        if self.cookiefile:
            ydl_opts["cookiefile"] = self.cookiefile

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(self.url, download=False)

        if not info:
            error_detail = logger.last_error or "No se pudo obtener información del enlace."
            raise RuntimeError(error_detail)

        tracks: list[TrackItem] = []
        unavailable_count = 0
        seen_ids: set[str] = set()

        if "entries" in info and info["entries"] is not None:
            source_title = str(info.get("title") or "Playlist de YouTube")
            raw_entries = list(info["entries"])
            for entry in raw_entries:
                if _is_entry_unavailable(entry):
                    unavailable_count += 1
                    continue

                video_url = _resolve_entry_url(entry)
                if not video_url:
                    unavailable_count += 1
                    continue

                video_id = str(entry.get("id") or video_url)
                if video_id in seen_ids:
                    continue
                seen_ids.add(video_id)

                title = str(entry.get("title") or video_id).strip()
                tracks.append(
                    TrackItem(
                        index=len(tracks) + 1,
                        video_id=video_id,
                        title=title,
                        url=video_url,
                    )
                )
        else:
            if _is_entry_unavailable(info):
                return "Video no disponible", [], 1

            source_title = str(info.get("title") or "Video de YouTube").strip()
            video_id = str(info.get("id") or self.url)
            video_url = _resolve_entry_url(info) or self.url
            tracks.append(
                TrackItem(
                    index=1,
                    video_id=video_id,
                    title=source_title,
                    url=video_url,
                )
            )

        return source_title, tracks, unavailable_count

    def _claim_target_if_new(self, target_mp3: Path) -> bool:
        """Atomically claim a destination MP3 path if it does not already exist."""
        key = _normalize_key(target_mp3)
        with self._lock:
            if target_mp3.exists() or key in self._claimed_targets:
                return False
            self._claimed_targets.add(key)
            return True

    def _release_target(self, target_mp3: Path) -> None:
        key = _normalize_key(target_mp3)
        with self._lock:
            self._claimed_targets.discard(key)

    def _download_single_track(self, track: TrackItem, total_tracks: int) -> str:
        """Download and convert a single track to MP3. Returns outcome status string."""
        if self._cancel_event.is_set():
            return "cancelled"

        expected_mp3 = build_expected_mp3_path(self.output_dir, track.title)
        if not self._claim_target_if_new(expected_mp3):
            self._emit_log(
                f"[{track.index}/{total_tracks}] Ya existe (omitida): {track.title}"
            )
            return "skipped_existing"

        with self._lock:
            remaining_now = max(0, total_tracks - self._stats.completed)

        status_line = (
            f"Descargando {track.index}/{total_tracks}: {track.title} "
            f"(faltan {remaining_now})"
        )
        self._emit_status(status_line)
        self._emit_log(f"Descargando {track.index}/{total_tracks}: {track.title}")

        skipped_by_filter = False
        resolved_target: list[Path] = [expected_mp3]
        ydl_ref: list[yt_dlp.YoutubeDL] = []
        logger = _SilentYDLLogger()

        def match_filter(info_dict: dict[str, Any], *, incomplete: bool = False) -> str | None:
            nonlocal skipped_by_filter
            if self._cancel_event.is_set():
                raise DownloadCancelledError("Cancelado por el usuario")
            if incomplete:
                return None

            real_mp3: Path | None = None
            if ydl_ref:
                try:
                    prepared = Path(ydl_ref[0].prepare_filename(info_dict))
                    real_mp3 = prepared.with_suffix(".mp3")
                except Exception:  # noqa: BLE001
                    real_mp3 = None

            if real_mp3 is None:
                real_title = str(info_dict.get("title") or "").strip()
                if real_title:
                    real_mp3 = build_expected_mp3_path(self.output_dir, real_title)

            if real_mp3 is not None:
                if _normalize_key(real_mp3) != _normalize_key(expected_mp3):
                    if not self._claim_target_if_new(real_mp3):
                        skipped_by_filter = True
                        return "El archivo MP3 ya existe en la carpeta de destino."
                    resolved_target[0] = real_mp3
                elif real_mp3.exists():
                    skipped_by_filter = True
                    return "El archivo MP3 ya existe en la carpeta de destino."
            return None

        def progress_hook(data: dict[str, Any]) -> None:
            if self._cancel_event.is_set():
                raise DownloadCancelledError("Cancelado por el usuario")
            if data.get("status") == "finished":
                self._emit_status(
                    f"Convirtiendo a MP3 ({self.quality_kbps} kbps) "
                    f"{track.index}/{total_tracks}: {track.title}"
                )

        def postprocessor_hook(data: dict[str, Any]) -> None:
            if self._cancel_event.is_set():
                raise DownloadCancelledError("Cancelado por el usuario")
            if data.get("status") == "finished":
                info = data.get("info_dict") or {}
                filepath = info.get("filepath")
                if isinstance(filepath, str) and filepath.lower().endswith(".mp3"):
                    resolved_target[0] = Path(filepath)

        ydl_opts: dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": str(self.output_dir / "%(title)s.%(ext)s"),
            "noplaylist": True,
            "ignoreerrors": True,
            "overwrites": False,
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "retries": 3,
            "fragment_retries": 3,
            "socket_timeout": 30,
            "concurrent_fragment_downloads": 1,
            "windowsfilenames": os.name == "nt",
            "match_filter": match_filter,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
            "logger": logger,
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": self.quality_kbps,
                }
            ],
        }

        if self.ffmpeg_dir:
            ydl_opts["ffmpeg_location"] = self.ffmpeg_dir
        if self.cookiefile:
            ydl_opts["cookiefile"] = self.cookiefile

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl_ref.append(ydl)
                exit_code = ydl.download([track.url])
        except DownloadCancelledError:
            self._release_target(expected_mp3)
            if resolved_target[0] != expected_mp3:
                self._release_target(resolved_target[0])
            self._cleanup_partial_files(resolved_target[0].stem)
            return "cancelled"
        except Exception as exc:  # noqa: BLE001
            self._release_target(expected_mp3)
            if resolved_target[0] != expected_mp3:
                self._release_target(resolved_target[0])
            self._emit_log(
                f"[{track.index}/{total_tracks}] Error en '{track.title}': {exc}"
            )
            return "failed"

        if self._cancel_event.is_set():
            self._release_target(expected_mp3)
            self._cleanup_partial_files(resolved_target[0].stem)
            return "cancelled"

        if skipped_by_filter:
            self._emit_log(
                f"[{track.index}/{total_tracks}] Ya existe (omitida): {track.title}"
            )
            return "skipped_existing"

        target_exists = resolved_target[0].exists() or expected_mp3.exists()
        if exit_code == 0 and target_exists:
            self._emit_log(
                f"[{track.index}/{total_tracks}] Completada: {track.title}.mp3"
            )
            return "downloaded"

        # If yt-dlp ignored an unavailable/private video error during download
        self._release_target(expected_mp3)
        if resolved_target[0] != expected_mp3:
            self._release_target(resolved_target[0])
        reason = logger.last_error or "Video no disponible o error al descargar"
        self._emit_log(
            f"[{track.index}/{total_tracks}] Omitida por error '{track.title}': {reason}"
        )
        return "failed"

    def _cleanup_partial_files(self, filename_stem: str) -> None:
        """Remove leftover .part/.ytdl temporary files after a cancellation."""
        try:
            escaped_stem = glob.escape(filename_stem)
            for item in self.output_dir.glob(f"{escaped_stem}.*"):
                if item.suffix.lower() in {".part", ".ytdl", ".temp"}:
                    item.unlink(missing_ok=True)
        except OSError:
            pass

    def run(self) -> DownloadStats:
        """Execute the full playlist extraction and multithreaded download workflow."""
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._emit_log(f"Error al preparar la carpeta de destino: {exc}")
            self._emit_status("Error con la carpeta de destino.")
            self._emit_finished()
            return self._stats

        self._emit_status("Analizando enlace de YouTube...")
        self._emit_log(f"Analizando enlace: {self.url}")

        try:
            source_title, tracks, unavailable_count = self._extract_tracks()
        except Exception as exc:  # noqa: BLE001
            self._emit_log(f"Error al analizar el enlace: {exc}")
            self._emit_status("No se pudo leer la playlist o el video.")
            self._emit_finished()
            return self._stats

        if self._cancel_event.is_set():
            with self._lock:
                self._stats.cancelled = True
            self._emit_log("Descarga cancelada antes de iniciar.")
            self._emit_status("Descarga cancelada.")
            self._emit_finished()
            return self._stats

        with self._lock:
            self._stats.total = len(tracks)
            self._stats.skipped_unavailable = unavailable_count

        if unavailable_count > 0:
            self._emit_log(
                f"Se omitieron {unavailable_count} video(s) privados o eliminados."
            )

        if not tracks:
            self._emit_log("No se encontraron videos disponibles para descargar.")
            self._emit_status("Sin canciones disponibles para descargar.")
            self._emit_progress()
            self._emit_finished()
            return self._stats

        self._emit_log(
            f"Detectado: '{source_title}' — {len(tracks)} canción(es) | "
            f"Calidad: {self.quality_kbps} kbps | Hilos: {self.max_workers}"
        )
        self._emit_progress()

        futures: list[Future[str]] = []
        with ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="yt-mp3-worker",
        ) as executor:
            for track in tracks:
                if self._cancel_event.is_set():
                    break
                futures.append(
                    executor.submit(self._download_single_track, track, len(tracks))
                )

            for future in as_completed(futures):
                if self._cancel_event.is_set():
                    for pending in futures:
                        pending.cancel()

                if future.cancelled():
                    continue

                try:
                    outcome = future.result()
                except Exception as exc:  # noqa: BLE001
                    self._emit_log(f"Error inesperado en descarga: {exc}")
                    outcome = "failed"

                with self._lock:
                    if outcome == "cancelled":
                        self._stats.cancelled = True
                    else:
                        self._stats.completed += 1
                        if outcome == "downloaded":
                            self._stats.downloaded += 1
                        elif outcome == "skipped_existing":
                            self._stats.skipped_existing += 1
                        elif outcome == "failed":
                            self._stats.failed += 1

                self._emit_progress()

        if self._cancel_event.is_set():
            with self._lock:
                self._stats.cancelled = True
            self._emit_log("Descarga cancelada por el usuario.")
            self._emit_status("Descarga cancelada.")
        else:
            summary = (
                f"Proceso finalizado — Descargadas: {self._stats.downloaded}, "
                f"Ya existentes: {self._stats.skipped_existing}, "
                f"No disponibles: {self._stats.skipped_unavailable}, "
                f"Errores: {self._stats.failed}."
            )
            self._emit_log(summary)
            self._emit_status(
                f"Completado ({self._stats.downloaded}/{self._stats.total} descargadas)"
            )

        self._emit_progress()
        self._emit_finished()
        return self._stats
