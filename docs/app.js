(() => {
  "use strict";

  // URL interna del servicio de descarga (invisible para el cliente final en GitHub Pages).
  // Cuando se abre directamente desde Render / Docker / localhost, usa el mismo origen automáticamente.
  const SERVICE_URL = "https://yt-music-dl-api.onrender.com";
  const STORAGE_THEME_KEY = "yt_music_dl_theme";

  const state = {
    apiBaseUrl: "",
    qualityKbps: "192",
    maxWorkers: 3,
    currentJobId: null,
    isDownloading: false,
    pollTimer: null,
    renderedLogsCount: 0,
    autoDownloadTriggered: false,
  };

  const els = {
    html: document.documentElement,
    themeToggleBtn: document.getElementById("themeToggleBtn"),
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
    filesList: document.getElementById("filesList"),
    logBox: document.getElementById("logBox"),
    clearLogBtn: document.getElementById("clearLogBtn"),
  };

  function resolveServiceBaseUrl() {
    const clean = (value) => (value || "").trim().replace(/\/+$/, "");
    const params = new URLSearchParams(window.location.search);
    const paramUrl = clean(params.get("api"));
    if (paramUrl) {
      return paramUrl;
    }

    const host = window.location.hostname;
    const isGitHubPages = host.endsWith(".github.io");
    if (isGitHubPages) {
      return clean(SERVICE_URL);
    }

    // Servido directamente desde Render / Docker / localhost -> mismo origen
    if (window.location.protocol === "file:") {
      return "http://localhost:8000";
    }
    return "";
  }

  function apiUrl(path) {
    return `${state.apiBaseUrl}${path}`;
  }

  function appendLocalLog(message) {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    els.logBox.textContent += `[${hh}:${mm}:${ss}] ${message}\n`;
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

  function triggerBrowserDownload(url) {
    const link = document.createElement("a");
    link.href = url;
    link.setAttribute("download", "");
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function renderFiles(job, shouldAutoDownload = false) {
    const files = Array.isArray(job.files) ? job.files : [];
    if (files.length === 0) {
      els.downloadsCard.classList.add("hidden");
      els.filesList.innerHTML = "";
      return;
    }

    els.downloadsCard.classList.remove("hidden");
    els.downloadsSubtitle.textContent =
      files.length === 1
        ? "1 canción lista para guardar"
        : `${files.length} canciones listas para guardar`;

    const bundleUrl =
      files.length === 1
        ? apiUrl(`/api/jobs/${encodeURIComponent(job.job_id)}/download?bundle=auto`)
        : apiUrl(`/api/jobs/${encodeURIComponent(job.job_id)}/download?bundle=zip`);

    els.downloadAllBtn.href = bundleUrl;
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
      link.href = apiUrl(
        `/api/jobs/${encodeURIComponent(job.job_id)}/files/${encodeURIComponent(file.name)}`
      );
      link.setAttribute("download", file.name);

      li.append(meta, link);
      els.filesList.appendChild(li);
    }

    if (shouldAutoDownload && !state.autoDownloadTriggered) {
      state.autoDownloadTriggered = true;
      triggerBrowserDownload(bundleUrl);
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
      `Omitidas: ${stats.skipped_unavailable || 0}  |  ` +
      `Faltan: ${stats.remaining || 0}  |  Errores: ${stats.failed || 0}`;

    const logs = Array.isArray(job.logs) ? job.logs : [];
    if (logs.length > state.renderedLogsCount) {
      const newLines = logs.slice(state.renderedLogsCount);
      els.logBox.textContent += `${newLines.join("\n")}\n`;
      els.logBox.scrollTop = els.logBox.scrollHeight;
      state.renderedLogsCount = logs.length;
    }

    if (job.status === "completed") {
      stopPolling();
      setIndeterminate(false);
      setControlsDisabled(false);
      renderFiles(job, true);
    } else if (job.status === "cancelled" || job.status === "failed") {
      stopPolling();
      setIndeterminate(false);
      setControlsDisabled(false);
      renderFiles(job, false);
    } else if (job.file_count > 0) {
      renderFiles(job, false);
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
        apiUrl(`/api/jobs/${encodeURIComponent(state.currentJobId)}`)
      );
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const job = await response.json();
      applyJobSnapshot(job);
    } catch {
      stopPolling();
      setIndeterminate(false);
      setControlsDisabled(false);
      els.statusText.textContent = "No se pudo continuar la descarga. Inténtalo nuevamente.";
      appendLocalLog("Se interrumpió la conexión durante la descarga.");
    }
  }

  async function postJobWithRetry(payload) {
    const url = apiUrl("/api/jobs");
    const maxAttempts = 4;
    let lastError = null;

    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      const controller = new AbortController();
      const timeoutId = window.setTimeout(() => controller.abort(), 45000);
      try {
        const response = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal: controller.signal,
        });
        window.clearTimeout(timeoutId);
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
          if (response.status >= 500 && attempt < maxAttempts) {
            throw new Error("El servicio se está iniciando...");
          }
          throw new Error(data.detail || "No se pudo iniciar la descarga.");
        }
        return data;
      } catch (err) {
        window.clearTimeout(timeoutId);
        lastError = err;
        if (attempt < maxAttempts) {
          els.statusText.textContent =
            "Preparando descarga, puede tardar unos segundos la primera vez...";
          await new Promise((resolve) => window.setTimeout(resolve, 5000));
        }
      }
    }
    throw lastError || new Error("No se pudo iniciar la descarga.");
  }

  async function startDownload() {
    if (state.isDownloading) return;

    const rawUrl = els.youtubeUrlInput.value.trim();
    if (!rawUrl) {
      appendLocalLog("Por favor pega un enlace válido de YouTube.");
      els.youtubeUrlInput.focus();
      return;
    }

    if (window.location.hostname.endsWith(".github.io") && !state.apiBaseUrl) {
      els.statusText.textContent = "El servicio de descarga todavía no está activado.";
      appendLocalLog(
        "Servicio aún no enlazado. Despliega el servicio en Render o abre la URL directa de Render."
      );
      return;
    }

    setControlsDisabled(true);
    els.downloadsCard.classList.add("hidden");
    els.filesList.innerHTML = "";
    els.statusText.textContent = "Analizando enlace de YouTube...";
    setIndeterminate(true);
    state.renderedLogsCount = 0;
    state.autoDownloadTriggered = false;

    try {
      const data = await postJobWithRetry({
        url: rawUrl,
        quality_kbps: state.qualityKbps,
        max_workers: state.maxWorkers,
      });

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
        apiUrl(`/api/jobs/${encodeURIComponent(state.currentJobId)}/cancel`),
        { method: "POST" }
      );
    } catch {
      appendLocalLog("No se pudo completar la cancelación.");
    }
  }

  function bindEvents() {
    els.themeToggleBtn.addEventListener("click", () => {
      const current = els.html.getAttribute("data-theme") || "dark";
      setTheme(current === "dark" ? "light" : "dark");
    });

    els.pasteUrlBtn.addEventListener("click", async () => {
      try {
        const text = (await navigator.clipboard.readText()).trim();
        if (text) {
          els.youtubeUrlInput.value = text;
        }
      } catch {
        appendLocalLog("Usa Ctrl+V para pegar el enlace.");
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
    els.clearLogBtn.addEventListener("click", () => {
      els.logBox.textContent = "";
    });
  }

  function warmUpSilently() {
    if (!state.apiBaseUrl && window.location.hostname.endsWith(".github.io")) {
      return;
    }
    fetch(apiUrl("/api/health"), { method: "GET" }).catch(() => {});
  }

  function init() {
    const savedTheme = localStorage.getItem(STORAGE_THEME_KEY) || "dark";
    setTheme(savedTheme);
    state.apiBaseUrl = resolveServiceBaseUrl();
    bindEvents();
    warmUpSilently();
  }

  init();
})();
