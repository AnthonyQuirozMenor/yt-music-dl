"""Application constants and default configuration."""

from pathlib import Path

APP_NAME = "YT Playlist MP3 Downloader"
APP_VERSION = "1.0.0"

WINDOW_WIDTH = 780
WINDOW_HEIGHT = 650
MIN_WINDOW_WIDTH = 680
MIN_WINDOW_HEIGHT = 560

# Audio quality options (display label -> yt-dlp bitrate value)
QUALITY_OPTIONS: dict[str, str] = {
    "192 kbps": "192",
    "320 kbps": "320",
}
DEFAULT_QUALITY_LABEL = "192 kbps"

# Concurrent downloads (3 to 4 simultaneous workers)
WORKER_OPTIONS: tuple[int, ...] = (3, 4)
DEFAULT_MAX_WORKERS = 3

# Default output directory
DEFAULT_OUTPUT_DIR = Path.home() / "Downloads" / "YouTube_MP3"

# Windows quick install command for FFmpeg
WINGET_FFMPEG_CMD = "winget install Gyan.FFmpeg"
