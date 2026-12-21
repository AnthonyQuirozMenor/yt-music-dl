"""Modern CustomTkinter desktop GUI for downloading YouTube playlists as MP3."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable

import customtkinter as ctk

from app.config import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_MAX_WORKERS,
    DEFAULT_OUTPUT_DIR,
    DEFAULT_QUALITY_LABEL,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    QUALITY_OPTIONS,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
    WINGET_FFMPEG_CMD,
    WORKER_OPTIONS,
)
from app.downloader import DownloadStats, PlaylistDownloader
from app.ffmpeg_checker import FFmpegStatus, check_ffmpeg, get_ffmpeg_install_instructions


class FFmpegWarningDialog(ctk.CTkToplevel):
    """Modal dialog shown at startup if FFmpeg is not installed."""

    def __init__(
        self,
        parent: ctk.CTk,
        on_recheck: Callable[[], bool],
    ) -> None:
        super().__init__(parent)
        self._on_recheck = on_recheck

        self.title("FFmpeg requerido")
        self.geometry("540x360")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(
            self,
            text="FFmpeg no está instalado en el sistema",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=("#B45309", "#FBBF24"),
        )
        header.grid(row=0, column=0, padx=24, pady=(22, 8), sticky="w")

        info_label = ctk.CTkLabel(
            self,
            text=get_ffmpeg_install_instructions(),
            justify="left",
            wraplength=490,
            font=ctk.CTkFont(size=13),
        )
        info_label.grid(row=1, column=0, padx=24, pady=(0, 14), sticky="ew")

        cmd_frame = ctk.CTkFrame(self, corner_radius=8)
        cmd_frame.grid(row=2, column=0, padx=24, pady=(0, 18), sticky="ew")
        cmd_frame.grid_columnconfigure(0, weight=1)

        self._cmd_entry = ctk.CTkEntry(
            cmd_frame,
            font=ctk.CTkFont(family="Consolas", size=13, weight="bold"),
            height=36,
        )
        self._cmd_entry.insert(0, WINGET_FFMPEG_CMD)
        self._cmd_entry.configure(state="readonly")
        self._cmd_entry.grid(row=0, column=0, padx=(10, 8), pady=10, sticky="ew")

        self._copy_btn = ctk.CTkButton(
            cmd_frame,
            text="Copiar comando",
            width=130,
            height=36,
            command=self._copy_command,
        )
        self._copy_btn.grid(row=0, column=1, padx=(0, 10), pady=10)

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.grid(row=3, column=0, padx=24, pady=(0, 20), sticky="e")

        recheck_btn = ctk.CTkButton(
            btn_row,
            text="Verificar de nuevo",
            width=150,
            fg_color=("#0F766E", "#0D9488"),
            hover_color=("#115E59", "#0F766E"),
            command=self._handle_recheck,
        )
        recheck_btn.pack(side="left", padx=(0, 10))

        close_btn = ctk.CTkButton(
            btn_row,
            text="Continuar sin FFmpeg",
            width=160,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            hover_color=("gray85", "gray25"),
            command=self.destroy,
        )
        close_btn.pack(side="left")

        self.after(50, self._center_on_parent)

    def _center_on_parent(self) -> None:
        self.update_idletasks()
        parent = self.master
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        w = self.winfo_width()
        h = self.winfo_height()
        x = max(0, px + (pw - w) // 2)
        y = max(0, py + (ph - h) // 2)
        self.geometry(f"+{x}+{y}")

    def _copy_command(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(WINGET_FFMPEG_CMD)
        self.update()
        self._copy_btn.configure(text="¡Copiado!")
        self.after(1800, lambda: self._copy_btn.configure(text="Copiar comando"))

    def _handle_recheck(self) -> None:
        available = self._on_recheck()
        if available:
            self.destroy()
        else:
            messagebox.showwarning(
                "FFmpeg aún no detectado",
                "Todavía no se detecta FFmpeg. Si acabas de instalarlo con winget, "
                "cierra y vuelve a abrir la aplicación para recargar el PATH de Windows.",
                parent=self,
            )


class YouTubeMP3App(ctk.CTk):
    """Main desktop application window."""

    def __init__(self) -> None:
        super().__init__()

        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
        self.minsize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._downloader: PlaylistDownloader | None = None
        self._worker_thread: threading.Thread | None = None
        self._is_downloading = False
        self._is_indeterminate = False
        self._ffmpeg_status = FFmpegStatus(available=False)

        self._output_dir_var = ctk.StringVar(value=str(DEFAULT_OUTPUT_DIR))
        self._quality_var = ctk.StringVar(value=DEFAULT_QUALITY_LABEL)
        self._workers_var = ctk.StringVar(value=f"{DEFAULT_MAX_WORKERS} hilos")
        self._status_var = ctk.StringVar(value="Listo para descargar")
        self._percent_var = ctk.StringVar(value="0%")
        self._stats_var = ctk.StringVar(
            value="Total: 0  |  Descargadas: 0  |  Existentes: 0  |  Faltan: 0  |  Errores: 0"
        )

        self._build_layout()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.after(75, self._poll_events)
        self.after(150, self._check_ffmpeg_on_startup)

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        # --- Header ---
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.grid(row=0, column=0, padx=22, pady=(18, 8), sticky="ew")
        header_frame.grid_columnconfigure(0, weight=1)

        title_col = ctk.CTkFrame(header_frame, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            title_col,
            text="YouTube Playlist → MP3",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_col,
            text="Descarga playlists o videos en MP3 con extracción rápida multihilo",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
        ).pack(anchor="w")

        right_controls = ctk.CTkFrame(header_frame, fg_color="transparent")
        right_controls.grid(row=0, column=1, sticky="e")

        self._ffmpeg_badge = ctk.CTkLabel(
            right_controls,
            text="FFmpeg: verificando...",
            font=ctk.CTkFont(size=11, weight="bold"),
            corner_radius=12,
            padx=10,
            pady=4,
            fg_color=("gray82", "gray24"),
        )
        self._ffmpeg_badge.pack(side="left", padx=(0, 10))

        self._theme_switch = ctk.CTkSwitch(
            right_controls,
            text="Oscuro",
            width=42,
            command=self._toggle_theme,
        )
        self._theme_switch.select()
        self._theme_switch.pack(side="left")

        # --- FFmpeg Warning Banner (hidden by default) ---
        self._ffmpeg_banner = ctk.CTkFrame(
            self,
            corner_radius=10,
            fg_color=("#FEF3C7", "#451A03"),
            border_width=1,
            border_color=("#F59E0B", "#B45309"),
        )
        self._ffmpeg_banner.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self._ffmpeg_banner,
            text=(
                f"FFmpeg no detectado. Instálalo en Windows con:  {WINGET_FFMPEG_CMD}"
            ),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("#92400E", "#FDE68A"),
            anchor="w",
        ).grid(row=0, column=0, padx=(14, 10), pady=10, sticky="ew")

        ctk.CTkButton(
            self._ffmpeg_banner,
            text="Cómo instalar",
            width=110,
            height=28,
            fg_color=("#D97706", "#B45309"),
            hover_color=("#B45309", "#92400E"),
            command=self._show_ffmpeg_dialog,
        ).grid(row=0, column=1, padx=(0, 8), pady=8)

        ctk.CTkButton(
            self._ffmpeg_banner,
            text="Reintentar",
            width=90,
            height=28,
            fg_color="transparent",
            border_width=1,
            border_color=("#D97706", "#F59E0B"),
            text_color=("#92400E", "#FDE68A"),
            hover_color=("#FDE68A", "#78350F"),
            command=self._refresh_ffmpeg_status,
        ).grid(row=0, column=2, padx=(0, 12), pady=8)

        # --- Configuration Card ---
        config_card = ctk.CTkFrame(self, corner_radius=12)
        config_card.grid(row=2, column=0, padx=22, pady=(4, 10), sticky="ew")
        config_card.grid_columnconfigure(0, weight=1)

        # URL Row
        ctk.CTkLabel(
            config_card,
            text="Enlace de YouTube (playlist o video individual)",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=0, column=0, padx=16, pady=(14, 4), sticky="w")

        url_row = ctk.CTkFrame(config_card, fg_color="transparent")
        url_row.grid(row=1, column=0, padx=16, pady=(0, 12), sticky="ew")
        url_row.grid_columnconfigure(0, weight=1)

        self._url_entry = ctk.CTkEntry(
            url_row,
            placeholder_text="https://www.youtube.com/playlist?list=... o https://www.youtube.com/watch?v=...",
            height=38,
            font=ctk.CTkFont(size=13),
        )
        self._url_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self._url_entry.bind("<Return>", lambda _event: self._start_download())

        self._paste_btn = ctk.CTkButton(
            url_row,
            text="Pegar",
            width=84,
            height=38,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray92"),
            command=self._paste_url,
        )
        self._paste_btn.grid(row=0, column=1)

        # Destination Folder Row
        ctk.CTkLabel(
            config_card,
            text="Carpeta de destino",
            font=ctk.CTkFont(size=13, weight="bold"),
        ).grid(row=2, column=0, padx=16, pady=(0, 4), sticky="w")

        folder_row = ctk.CTkFrame(config_card, fg_color="transparent")
        folder_row.grid(row=3, column=0, padx=16, pady=(0, 14), sticky="ew")
        folder_row.grid_columnconfigure(0, weight=1)

        self._folder_entry = ctk.CTkEntry(
            folder_row,
            textvariable=self._output_dir_var,
            height=36,
            font=ctk.CTkFont(size=12),
        )
        self._folder_entry.grid(row=0, column=0, padx=(0, 8), sticky="ew")

        self._browse_btn = ctk.CTkButton(
            folder_row,
            text="Elegir carpeta",
            width=120,
            height=36,
            command=self._choose_folder,
        )
        self._browse_btn.grid(row=0, column=1, padx=(0, 6))

        self._open_folder_btn = ctk.CTkButton(
            folder_row,
            text="Abrir",
            width=70,
            height=36,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray92"),
            command=self._open_destination_folder,
        )
        self._open_folder_btn.grid(row=0, column=2)

        # Options + Actions Row
        options_row = ctk.CTkFrame(config_card, fg_color="transparent")
        options_row.grid(row=4, column=0, padx=16, pady=(0, 16), sticky="ew")
        options_row.grid_columnconfigure(2, weight=1)

        quality_col = ctk.CTkFrame(options_row, fg_color="transparent")
        quality_col.grid(row=0, column=0, padx=(0, 18), sticky="w")

        ctk.CTkLabel(
            quality_col,
            text="Calidad MP3",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(anchor="w", pady=(0, 4))

        self._quality_selector = ctk.CTkSegmentedButton(
            quality_col,
            values=list(QUALITY_OPTIONS.keys()),
            variable=self._quality_var,
            height=34,
        )
        self._quality_selector.pack(anchor="w")

        workers_col = ctk.CTkFrame(options_row, fg_color="transparent")
        workers_col.grid(row=0, column=1, padx=(0, 18), sticky="w")

        ctk.CTkLabel(
            workers_col,
            text="Descargas simultáneas",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(anchor="w", pady=(0, 4))

        self._workers_selector = ctk.CTkSegmentedButton(
            workers_col,
            values=[f"{count} hilos" for count in WORKER_OPTIONS],
            variable=self._workers_var,
            height=34,
        )
        self._workers_selector.pack(anchor="w")

        actions_col = ctk.CTkFrame(options_row, fg_color="transparent")
        actions_col.grid(row=0, column=2, sticky="se")

        self._download_btn = ctk.CTkButton(
            actions_col,
            text="Descargar",
            width=135,
            height=38,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=("#16A34A", "#15803D"),
            hover_color=("#15803D", "#166534"),
            command=self._start_download,
        )
        self._download_btn.pack(side="left", padx=(0, 8))

        self._cancel_btn = ctk.CTkButton(
            actions_col,
            text="Cancelar",
            width=105,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color=("#DC2626", "#B91C1C"),
            hover_color=("#B91C1C", "#991B1B"),
            state="disabled",
            command=self._cancel_download,
        )
        self._cancel_btn.pack(side="left")

        # --- Progress Card ---
        progress_card = ctk.CTkFrame(self, corner_radius=12)
        progress_card.grid(row=3, column=0, padx=22, pady=(0, 10), sticky="ew")
        progress_card.grid_columnconfigure(0, weight=1)

        status_row = ctk.CTkFrame(progress_card, fg_color="transparent")
        status_row.grid(row=0, column=0, padx=16, pady=(12, 6), sticky="ew")
        status_row.grid_columnconfigure(0, weight=1)

        self._status_label = ctk.CTkLabel(
            status_row,
            textvariable=self._status_var,
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        )
        self._status_label.grid(row=0, column=0, sticky="ew", padx=(0, 12))

        self._percent_label = ctk.CTkLabel(
            status_row,
            textvariable=self._percent_var,
            font=ctk.CTkFont(size=13, weight="bold"),
            width=48,
            anchor="e",
        )
        self._percent_label.grid(row=0, column=1, sticky="e")

        self._progress_bar = ctk.CTkProgressBar(progress_card, height=12, corner_radius=6)
        self._progress_bar.set(0)
        self._progress_bar.grid(row=1, column=0, padx=16, pady=(0, 8), sticky="ew")

        self._stats_label = ctk.CTkLabel(
            progress_card,
            textvariable=self._stats_var,
            font=ctk.CTkFont(size=11),
            text_color=("gray35", "gray68"),
            anchor="w",
        )
        self._stats_label.grid(row=2, column=0, padx=16, pady=(0, 12), sticky="ew")

        # --- Visual Console / Log Card ---
        log_card = ctk.CTkFrame(self, corner_radius=12)
        log_card.grid(row=4, column=0, padx=22, pady=(0, 18), sticky="nsew")
        log_card.grid_columnconfigure(0, weight=1)
        log_card.grid_rowconfigure(1, weight=1)

        log_header = ctk.CTkFrame(log_card, fg_color="transparent")
        log_header.grid(row=0, column=0, padx=14, pady=(10, 4), sticky="ew")
        log_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            log_header,
            text="Registro de actividad",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            log_header,
            text="Limpiar",
            width=68,
            height=24,
            font=ctk.CTkFont(size=11),
            fg_color="transparent",
            border_width=1,
            text_color=("gray30", "gray75"),
            hover_color=("gray85", "gray25"),
            command=self._clear_log,
        ).grid(row=0, column=1, sticky="e")

        self._log_box = ctk.CTkTextbox(
            log_card,
            font=ctk.CTkFont(family="Consolas", size=12),
            corner_radius=8,
            wrap="word",
            state="disabled",
        )
        self._log_box.grid(row=1, column=0, padx=14, pady=(0, 12), sticky="nsew")

    # ------------------------------------------------------------------
    # Startup & FFmpeg Verification
    # ------------------------------------------------------------------
    def _check_ffmpeg_on_startup(self) -> None:
        available = self._refresh_ffmpeg_status()
        if not available:
            self._append_log(
                f"ADVERTENCIA: FFmpeg no fue encontrado. Instálalo en Windows con: {WINGET_FFMPEG_CMD}"
            )
            self._show_ffmpeg_dialog()
        else:
            version = self._ffmpeg_status.version_line or self._ffmpeg_status.ffmpeg_path
            self._append_log(f"FFmpeg detectado correctamente ({version}).")

    def _refresh_ffmpeg_status(self) -> bool:
        self._ffmpeg_status = check_ffmpeg()
        if self._ffmpeg_status.available:
            self._ffmpeg_badge.configure(
                text="FFmpeg: OK",
                fg_color=("#DCFCE7", "#14532D"),
                text_color=("#166534", "#86EFAC"),
            )
            self._ffmpeg_banner.grid_forget()
            return True

        self._ffmpeg_badge.configure(
            text="FFmpeg: faltante",
            fg_color=("#FEE2E2", "#7F1D1D"),
            text_color=("#991B1B", "#FCA5A5"),
        )
        self._ffmpeg_banner.grid(row=1, column=0, padx=22, pady=(0, 8), sticky="ew")
        return False

    def _show_ffmpeg_dialog(self) -> None:
        FFmpegWarningDialog(self, on_recheck=self._refresh_ffmpeg_status)

    # ------------------------------------------------------------------
    # UI Actions
    # ------------------------------------------------------------------
    def _toggle_theme(self) -> None:
        if self._theme_switch.get() == 1:
            ctk.set_appearance_mode("dark")
            self._theme_switch.configure(text="Oscuro")
        else:
            ctk.set_appearance_mode("light")
            self._theme_switch.configure(text="Claro")

    def _paste_url(self) -> None:
        try:
            text = self.clipboard_get().strip()
        except Exception:  # noqa: BLE001
            return
        if text:
            self._url_entry.delete(0, "end")
            self._url_entry.insert(0, text)

    def _choose_folder(self) -> None:
        initial = self._output_dir_var.get().strip()
        if not initial or not Path(initial).exists():
            initial = str(Path.home() / "Downloads")
        selected = filedialog.askdirectory(
            title="Seleccionar carpeta de destino para los MP3",
            initialdir=initial,
        )
        if selected:
            self._output_dir_var.set(str(Path(selected)))

    def _open_destination_folder(self) -> None:
        folder = Path(self._output_dir_var.get().strip() or DEFAULT_OUTPUT_DIR)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(folder))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as exc:
            messagebox.showerror("Error", f"No se pudo abrir la carpeta:\n{exc}")

    def _clear_log(self) -> None:
        self._log_box.configure(state="normal")
        self._log_box.delete("1.0", "end")
        self._log_box.configure(state="disabled")

    def _append_log(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._log_box.configure(state="normal")
        self._log_box.insert("end", f"[{timestamp}] {message}\n")
        self._log_box.see("end")
        self._log_box.configure(state="disabled")

    def _set_controls_state(self, downloading: bool) -> None:
        self._is_downloading = downloading
        input_state = "disabled" if downloading else "normal"
        self._url_entry.configure(state=input_state)
        self._paste_btn.configure(state=input_state)
        self._folder_entry.configure(state=input_state)
        self._browse_btn.configure(state=input_state)
        self._quality_selector.configure(state=input_state)
        self._workers_selector.configure(state=input_state)
        self._download_btn.configure(state="disabled" if downloading else "normal")
        self._cancel_btn.configure(state="normal" if downloading else "disabled")

    def _set_indeterminate_progress(self, active: bool) -> None:
        if active and not self._is_indeterminate:
            self._progress_bar.configure(mode="indeterminate")
            self._progress_bar.start()
            self._is_indeterminate = True
        elif not active and self._is_indeterminate:
            self._progress_bar.stop()
            self._progress_bar.configure(mode="determinate")
            self._is_indeterminate = False

    def _start_download(self) -> None:
        if self._is_downloading:
            return

        if not self._refresh_ffmpeg_status():
            self._show_ffmpeg_dialog()
            return

        url = self._url_entry.get().strip()
        if url.startswith(
            ("www.youtube.com/", "youtube.com/", "youtu.be/", "music.youtube.com/")
        ):
            url = f"https://{url}"

        if not url or not url.startswith(("http://", "https://")):
            messagebox.showwarning(
                "Enlace inválido",
                "Por favor pega un enlace válido de YouTube (playlist o video).",
            )
            self._url_entry.focus_set()
            return

        output_path_str = self._output_dir_var.get().strip()
        if not output_path_str:
            messagebox.showwarning(
                "Carpeta requerida",
                "Por favor elige una carpeta de destino para guardar los archivos MP3.",
            )
            return

        quality_label = self._quality_var.get()
        quality_kbps = QUALITY_OPTIONS.get(quality_label, "192")

        workers_text = self._workers_var.get().split()[0]
        try:
            max_workers = int(workers_text)
        except ValueError:
            max_workers = DEFAULT_MAX_WORKERS

        self._set_controls_state(downloading=True)
        self._percent_var.set("...")
        self._status_var.set("Analizando playlist de YouTube...")
        self._stats_var.set(
            "Total: 0  |  Descargadas: 0  |  Existentes: 0  |  Faltan: 0  |  Errores: 0"
        )
        self._set_indeterminate_progress(True)

        self._downloader = PlaylistDownloader(
            url=url,
            output_dir=Path(output_path_str),
            quality_kbps=quality_kbps,
            max_workers=max_workers,
            ffmpeg_dir=self._ffmpeg_status.ffmpeg_dir,
            on_log=lambda msg: self._events.put(("log", msg)),
            on_status=lambda msg: self._events.put(("status", msg)),
            on_progress=lambda stats: self._events.put(("progress", stats)),
            on_finished=lambda stats: self._events.put(("finished", stats)),
        )

        self._worker_thread = threading.Thread(
            target=self._downloader.run,
            name="yt-playlist-controller",
            daemon=True,
        )
        self._worker_thread.start()

    def _cancel_download(self) -> None:
        if self._downloader and self._is_downloading:
            self._cancel_btn.configure(state="disabled")
            self._status_var.set("Cancelando descargas activas...")
            self._append_log("Solicitando cancelación de las descargas en curso...")
            self._downloader.cancel()

    # ------------------------------------------------------------------
    # Event Queue Polling (Main UI Thread)
    # ------------------------------------------------------------------
    def _poll_events(self) -> None:
        try:
            while True:
                event_type, payload = self._events.get_nowait()
                if event_type == "log":
                    self._append_log(str(payload))
                elif event_type == "status":
                    self._status_var.set(str(payload))
                elif event_type == "progress":
                    self._apply_progress(payload)
                elif event_type == "finished":
                    self._apply_finished(payload)
        except queue.Empty:
            pass
        finally:
            self.after(75, self._poll_events)

    def _apply_progress(self, stats: DownloadStats) -> None:
        self._set_indeterminate_progress(False)
        fraction = stats.progress_fraction
        self._progress_bar.set(fraction)
        self._percent_var.set(f"{int(round(fraction * 100))}%")
        self._stats_var.set(
            f"Total: {stats.total}  |  "
            f"Descargadas: {stats.downloaded}  |  "
            f"Existentes: {stats.skipped_existing}  |  "
            f"Faltan: {stats.remaining}  |  "
            f"Errores: {stats.failed}"
        )

    def _apply_finished(self, stats: DownloadStats) -> None:
        self._set_indeterminate_progress(False)
        if stats.total > 0:
            self._progress_bar.set(stats.progress_fraction)
            self._percent_var.set(f"{int(round(stats.progress_fraction * 100))}%")
        else:
            self._progress_bar.set(0)
            self._percent_var.set("0%")
        self._set_controls_state(downloading=False)
        self._downloader = None

    def _on_close(self) -> None:
        if self._is_downloading and self._downloader:
            confirm = messagebox.askyesno(
                "Descarga en curso",
                "Hay descargas en progreso. ¿Deseas cancelarlas y cerrar la aplicación?",
            )
            if not confirm:
                return
            self._downloader.cancel()
        self.destroy()
