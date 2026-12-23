(() => {
  "use strict";

  // Si despliegas el backend en Render/Railway, puedes fijar su URL aquí
  // (o configurarla directamente desde el botón de estado en la web).
  const DEFAULT_DEPLOYED_API_URL = "";
  const STORAGE_API_KEY = "yt_music_dl_api_url";
  const STORAGE_THEME_KEY = "yt_music_dl_theme";

  const state = {
    apiBaseUrl: "",
    backendOnline: false,
    qualityKbps: "192",
    maxWorkers: 3,
    currentJobId: null,
    isDownloading: false,
    pollTimer: null,
    renderedLogsCount: 0,
  };

  // DOM references
  const els = {
    html: document.documentElement,
    backendStatusBtn: document.getElementById("backendStatusBtn"),
    backendStatusText: document.getElementById("backendStatusText"),
    themeToggleBtn: document.getElementById("themeToggleBtn"),
    backendCard: document.getElementById("backendCard"),
    closeBackendCardBtn: document.getElementById("closeBackendCardBtn"),
    apiUrlInput: document.getElementById("apiUrlInput"),
    saveApiUrlBtn: document.getElementById("saveApiUrlBtn"),
    backendMetaInfo: document.getElementById("backendMetaInfo"),
    youtubeUrlInput: document.getElementById("youtubeUrlInput"),
    pasteUrlBtn: document.getElementById("pasteUrlBtn"),
    qualityButtons: document.querySelectorAll("[data-quality]"),
    workerButtons: document.querySelectorAll("[data-workers]"),
    downloadBtn: document.getElementById("downloadBtn"),
    cancelBtn: document.getElementById("cancelBtn"),
    statusText: document.getElementById("statusText"),
    percentText: document.getElementById("percentText"),
    progressTrack: document.getElementById("progressTrack"),
    progressFill: document.getElementById("progressFill"),
    statsText: document.getElementById("statsText"),
    downloadsCard: document.getElementById("downloadsCard"),
    downloadsSubtitle: document.getElementById("downloadsSubtitle"),
    downloadAllBtn: document.getElementById("downloadAllBtn"),
    cleanupJobBtn: document.getElementById("cleanupJobBtn"),
    filesList: document.getElementById("filesList"),
    logBox: document.getElementById("logBox"),
    clearLogBtn: document.getElementById("clearLogBtn"),
  };

  function normalizeApiUrl(raw) {
    return (raw || "").trim().replace(/\/+$/, "");
  }

  function resolveInitialApiUrl() {
    const params = new URLSearchParams(window.location.search);
    const queryApi = normalizeApiUrl(params.get("api"));
    if (queryApi) {
      localStorage.setItem(STORAGE_API_KEY, queryApi);
      return queryApi;
    }

    const stored = normalizeApiUrl(localStorage.getItem(STORAGE_API_KEY));
    if (stored) {
      return stored;
    }

    if (DEFAULT_DEPLOYED_API_URL) {
      return normalizeApiUrl(DEFAULT_DEPLOYED_API_URL);
    }

    const host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1" || window.location.protocol === "file:") {
      return "http://localhost:8000";
    }

    return "";
  }

  function appendLocalLog(message) {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    const line = `[${hh}:${mm}:${ss}] ${message}\n`;
    els.logBox.textContent += line;
    els.logBox.scrollTop = els.logBox.scrollHeight;
  }

  function setTheme(theme) {
    els.html.setAttribute("data-theme", theme);
    els.themeToggleBtn.textContent = theme === "dark" ? "🌙" : "☀️";
    localStorage.setItem(STORAGE_THEME_KEY, theme);
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let idx = 0;
    let value = bytes;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    return `${value.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
  }

  function setControlsDisabled(downloading) {
    state.isDownloading = downloading;
    els.youtubeUrlInput.disabled = downloading;
    els.pasteUrlBtn.disabled = downloading;
    els.qualityButtons.forEach((btn) => {
      btn.disabled = downloading;
    });
    els.workerButtons.forEach((btn) => {
      btn.disabled = downloading;
    });
    els.downloadBtn.disabled = downloading;
    els.cancelBtn.disabled = !downloading;
  }

  function setIndeterminate(active) {
    if (active) {
      els.progressFill.style.width = "";
      els.progressFill.classList.add("indeterminate");
      els.percentText.textContent = "...";
    } else {
      els.progressFill.classList.remove("indeterminate");
    }
  }

  function setBackendStatus(mode, label, metaText = "") {
    els.backendStatusBtn.classList.remove("status-ok", "status-error", "status-checking");
    els.backendStatusBtn.classList.add(`status-${mode}`);
    els.backendStatusText.textContent = label;
    els.backendMetaInfo.textContent = metaText;
    state.backendOnline = mode === "ok";
  }

  async function checkBackendHealth(openCardOnFailure = false) {
    const base = state.apiBaseUrl;
    if (!base) {
      setBackendStatus(
        "error",
        "Backend: sin configurar",
        "Ingresa la URL de tu servidor backend (Render, Railway o http://localhost:8000)."
      );
      if (openCardOnFailure) {
        els.backendCard.classList.remove("hidden");
      }
      return false;
    }

    setBackendStatus("checking", "Backend: verificando...", `Conectando a ${base}...`);
    try {
      const controller = new AbortController();
      const timeoutId = window.setTimeout(() => controller.abort(), 12000);
      const response = await fetch(`${base}/api/health`, {
        method: "GET",
        signal: controller.signal,
      });
      window.clearTimeout(timeoutId);

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const data = await response.json();
      if (!data.ffmpeg_available) {
        setBackendStatus(
          "error",
          "Backend: falta FFmpeg",
          "El backend respondió, pero FFmpeg no está instalado en el servidor."
        );
        if (openCardOnFailure) {
          els.backendCard.classList.remove("hidden");
        }
        return false;
      }

      setBackendStatus(
        "ok",
        "Backend: conectado · FFmpeg OK",
        `Conectado a ${base} — yt-dlp ${data.yt_dlp_version || "?"}`
      );
      return true;
    } catch (err) {
      setBackendStatus(
        "error",
        "Backend: sin conexión",
        `No se pudo conectar con ${base}. Verifica que el servidor esté encendido (${err.message}).`
      );
      if (openCardOnFailure) {
        els.backendCard.classList.remove("hidden");
      }
      return false;
    }
  }

  function renderFiles(job) {
    const files = Array.isArray(job.files) ? job.files : [];
    if (files.length === 0) {
      els.downloadsCard.classList.add("hidden");
      els.filesList.innerHTML = "";
      return;
    }

    els.downloadsCard.classList.remove("hidden");
    els.downloadsSubtitle.textContent =
      files.length === 1
        ? "1 canción lista para descargar"
        : `${files.length} canciones listas para descargar`;

    const downloadUrl =
      files.length === 1
        ? `${state.apiBaseUrl}/api/jobs/${encodeURIComponent(job.job_id)}/download?bundle=auto`
        : `${state.apiBaseUrl}/api/jobs/${encodeURIComponent(job.job_id)}/download?bundle=zip`;

    els.downloadAllBtn.href = downloadUrl;
    els.downloadAllBtn.textContent =
      files.length === 1 ? "Descargar MP3" : `Descargar todo (.ZIP · ${files.length})`;

    els.filesList.innerHTML = "";
    for (const file of files) {
      const li = document.createElement("li");
      li.className = "file-item";

      const meta = document.createElement("div");
      meta.className = "file-meta";

      const nameSpan = document.createElement("span");
      nameSpan.className = "file-name";
      nameSpan.textContent = file.name;
      nameSpan.title = file.name;

      const sizeSpan = document.createElement("span");
      sizeSpan.className = "file-size";
      sizeSpan.textContent = formatBytes(file.size_bytes);

      meta.append(nameSpan, sizeSpan);

      const link = document.createElement("a");
      link.className = "file-download-btn link-btn";
      link.textContent = "Descargar";
      link.href = `${state.apiBaseUrl}/api/jobs/${encodeURIComponent(job.job_id)}/files/${encodeURIComponent(file.name)}`;
      link.setAttribute("download", file.name);

      li.append(meta, link);
      els.filesList.appendChild(li);
    }
  }

  function applyJobSnapshot(job) {
    els.statusText.textContent = job.status_text || "Procesando...";

    const stats = job.stats || {};
    const total = stats.total || 0;
    const pct = Math.round((stats.progress_fraction || 0) * 100);

    if (total > 0) {
      setIndeterminate(false);
      els.progressFill.style.width = `${pct}%`;
      els.progressTrack.setAttribute("aria-valuenow", String(pct));
      els.percentText.textContent = `${pct}%`;
    } else if (job.status === "queued" || job.status === "running") {
      setIndeterminate(true);
    } else {
      setIndeterminate(false);
      els.progressFill.style.width = "0%";
      els.percentText.textContent = "0%";
    }

    els.statsText.textContent =
      `Total: ${total}  |  Descargadas: ${stats.downloaded || 0}  |  ` +
      `No disponibles: ${stats.skipped_unavailable || 0}  |  ` +
      `Faltan: ${stats.remaining || 0}  |  Errores: ${stats.failed || 0}`;

    const logs = Array.isArray(job.logs) ? job.logs : [];
    if (logs.length > state.renderedLogsCount) {
      const newLines = logs.slice(state.renderedLogsCount);
      els.logBox.textContent += `${newLines.join("\n")}\n`;
      els.logBox.scrollTop = els.logBox.scrollHeight;
      state.renderedLogsCount = logs.length;
    }

    if (job.status === "completed" || job.status === "cancelled" || job.status === "failed") {
      stopPolling();
      setIndeterminate(false);
      setControlsDisabled(false);
      renderFiles(job);
    } else if (job.file_count > 0) {
      renderFiles(job);
    }
  }

  function stopPolling() {
    if (state.pollTimer !== null) {
      window.clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function pollJobStatus() {
    if (!state.currentJobId) return;
    try {
      const response = await fetch(
        `${state.apiBaseUrl}/api/jobs/${encodeURIComponent(state.currentJobId)}`
      );
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const job = await response.json();
      applyJobSnapshot(job);
    } catch (err) {
      appendLocalLog(`Error consultando estado del servidor: ${err.message}`);
      stopPolling();
      setIndeterminate(false);
      setControlsDisabled(false);
      els.statusText.textContent = "Se perdió la conexión con el backend.";
    }
  }

  async function startDownload() {
    if (state.isDownloading) return;

    const rawUrl = els.youtubeUrlInput.value.trim();
    if (!rawUrl) {
      appendLocalLog("Por favor pega un enlace válido de YouTube.");
      els.youtubeUrlInput.focus();
      return;
    }

    const ok = state.backendOnline || (await checkBackendHealth(true));
    if (!ok) {
      appendLocalLog(
        "No hay un servidor backend conectado. Configura su URL en el panel superior."
      );
      return;
    }

    setControlsDisabled(true);
    els.downloadsCard.classList.add("hidden");
    els.filesList.innerHTML = "";
    els.statusText.textContent = "Enviando solicitud al servidor...";
    setIndeterminate(true);
    state.renderedLogsCount = 0;

    try {
      const response = await fetch(`${state.apiBaseUrl}/api/jobs`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: rawUrl,
          quality_kbps: state.qualityKbps,
          max_workers: state.maxWorkers,
        }),
      });

      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(data.detail || `Error HTTP ${response.status}`);
      }

      state.currentJobId = data.job_id;
      applyJobSnapshot(data);
      stopPolling();
      state.pollTimer = window.setInterval(pollJobStatus, 800);
    } catch (err) {
      setIndeterminate(false);
      setControlsDisabled(false);
      els.statusText.textContent = "No se pudo iniciar la descarga.";
      appendLocalLog(`Error: ${err.message}`);
    }
  }

  async function cancelDownload() {
    if (!state.currentJobId || !state.isDownloading) return;
    els.cancelBtn.disabled = true;
    els.statusText.textContent = "Cancelando descargas activas...";
    try {
      await fetch(
        `${state.apiBaseUrl}/api/jobs/${encodeURIComponent(state.currentJobId)}/cancel`,
        { method: "POST" }
      );
    } catch (err) {
      appendLocalLog(`No se pudo enviar la cancelación: ${err.message}`);
    }
  }

  async function cleanupCurrentJob() {
    if (!state.currentJobId) return;
    const jobId = state.currentJobId;
    try {
      await fetch(`${state.apiBaseUrl}/api/jobs/${encodeURIComponent(jobId)}`, {
        method: "DELETE",
      });
      state.currentJobId = null;
      els.downloadsCard.classList.add("hidden");
      els.filesList.innerHTML = "";
      appendLocalLog("Archivos temporales eliminados del servidor.");
    } catch (err) {
      appendLocalLog(`Error limpiando archivos del servidor: ${err.message}`);
    }
  }

  function bindEvents() {
    els.themeToggleBtn.addEventListener("click", () => {
      const current = els.html.getAttribute("data-theme") || "dark";
      setTheme(current === "dark" ? "light" : "dark");
    });

    els.backendStatusBtn.addEventListener("click", () => {
      els.backendCard.classList.toggle("hidden");
    });

    els.closeBackendCardBtn.addEventListener("click", () => {
      els.backendCard.classList.add("hidden");
    });

    els.saveApiUrlBtn.addEventListener("click", async () => {
      const url = normalizeApiUrl(els.apiUrlInput.value);
      state.apiBaseUrl = url;
      if (url) {
        localStorage.setItem(STORAGE_API_KEY, url);
      } else {
        localStorage.removeItem(STORAGE_API_KEY);
      }
      const connected = await checkBackendHealth(false);
      if (connected) {
        appendLocalLog(`Backend conectado: ${url}`);
        window.setTimeout(() => els.backendCard.classList.add("hidden"), 900);
      }
    });

    els.pasteUrlBtn.addEventListener("click", async () => {
      try {
        const text = (await navigator.clipboard.readText()).trim();
        if (text) {
          els.youtubeUrlInput.value = text;
        }
      } catch {
        appendLocalLog("El navegador bloqueó el acceso al portapapeles. Usa Ctrl+V.");
      }
    });

    els.youtubeUrlInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        startDownload();
      }
    });

    els.qualityButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.qualityKbps = btn.dataset.quality || "192";
        els.qualityButtons.forEach((b) => b.classList.toggle("active", b === btn));
      });
    });

    els.workerButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.maxWorkers = Number(btn.dataset.workers) || 3;
        els.workerButtons.forEach((b) => b.classList.toggle("active", b === btn));
      });
    });

    els.downloadBtn.addEventListener("click", startDownload);
    els.cancelBtn.addEventListener("click", cancelDownload);
    els.cleanupJobBtn.addEventListener("click", cleanupCurrentJob);
    els.clearLogBtn.addEventListener("click", () => {
      els.logBox.textContent = "";
    });
  }

  function init() {
    const savedTheme = localStorage.getItem(STORAGE_THEME_KEY) || "dark";
    setTheme(savedTheme);

    state.apiBaseUrl = resolveInitialApiUrl();
    els.apiUrlInput.value = state.apiBaseUrl;

    bindEvents();
    checkBackendHealth(true);
  }

  init();
})();
