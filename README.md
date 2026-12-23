# YouTube Playlist → MP3 Downloader

Aplicación **de escritorio** (Python + `customtkinter`) y **versión web online** (GitHub Pages + backend FastAPI/Docker) para descargar playlists completas o videos individuales de YouTube en formato MP3 usando `yt-dlp` y `ffmpeg`.

## Características

- **Extracción de audio y conversión a MP3** con `yt-dlp` + `ffmpeg` (calidad seleccionable entre `192 kbps` y `320 kbps`).
- **Descarga rápida multihilo** mediante `ThreadPoolExecutor` (3 a 4 descargas simultáneas sin congelar la interfaz ni saturar la IP).
- **Tolerancia a errores** (`ignoreerrors: True`): salta automáticamente videos eliminados, privados o no disponibles y continúa con el resto de la playlist.
- **Sin duplicados**: omite canciones que ya existan como `.mp3` en la carpeta de destino.
- **Nombres limpios**: guarda cada archivo usando el título del video (`%(title)s.%(ext)s`).
- **Verificación automática de FFmpeg al inicio** con instrucciones rápidas para Windows (`winget install Gyan.FFmpeg`).
- **Versión Web Online**: interfaz estática en `docs/` lista para **GitHub Pages**, conectada a una API REST en `backend/` (lista para desplegar en **Render** o **Docker**) con descarga individual o en `.ZIP`.

## Estructura del proyecto

```text
.
├── main.py                              # Punto de entrada de la app de escritorio
├── ejecutar.bat                         # Lanzador rápido en Windows (doble clic)
├── requirements.txt                     # Dependencias de la app de escritorio
├── Dockerfile                           # Imagen Docker con Python 3.12 + FFmpeg para el backend
├── render.yaml                          # Blueprint para desplegar el backend gratis en Render
├── .github/workflows/deploy-pages.yml   # Despliegue automático a GitHub Pages
├── app/
│   ├── config.py                        # Constantes y configuración
│   ├── ffmpeg_checker.py                # Detección de FFmpeg e instrucciones para Windows
│   ├── downloader.py                    # Motor de descarga multihilo con yt-dlp
│   └── ui.py                            # Interfaz gráfica de escritorio (CustomTkinter)
├── backend/
│   ├── requirements.txt                 # Dependencias del servidor API (FastAPI + yt-dlp)
│   └── server.py                        # API REST para la versión web
└── docs/
    ├── index.html                       # Frontend web para GitHub Pages
    ├── styles.css
    └── app.js
```

---

## Opción 1: Uso como Aplicación de Escritorio (Windows)

### Requisitos previos
1. **Python 3.10 o superior**
2. **FFmpeg**:
   ```powershell
   winget install Gyan.FFmpeg
   ```

### Instalación y ejecución
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```
También puedes hacer doble clic en `ejecutar.bat`.

---

## Opción 2: Publicación Online (GitHub Pages + Backend)

> **¿Por qué necesita backend?** GitHub Pages solo aloja archivos estáticos (HTML/CSS/JS) y no ejecuta Python ni `ffmpeg`. Por eso la interfaz web vive en GitHub Pages (`docs/`) y las descargas se procesan en `backend/server.py`.

### Paso 1: Activar GitHub Pages
1. Abre tu repositorio en GitHub: **Settings → Pages**.
2. En **Build and deployment → Source**, elige **GitHub Actions** (ya incluimos `.github/workflows/deploy-pages.yml`) — o bien **Deploy from a branch** → rama `main` y carpeta `/docs`.
3. Tu interfaz web quedará publicada en:
   `https://anthonyquirozmenor.github.io/yt-music-dl/`

### Paso 2: Desplegar el Backend (gratis en Render)
1. Crea una cuenta en [Render](https://render.com) y elige **New → Blueprint** (o **Web Service** con Docker).
2. Conecta tu repositorio `AnthonyQuirozMenor/yt-music-dl`. Render detectará automáticamente `render.yaml` y `Dockerfile` (con `ffmpeg` preinstalado).
3. Copia la URL pública generada (por ejemplo `https://yt-music-dl-api.onrender.com`).

*(Alternativamente, puedes correr el backend localmente en tu PC o VPS:)*
```powershell
pip install -r backend/requirements.txt
uvicorn backend.server:app --host 0.0.0.0 --port 8000
```

### Paso 3: Conectar la Web con el Backend
1. Abre tu web en GitHub Pages: `https://anthonyquirozmenor.github.io/yt-music-dl/`.
2. Pega la URL de tu backend (ej. `https://yt-music-dl-api.onrender.com`) en el panel de conexión y pulsa **Guardar y probar**.
   - También puedes fijarla permanentemente editando `DEFAULT_DEPLOYED_API_URL` en `docs/app.js`, o compartir la web preconfigurada con `?api=https://tu-backend.onrender.com`.
