# YouTube Playlist → MP3 Downloader

Aplicación de escritorio en Python con interfaz gráfica moderna (`customtkinter`) para descargar playlists completas o videos individuales de YouTube en formato MP3 usando `yt-dlp` y `ffmpeg`.

## Características

- **Extracción de audio y conversión a MP3** con `yt-dlp` + `ffmpeg` (calidad seleccionable entre `192 kbps` y `320 kbps`).
- **Descarga rápida multihilo** mediante `ThreadPoolExecutor` (3 a 4 descargas simultáneas sin congelar la interfaz ni saturar la IP).
- **Tolerancia a errores** (`ignoreerrors: True`): salta automáticamente videos eliminados, privados o no disponibles y continúa con el resto de la playlist.
- **Sin duplicados**: omite canciones que ya existan como `.mp3` en la carpeta de destino.
- **Nombres limpios**: guarda cada archivo usando el título del video (`%(title)s.%(ext)s`).
- **Verificación automática de FFmpeg al inicio** con instrucciones rápidas para Windows y botón para copiar el comando de instalación.
- **Cancelación limpia** de descargas activas y pendientes.

## Estructura del proyecto

```text
.
├── main.py                 # Punto de entrada de la aplicación
├── requirements.txt        # Dependencias de Python
├── README.md               # Guía de instalación y uso
└── app/
    ├── __init__.py
    ├── config.py           # Constantes y configuración por defecto
    ├── ffmpeg_checker.py   # Detección de FFmpeg e instrucciones para Windows
    ├── downloader.py       # Motor de descarga multihilo con yt-dlp
    └── ui.py               # Interfaz gráfica moderna con CustomTkinter
```

## Requisitos previos

1. **Python 3.10 o superior**
2. **FFmpeg** instalado en el sistema. En Windows puedes instalarlo en segundos desde PowerShell o CMD:

```powershell
winget install Gyan.FFmpeg
```

*(Después de instalar FFmpeg, reinicia la terminal o la aplicación para recargar el `PATH`.)*

## Instalación y ejecución

```powershell
# 1. Crear y activar un entorno virtual
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependencias
pip install -r requirements.txt

# 3. Ejecutar la aplicación
python main.py
```
